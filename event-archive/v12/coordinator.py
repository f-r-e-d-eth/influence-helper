#!/usr/bin/env python3

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from settings import load_settings

ROOT = Path(__file__).resolve().parent
SETTINGS = load_settings()
STOP_FILE = ROOT / "Stop"
PRODUCER = ROOT / "v12-prototype-v0.4"
DELTA = ROOT / "v12-delta"
PYTHON = DELTA / ".venv/bin/python"

INTERVAL = 100000
MIN_FREE_GIB = 100


def progress():
    record = json.loads(
        (ROOT / "v12_data/snapshots/progress.json").read_text()
    )
    if record["database"] != SETTINGS["database"]:
        raise RuntimeError("Unexpected producer database")
    return record["last_completed"]


def check_disk():
    free = shutil.disk_usage(ROOT).free / 1024**3
    print(f"Available disk: {free:.1f} GiB", flush=True)

    if free < MIN_FREE_GIB:
        raise RuntimeError("Disk safety threshold reached")


def permit(gate, value):
    temporary = gate.with_suffix(".tmp")
    temporary.write_text(str(value))
    os.replace(temporary, gate)


def build_delta(end):
    start = end - INTERVAL + 1

    subprocess.run(
        [str(PYTHON), "generate_v12_delta.py", str(end)],
        cwd=DELTA,
        check=True
    )

    subprocess.run(
        [
            str(PYTHON), "delta.py",
            "--scratch", "../v12_data/scratch", "apply",
            "--uri", f"mongodb://127.0.0.1:{SETTINGS['delta_port']}",
            "--database", SETTINGS["disposable_database"],
            "--package", f"../v12_data/deltas/v12-delta-{start}-{end}.tar.gz",
            "--journal", f"../v12_data/verification/apply-{end}.json",
            "--allow-disposable-writes"
        ],
        cwd=DELTA,
        check=True
    )

    journal = json.loads(
        (DELTA / f"../v12_data/verification/apply-{end}.json").read_text()
    )

    if journal["status"] != "applied_checkpoint_verified":
        raise RuntimeError("Delta application not verified")

    print(f"DELTA CHECKPOINT VERIFIED: {end}", flush=True)


def cleanup_snapshot(end):
    previous = end - INTERVAL

    if previous < 0:
        return

    snapshot = ROOT / "v12_data" / "snapshots" / (
        f"v12-block-{previous}.archive.gz"
    )

    if snapshot.is_file() and not snapshot.is_symlink():
        snapshot.unlink()
        print(f"SNAPSHOT REMOVED: {snapshot.name}", flush=True)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("end", type=int)
    args = parser.parse_args()
    if STOP_FILE.is_file():
        print("STOP FILE PRESENT: Nothing started", flush=True)
        return
    current = progress()

    if args.end <= current or (args.end + 1) % INTERVAL:
        raise ValueError("Invalid endpoint")

    if current != -1:
        journal = ROOT / f"v12_data/verification/apply-{current}.json"

        if json.loads(journal.read_text())["status"] != \
                "applied_checkpoint_verified":
            raise RuntimeError("Consumer checkpoint not verified")

    check_disk()

    with tempfile.TemporaryDirectory(dir=ROOT) as directory:
        gate = Path(directory) / "permission"
        permit(gate, current + INTERVAL)

        env = os.environ.copy()
        env["V12_GATE_FILE"] = str(gate)
        env["V12_END"] = str(args.end)

        producer = subprocess.Popen(
            ["taskset", "-c", "0-5,12-17", "./v12.sh", "resume"],
            cwd=PRODUCER,
            env=env,
            start_new_session=True
        )

        try:
            for end in range(
                current + INTERVAL, args.end + 1, INTERVAL
            ):
                while progress() < end:
                    if producer.poll() is not None:
                        raise RuntimeError("Producer stopped")

                    time.sleep(2)

                check_disk()

                stop_requested = STOP_FILE.is_file()

                if stop_requested:
                    print("STOP REQUESTED: Finishing checkpoint", flush=True)
                    permit(gate, "STOP")
                elif end < args.end:
                    permit(gate, end + INTERVAL)

                build_delta(end)
                cleanup_snapshot(end)

                if stop_requested:
                    if producer.wait() != 0:
                        raise RuntimeError("Producer failed")

                    print(f"SAFE STOP: Block {end} verified", flush=True)
                    return

            if producer.wait() != 0:
                raise RuntimeError("Producer failed")

        finally:
            permit(gate, "STOP")
            producer.wait()

    print("COORDINATED RUN COMPLETE", flush=True)


if __name__ == "__main__":
    with (ROOT / "coordinator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main()
