#!/usr/bin/env python3
"""Controlled Mainnet V6 chunk replay.

Only the isolated influence_mainnet_replay_v6 database may be modified.
Never touches V5 or Testnet.
"""
import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path("/home/iu/Influence-Mainnet")
CHUNKS = ROOT / "mainnet-extension-chunks"
METADATA = ROOT / "v6-block-metadata"
CHECKPOINTS = ROOT / "v6-checkpoints"
DB = "influence_mainnet_replay_v6"
MONGO_CONTAINER = "influence-mainnet-lab-mongo"


def run(command):
    print("+", " ".join(map(str, command)), flush=True)
    return subprocess.run(
        [str(x) for x in command],
        check=True,
        text=True,
        capture_output=True,
    )



def prepare_chunk(start, end):
    """Verify and parse one chunk without modifying MongoDB."""
    import os
    import tempfile

    project = Path(__file__).resolve().parent
    folder_name = f"blocks_{start}_{end}"

    with tempfile.TemporaryDirectory(prefix="influence-v6-") as tmp:
        temporary = Path(tmp)
        link = temporary / folder_name
        link.symlink_to(CHUNKS / folder_name, target_is_directory=True)

        output = CHECKPOINTS / f"parsed-{start}-{end}.jsonl"

        if output.exists():
            raise RuntimeError("REFUSING: Parsed output already exists")

        staging = temporary / "parsed.jsonl"

        # An empty archive has no events for the Node.js parser.
        # The enclosing controller has already verified its SHA-256
        # and matching block metadata.
        manifest = json.loads(
            (CHUNKS / folder_name / "manifest.json").read_text()
        )
        if manifest["event_count"] == 0:
            staging.touch(exist_ok=False)
            staging.replace(output)
            print("EMPTY CHUNK VERIFIED: 0 events", flush=True)
            print("Parsed file:", output, flush=True)
            return output

        # Stage 1: Enrich events into a temporary file.
        enriched_file = temporary / "enriched.jsonl"

        with enriched_file.open("xb") as destination:
            enrichment = subprocess.run(
                [
                    "python3", str(project / "enrich_mainnet_events.py"),
                    "--chunks", str(temporary),
                    "--metadata", str(METADATA)
                ],
                stdout=destination,
                check=True
            )

        # Stage 2: Parse from the completed enrichment file.
        with enriched_file.open("rb") as source, staging.open("x") as destination:
            parser = subprocess.run(
                [
                    "docker", "run", "--rm", "-i",
                    "--network", "none",
                    "--entrypoint", "node",
                    "-v", f"{project / 'prepare_mainnet_import.js'}:/app/prepare_mainnet_import.js:ro",
                    "-w", "/app",
                    "influence-server",
                    "/app/prepare_mainnet_import.js"
                ],
                stdin=source,
                stdout=destination,
                stderr=subprocess.PIPE,
                text=True,
                check=True
            )

        import re

        manifest_path = CHUNKS / folder_name / "manifest.json"
        manifest = json.loads(manifest_path.read_text())

        matches = re.findall(
            r"MAINNET_IMPORT_PREVIEW (\{[^\n]+\})",
            parser.stderr
        )

        if len(matches) != 1:
            raise RuntimeError("Missing or ambiguous parser summary")

        summary = json.loads(matches[0])

        if (summary["total"] != manifest["event_count"]
                or summary["failed"] != 0
                or summary["total"] !=
                   summary["parsed"] + summary["ignored"]
                   + summary["unhandled"] + summary["failed"]):
            raise RuntimeError("Parser summary does not match archive")

        records = 0
        with staging.open() as source:
            for line_number, line in enumerate(source, 1):
                if not line.strip():
                    raise RuntimeError(
                        f"Empty JSONL record at line {line_number}"
                    )

                try:
                    json.loads(line)
                except json.JSONDecodeError as error:
                    excerpt = line[
                        max(0, error.pos - 80):error.pos + 80
                    ]
                    raise RuntimeError(
                        f"Malformed JSONL at line {line_number}, "
                        f"column {error.colno}, "
                        f"length {len(line)}: "
                        f"{excerpt!r}"
                    ) from error

                records += 1

        if records != summary["parsed"]:
            raise RuntimeError(
                f"Parsed JSONL record count mismatch: "
                f"expected={summary['parsed']}, actual={records}, "
                f"raw={summary['total']}, "
                f"ignored={summary['ignored']}, "
                f"unhandled={summary['unhandled']}, "
                f"failed={summary['failed']}"
            )

        staging.replace(output)
        print("PARSING VERIFIED:", summary, flush=True)
        print("Parsed file:", output, flush=True)
        return output


