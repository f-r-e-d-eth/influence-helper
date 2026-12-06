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
from chain_tip import latest_juno_block, last_verified, readiness
from recovery_check import inspect as inspect_recovery, assess as assess_recovery, SIMULATIONS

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

def run_to(endpoint):
    """Existing fixed-endpoint reconstruction, unchanged for --follow reuse."""
    if STOP_FILE.is_file():
        print("STOP FILE PRESENT: Nothing started", flush=True)
        return
    current = progress()

    if endpoint <= current or (endpoint + 1) % INTERVAL:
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
        env["V12_END"] = str(endpoint)

        producer = subprocess.Popen(
            ["taskset", "-c", "0-5,12-17", "./v12.sh", "resume"],
            cwd=PRODUCER,
            env=env,
            start_new_session=True
        )

        try:
            for end in range(
                current + INTERVAL, endpoint + 1, INTERVAL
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
                elif end < endpoint:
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



def follow(poll_seconds=60, confirmation_blocks=100, check_only=False,
           simulated_last=None, simulated_latest=None):
    """Process only verified, confirmed checkpoint intervals, one at a time."""
    if not 1 <= poll_seconds <= 3600:
        raise ValueError("poll_seconds must be between 1 and 3600")
    # Validate confirmation margin even for a run that begins while waiting.
    readiness(-1, 0, confirmation_blocks)

    if not check_only and (simulated_last is not None or simulated_latest is not None):
        raise ValueError("Simulated values are permitted only with --check")
    if STOP_FILE.is_file():
        print("STOP FILE PRESENT: Nothing started", flush=True)
        return

    while True:
        if STOP_FILE.is_file():
            print("FOLLOW STOPPED: Stop file detected while waiting", flush=True)
            return
        current = last_verified() if simulated_last is None else simulated_last
        try:
            latest = (latest_juno_block(SETTINGS["juno_container"],
                                       SETTINGS["influence_image"])
                      if simulated_latest is None else simulated_latest)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            if check_only:
                raise
            print(f"JUNO RPC UNAVAILABLE: {exc}; retrying in {poll_seconds}s", flush=True)
            wait_for_stop(poll_seconds)
            continue

        status = readiness(current, latest, confirmation_blocks)
        print(f"FOLLOW {status['status']}: verified={current}, "
              f"Juno={latest}, next={status['next_end']}, "
              f"required={status['required_juno_block']}", flush=True)

        if check_only:
            return status
        if status["status"] == "READY":
            # Use existing checkpoint and delta verification path. It must
            # succeed completely before another checkpoint is considered.
            check_disk()
            run_to(status["next_end"])
            if STOP_FILE.is_file():
                return
        else:
            wait_for_stop(poll_seconds)


def wait_for_stop(seconds):
    """Sleep in short intervals so Stop is respected while idle."""
    deadline = time.monotonic() + seconds
    while not STOP_FILE.is_file():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(2, remaining))


def main():
    parser = argparse.ArgumentParser(description="V12 checkpoint coordinator")
    parser.add_argument("end", nargs="?", type=int,
                        help="Fixed last checkpoint (preserves original behavior)")
    parser.add_argument("--recovery-check", action="store_true",
                        help="Read-only recovery assessment; never starts reconstruction")
    parser.add_argument("--simulate-recovery", choices=sorted(SIMULATIONS),
                        help="Synthetic recovery scenario; requires --recovery-check")
    parser.add_argument("--follow", action="store_true",
                        help="Poll Juno and process available 100k checkpoints")
    parser.add_argument("--check", action="store_true",
                        help="One read-only follow decision, no reconstruction")
    parser.add_argument("--poll-seconds", type=int, default=60)
    parser.add_argument("--confirmation-blocks", type=int, default=100)
    parser.add_argument("--last-verified", type=int,
                        help="Read-only simulation override, requires --check")
    parser.add_argument("--simulate-latest", type=int,
                        help="Read-only simulated chain tip, requires --check")
    args = parser.parse_args()

    if args.recovery_check:
        if (args.follow or args.end is not None or args.check or
                args.last_verified is not None or args.simulate_latest is not None):
            parser.error("--recovery-check cannot be combined with processing options")
        report = (assess_recovery(**SIMULATIONS[args.simulate_recovery])
                  if args.simulate_recovery else inspect_recovery())
        print(f"RECOVERY STATUS: {report['status']}", flush=True)
        print(report["explanation"], flush=True)
        print("No changes made. Automatic recovery is not enabled.", flush=True)
        return
    if args.simulate_recovery:
        parser.error("--simulate-recovery requires --recovery-check")

    if args.follow:
        if args.end is not None:
            parser.error("Do not provide a fixed endpoint with --follow")
        if not args.check and (args.last_verified is not None or
                               args.simulate_latest is not None):
            parser.error("Simulation overrides require --check")
        follow(args.poll_seconds, args.confirmation_blocks, args.check,
               args.last_verified, args.simulate_latest)
    else:
        if args.end is None or args.check or args.last_verified is not None or (
                args.simulate_latest is not None):
            parser.error("Provide an endpoint or use --follow --check")
        run_to(args.end)


if __name__ == "__main__":
    with (ROOT / "coordinator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main()
