#!/usr/bin/env python3
"""Run consecutive V6 replay chunks with checkpoint verification."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path("/home/iu/Influence-Mainnet")
CHECKPOINTS = ROOT / "v6-checkpoints"
CONTROLLER = Path(__file__).with_name("run_mainnet_v6.py")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, default=5)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not 1 <= args.chunks <= 100:
        parser.error("Pilot batches must contain 1–100 chunks")

    progress = CHECKPOINTS / "replay-progress.json"
    marker = CHECKPOINTS / "replay-in-progress.json"

    if marker.exists():
        raise SystemExit("REFUSING: In-progress marker exists")

    state = json.loads(progress.read_text())

    if state["database"] != "influence_mainnet_replay_v6":
        raise SystemExit("REFUSING: Unexpected database")

    start = state["completed_through_block"] + 1

    if start % 1000:
        raise SystemExit("REFUSING: Invalid checkpoint boundary")

    print(f"Starting at block {start}", flush=True)
    print(f"Requested chunks: {args.chunks}", flush=True)

    if args.dry_run:
        print("DRY RUN — planned chunks:")
        for i in range(args.chunks):
            block = start + i * 1000
            end = block + 999
            print(f"  {i + 1}: {block}-{end}")
        print("No database changes")
        return

    # Execute consecutive chunks, stopping at the first failure.
    for i in range(args.chunks):
        block = start + i * 1000
        end = block + 999
        prepared = CHECKPOINTS / f"parsed-{block}-{end}.jsonl"

        print(
            f"\\n=== CHUNK {i + 1}/{args.chunks}: {block}-{end} ===",
            flush=True
        )

        if marker.exists():
            raise RuntimeError("REFUSING: Recovery marker exists")

        current = json.loads(progress.read_text())
        if current["completed_through_block"] != block - 1:
            raise RuntimeError("REFUSING: Unexpected checkpoint")

        if not prepared.exists():
            subprocess.run(
                [
                    sys.executable, "-u", str(CONTROLLER),
                    "--start", str(block),
                    "--prepare-only"
                ],
                check=True
            )

        subprocess.run(
            [
                sys.executable, "-u", str(CONTROLLER),
                "--start", str(block)
            ],
            check=True
        )

        completed = json.loads(progress.read_text())

        if (completed["completed_through_block"] != end
                or completed["pending_events"] != 0
                or marker.exists()):
            raise RuntimeError(
                f"REFUSING: Chunk {block}-{end} not checkpointed"
            )

        # Independently verify the newly published recovery backup.
        backup = Path(completed["backup"])

        if not backup.is_file():
            raise RuntimeError("REFUSING: Recovery backup missing")

        digest = hashlib.sha256()
        with backup.open("rb") as source:
            for data in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(data)

        if digest.hexdigest() != completed["backup_sha256"]:
            raise RuntimeError("REFUSING: Recovery backup checksum mismatch")

        print(f"CHUNK VERIFIED: {block}-{end}", flush=True)

    print(
        f"\\nBATCH COMPLETE: {args.chunks} chunks",
        flush=True
    )


if __name__ == "__main__":
    main()