def validate_prepared_file(start, end):
    """Validate an existing parsed file before database import."""
    path = CHECKPOINTS / f"parsed-{start}-{end}.jsonl"
    if not path.is_file():
        raise RuntimeError("Prepared file missing: " + str(path))

    count = 0
    previous = None
    identities = set()

    with path.open() as source:
        for line in source:
            if not line.strip():
                raise RuntimeError("Empty line in prepared file")

            event = json.loads(line)

            order = (
                event["blockNumber"],
                event["transactionIndex"],
                event["logIndex"]
            )

            if not start <= order[0] <= end:
                raise RuntimeError("Event outside expected block range")

            if previous is not None and order < previous:
                raise RuntimeError("Events are not in canonical order")

            previous = order

            identity = (
                event["transactionHash"],
                event["logIndex"],
                event["event"]
            )

            if identity in identities:
                raise RuntimeError("Duplicate event identity")

            identities.add(identity)

            if event["lastProcessed"] is not None:
                raise RuntimeError("Prepared event already processed")

            count += 1

    print(f"PREPARED FILE VERIFIED: {count} events", flush=True)
    return path, count



def import_prepared_events(path, expected_count):
    """Import validated events into V6 only. Requires an active marker."""
    marker = CHECKPOINTS / "replay-in-progress.json"

    if not marker.is_file():
        raise RuntimeError("REFUSING: No active replay marker")

    state = json.loads(marker.read_text())

    if state["database"] != DB or state["phase"] != "prepared":
        raise RuntimeError("REFUSING: Unexpected replay phase")

    if (state["prepared_events"] != expected_count
            or state["prepared_file"] != str(path)):
        raise RuntimeError("REFUSING: Prepared input differs from marker")

    command = [
        "docker", "exec", "-i", MONGO_CONTAINER,
        "mongoimport",
        "--db", DB,
        "--collection", "events",
        "--type", "json",
        "--mode", "insert",
        "--stopOnError",
        "--file", "/dev/stdin"
    ]

    import hashlib

    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()

        if digest != state["prepared_sha256"]:
            raise RuntimeError(
                "REFUSING: Prepared input checksum mismatch"
            )

        if expected_count == 0:
            print("EMPTY CHUNK: No events to import", flush=True)
        else:
            print("IMPORTING:", expected_count, "events into", DB, flush=True)
            source.seek(0)
            subprocess.run(command, stdin=source, check=True)

    # Confirm that exactly the expected events were inserted.
    js = """
const d = db.getSiblingDB("influence_mainnet_replay_v6");
print(JSON.stringify({
    total: d.events.countDocuments({}),
    processed: d.events.countDocuments({lastProcessed: {$ne: null}}),
    pending: d.events.countDocuments({
        lastProcessed: null,
        removed: {$ne: true}
    })
}));
"""
    response = run([
        "docker", "exec", MONGO_CONTAINER,
        "mongosh", "--quiet", "--eval", js
    ])

    counts = json.loads(response.stdout.strip())
    checkpoint = json.loads(
        (CHECKPOINTS / "replay-progress.json").read_text()
    )
    previous = checkpoint["processed_events"]

    expected = {
        "total": previous + expected_count,
        "processed": previous,
        "pending": expected_count
    }

    if counts != expected:
        raise RuntimeError(
            f"IMPORT VERIFICATION FAILED: {counts}; expected {expected}. "
            "Do not retry without investigating."
        )

    print("IMPORT VERIFIED:", counts, flush=True)

    # Record successful import before starting event handlers.
    import os
    state["phase"] = "imported"
    temporary = marker.with_suffix(".tmp")

    with temporary.open("x") as f:
        json.dump(state, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())

    temporary.replace(marker)

    directory_fd = os.open(str(CHECKPOINTS), os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)

    print("IMPORT PHASE RECORDED", flush=True)
    return 0


def replay_imported_events(expected_count):
    """Replay pending V6 events through original Influence handlers."""
    import os

    marker = CHECKPOINTS / "replay-in-progress.json"
    state = json.loads(marker.read_text())

    if state["database"] != DB or state["phase"] != "imported":
        raise RuntimeError("REFUSING: Unexpected replay marker")

    # Mark replay as started before invoking any event handlers.
    state["phase"] = "replaying"
    temporary = marker.with_suffix(".tmp")

    with temporary.open("x") as f:
        json.dump(state, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())

    temporary.replace(marker)

    # Make the replay phase transition durable before running handlers.
    directory_fd = os.open(str(CHECKPOINTS), os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)

    script = Path(__file__).resolve().parent / "mainnet_replay_v6.js"

    command = [
        "docker", "run", "--rm",
        "--network", f"container:{MONGO_CONTAINER}",
        "--entrypoint", "node",
        "-v", f"{script}:/app/mainnet_replay_v6.js:ro",
        "-w", "/app",
        "influence-server",
        "/app/mainnet_replay_v6.js",
        f"--db={DB}",
        f"--max-events={expected_count}"
    ]

    if expected_count == 0:
        print("EMPTY CHUNK: Skipping event handlers", flush=True)
    else:
        print("REPLAYING:", expected_count, "events", flush=True)
        subprocess.run(command, check=True)

    checkpoint = json.loads(
        (CHECKPOINTS / "replay-progress.json").read_text()
    )
    expected_total = checkpoint["processed_events"] + expected_count

    js = """
const d = db.getSiblingDB("influence_mainnet_replay_v6");
print(JSON.stringify({
    total: d.events.countDocuments({}),
    processed: d.events.countDocuments({lastProcessed: {$ne: null}}),
    pending: d.events.countDocuments({lastProcessed: null})
}));
"""
    response = run([
        "docker", "exec", MONGO_CONTAINER,
        "mongosh", "--quiet", "--eval", js
    ])
    counts = json.loads(response.stdout.strip())

    if counts != {
        "total": expected_total,
        "processed": expected_total,
        "pending": 0
    }:
        raise RuntimeError(
            f"REPLAY VERIFICATION FAILED: {counts}. "
            "Do not retry automatically."
        )

    print("REPLAY VERIFIED:", counts, flush=True)
    return expected_total



def create_recovery_snapshot(end):
    """Create and verify a V6 MongoDB recovery snapshot."""
    import hashlib
    import os

    marker = CHECKPOINTS / "replay-in-progress.json"
    state = json.loads(marker.read_text())

    if (state["database"] != DB
            or state["phase"] != "replaying"
            or state["to_block"] != end):
        raise RuntimeError("REFUSING: Unexpected snapshot phase")

    output = CHECKPOINTS / f"v6-block-{end}.archive.gz"
    temporary = CHECKPOINTS / f"v6-block-{end}.archive.gz.tmp"

    if output.exists() or temporary.exists():
        raise RuntimeError("REFUSING: Recovery snapshot already exists")

    command = [
        "docker", "exec", MONGO_CONTAINER,
        "mongodump",
        "--db", DB,
        "--archive",
        "--gzip"
    ]

    print("CREATING RECOVERY SNAPSHOT:", output, flush=True)

    try:
        with temporary.open("xb") as destination:
            subprocess.run(command, stdout=destination, check=True)
            destination.flush()
            os.fsync(destination.fileno())

        # Verify compressed archive integrity.
        subprocess.run(
            ["gzip", "-t", str(temporary)],
            check=True
        )

        # Verify MongoDB can read the archive structure.
        with temporary.open("rb") as source:
            subprocess.run(
                [
                    "docker", "exec", "-i", MONGO_CONTAINER,
                    "mongorestore",
                    "--archive",
                    "--gzip",
                    "--dryRun",
                    "--nsInclude", f"{DB}.*"
                ],
                stdin=source,
                stdout=subprocess.DEVNULL,
                check=True
            )

        digest = hashlib.sha256()
        with temporary.open("rb") as source:
            for block in iter(
                lambda: source.read(1024 * 1024), b""
            ):
                digest.update(block)

        checksum = digest.hexdigest()
        temporary.replace(output)

    except Exception:
        # Keep incomplete snapshot for investigation.
        # The replay marker remains in place.
        raise

    print("RECOVERY SNAPSHOT VERIFIED:", output, flush=True)
    print("SHA-256:", checksum, flush=True)

    return output, checksum



def finalize_checkpoint(end, processed_total, backup, checksum):
    """Publish verified recovery checkpoint before clearing replay marker."""
    import os

    marker = CHECKPOINTS / "replay-in-progress.json"
    progress = CHECKPOINTS / "replay-progress.json"

    state = json.loads(marker.read_text())
    previous = json.loads(progress.read_text())

    if (state["database"] != DB
            or state["phase"] != "replaying"
            or state["to_block"] != end
            or previous["completed_through_block"] != state["previous_checkpoint"]
            or previous["processed_events"] + state["prepared_events"]
                != processed_total):
        raise RuntimeError("REFUSING: Inconsistent checkpoint state")

    if not backup.is_file():
        raise RuntimeError("REFUSING: Verified backup missing")

    import hashlib
    if hashlib.sha256(backup.read_bytes()).hexdigest() != checksum:
        raise RuntimeError("REFUSING: Backup checksum mismatch")

    # Recheck MongoDB immediately before publishing the checkpoint.
    js = """
const d = db.getSiblingDB("influence_mainnet_replay_v6");
print(JSON.stringify({
    total: d.events.countDocuments({}),
    processed: d.events.countDocuments({lastProcessed: {$ne: null}}),
    pending: d.events.countDocuments({lastProcessed: null})
}));
"""
    response = run([
        "docker", "exec", MONGO_CONTAINER,
        "mongosh", "--quiet", "--eval", js
    ])
    counts = json.loads(response.stdout.strip())
    expected_counts = {
        "total": processed_total,
        "processed": processed_total,
        "pending": 0
    }

    if counts != expected_counts:
        raise RuntimeError(
            f"REFUSING CHECKPOINT: MongoDB counts {counts}, "
            f"expected {expected_counts}"
        )

    print("FINAL DATABASE VERIFICATION PASSED:", counts, flush=True)

    completed = {
        "database": DB,
        "completed_through_block": end,
        "processed_events": processed_total,
        "pending_events": 0,
        "backup": str(backup),
        "backup_sha256": checksum
    }

    temporary = progress.with_suffix(".json.tmp")

    with temporary.open("x") as f:
        json.dump(completed, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())

    temporary.replace(progress)

    # Make checkpoint replacement durable before removing recovery marker.
    directory = os.open(str(CHECKPOINTS), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)

    marker.unlink()

    print("CHECKPOINT COMPLETE:", end, flush=True)
    print("Total processed events:", processed_total, flush=True)
    print("Recovery backup:", backup, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--prepare-only", action="store_true",
                        help="Verify archive, checkpoint and database without writes")
    args = parser.parse_args()

    if args.start < 331000 or args.start % 1000:
        raise SystemExit("Invalid start block")

    end = args.start + 999
    folder = CHUNKS / f"blocks_{args.start}_{end}"
    manifest_path = folder / "manifest.json"
    metadata_path = METADATA / f"blocks_{args.start}_{end}.metadata.json"

    if not manifest_path.is_file() or not metadata_path.is_file():
        raise SystemExit("Missing chunk or metadata")

    manifest = json.loads(manifest_path.read_text())

    if (manifest["from_block"] != args.start
            or manifest["to_block"] != end):
        raise SystemExit("Unexpected chunk range")

    # Verify source archive and its matching metadata before any writes.
    import hashlib

    if manifest.get("chain_id") != "0x534e5f4d41494e":
        raise SystemExit("REFUSING: Archive is not Starknet Mainnet")

    archive = folder / manifest["archive"]["filename"]
    if not archive.is_file():
        raise SystemExit("REFUSING: Archive file missing")

    digest = hashlib.sha256()
    with archive.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)

    if digest.hexdigest() != manifest["archive"]["sha256"]:
        raise SystemExit("REFUSING: Archive SHA-256 mismatch")

    metadata = json.loads(metadata_path.read_text())

    if (metadata.get("schema") != "influence-block-metadata-v1"
            or metadata.get("chain_id") != manifest["chain_id"]
            or metadata.get("from_block") != args.start
            or metadata.get("to_block") != end
            or metadata.get("archive_sha256")
                != manifest["archive"]["sha256"]):
        raise SystemExit("REFUSING: Metadata identity mismatch")

    print("Archive SHA-256 verified")
    print("Metadata association verified")
    print(f"V6 chunk: {args.start}–{end}")
    print(f"Raw events: {manifest['event_count']}")
    print(f"Archive SHA-256: {manifest['archive']['sha256']}")
    print(f"Database: {DB}")

    if args.dry_run:
        print("DRY RUN: no database changes")
        return

    # Read-only MongoDB preflight. No import or replay yet.
    js = """
const d = db.getSiblingDB("influence_mainnet_replay_v6");
const total = d.events.countDocuments({});
const pending = d.events.countDocuments({
    lastProcessed: null,
    removed: {$ne: true}
});
const processed = d.events.countDocuments({
    lastProcessed: {$ne: null}
});
print(JSON.stringify({total, pending, processed}));
"""
    result = run([
        "docker", "exec", MONGO_CONTAINER,
        "mongosh", "--quiet", "--eval", js
    ])
    state = json.loads(result.stdout.strip())

    print("MongoDB preflight:", state)

    checkpoint_path = CHECKPOINTS / "replay-progress.json"
    marker_path = CHECKPOINTS / "replay-in-progress.json"

    if marker_path.exists():
        raise SystemExit(
            "REFUSING: Previous replay may be incomplete: "
            + str(marker_path)
        )

    checkpoint = json.loads(checkpoint_path.read_text())

    if checkpoint["database"] != DB:
        raise SystemExit("REFUSING: Wrong checkpoint database")

    if args.start != checkpoint["completed_through_block"] + 1:
        raise SystemExit("REFUSING: Non-consecutive chunk")

    expected = checkpoint["processed_events"]

    if state != {
        "total": expected,
        "pending": 0,
        "processed": expected
    }:
        raise SystemExit("REFUSING: Database differs from checkpoint")

    backup = Path(checkpoint["backup"])
    if not backup.is_file():
        raise SystemExit("REFUSING: Recovery backup missing")

    import hashlib
    h = hashlib.sha256()
    with backup.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)

    if h.hexdigest() != checkpoint["backup_sha256"]:
        raise SystemExit("REFUSING: Recovery backup checksum mismatch")

    print("PREFLIGHT PASSED")
    print("Completed through:", checkpoint["completed_through_block"])
    print("Next chunk:", args.start, "-", end)
    print("Recovery backup verified")
    if args.prepare_only:
        output = prepare_chunk(args.start, end)
        print("PREPARE-ONLY PASSED")
        print("Validated parsed output:", output)
        print("No marker or database changes")
        return

    # Validate the prepared input before marking execution in progress.
    prepared_path, prepared_count = validate_prepared_file(
        args.start, end
    )

    print("Ready to import:", prepared_count, "events")
    print("Prepared file:", prepared_path)

    # Pilot safety gate: first automated V6 replay.
    if args.start == 331000:
        if (prepared_count != 605
                or manifest["archive"]["sha256"] !=
                "f02d3079c2f2b267ad003600237ec08364222714c780a1e2005ab031f6a9af29"):
            raise RuntimeError("REFUSING: Pilot input differs from verified preparation")

    # Bind this execution to the exact validated input file.
    prepared_digest = hashlib.sha256()
    with prepared_path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            prepared_digest.update(block)

    prepared_sha256 = prepared_digest.hexdigest()

    # Durable marker: must exist before any future database writes.
    # A subsequent run refuses to proceed while this file exists.
    marker_data = {
        "database": DB,
        "from_block": args.start,
        "to_block": end,
        "archive_sha256": manifest["archive"]["sha256"],
        "previous_checkpoint": checkpoint["completed_through_block"],
        "prepared_file": str(prepared_path),
        "prepared_events": prepared_count,
        "prepared_sha256": prepared_sha256,
        "phase": "prepared"
    }

    with marker_path.open("x") as f:
        json.dump(marker_data, f, indent=2)
        f.write("\n")
        f.flush()
        import os
        os.fsync(f.fileno())

    # Ensure the new marker's directory entry is durable.
    directory_fd = os.open(str(CHECKPOINTS), os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)

    print("IN-PROGRESS MARKER CREATED:", marker_path)

    try:
        import_prepared_events(prepared_path, prepared_count)
        processed_total = replay_imported_events(prepared_count)
        backup, checksum = create_recovery_snapshot(end)
        finalize_checkpoint(end, processed_total, backup, checksum)
    except Exception:
        print(
            "REPLAY INTERRUPTED — recovery marker preserved. "
            "Do not automatically retry.",
            flush=True
        )
        raise

    print(f"V6 CHUNK COMPLETE: {args.start}-{end}", flush=True)


if __name__ == "__main__":
    main()
