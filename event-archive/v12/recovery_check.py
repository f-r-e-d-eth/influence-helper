#!/usr/bin/env python3
"""Read-only assessment of V12 checkpoint recovery state.

This tool does not restart a producer, apply a delta, remove files or update
progress. It deliberately reports ambiguous states for manual investigation.
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INTERVAL = 100_000
VALID_JOURNAL_STATUS = "applied_checkpoint_verified"


def valid_boundary(block):
    return type(block) is int and block >= -1 and (block + 1) % INTERVAL == 0


def assess(producer_block, verified_block, snapshot=False, delta=False,
           journal_status=None):
    """Assess *local evidence*, without treating producer progress as verification."""
    if not valid_boundary(producer_block) or not valid_boundary(verified_block):
        raise ValueError("Invalid 100k checkpoint boundary")
    if producer_block < verified_block:
        return {
            "status": "INCONSISTENT",
            "explanation": "Verified journal is ahead of producer progress",
            "automatic_resume_safe": False,
        }
    if producer_block > verified_block + INTERVAL:
        return {
            "status": "MULTIPLE_UNVERIFIED",
            "explanation": "Producer is more than one checkpoint ahead of verified state",
            "automatic_resume_safe": False,
        }
    if producer_block == verified_block:
        return {
            "status": "READY",
            "explanation": "Producer progress matches the latest verified delta journal",
            "automatic_resume_safe": True,
        }
    if journal_status == VALID_JOURNAL_STATUS:
        return {
            "status": "INCONSISTENT",
            "explanation": "A verified current journal is missing from verified-chain evidence",
            "automatic_resume_safe": False,
        }
    if journal_status is not None and not delta:
        return {
            "status": "INCONSISTENT",
            "explanation": "Current journal exists but its delta package is missing",
            "automatic_resume_safe": False,
        }
    if delta:
        return {
            "status": "DELTA_REVIEW",
            "explanation": "Delta package exists but is not verified; disposable DB may be partially modified",
            "automatic_resume_safe": False,
        }
    if snapshot:
        return {
            "status": "SNAPSHOT_READY",
            "explanation": "Producer advanced and snapshot exists; delta generation/verification remains",
            "automatic_resume_safe": False,
        }
    return {
        "status": "INCOMPLETE_OR_MISSING_SNAPSHOT",
        "explanation": "Producer advanced but target snapshot is missing",
        "automatic_resume_safe": False,
    }


def load_json(path):
    return json.loads(path.read_text())


def inspect(root=ROOT):
    """Inspect on-disk state. Never trust a journal filename alone."""
    data = root / "v12_data"
    snapshots = data / "snapshots"
    verification = data / "verification"
    deltas = data / "deltas"
    progress_file = snapshots / "progress.json"
    if not progress_file.is_file():
        return {
            "status": "NOT_INSTALLED",
            "explanation": "No producer progress.json; cannot assess recovery",
            "automatic_resume_safe": False,
        }

    progress = load_json(progress_file)
    if progress.get("database") != "v12_reconstruction":
        raise ValueError("Unexpected producer database")
    producer = progress.get("last_completed")
    if not valid_boundary(producer):
        raise ValueError("Invalid producer checkpoint")

    # Find the most recent *verified* journal at or below producer progress.
    # A complete journal is evidence of verification, not proof of a valid
    # contiguous history or of the disposable DB's actual present contents.
    verified = -1
    for path in verification.glob("apply-*.json"):
        suffix = path.stem.removeprefix("apply-")
        if not suffix.isdecimal():
            continue
        block = int(suffix)
        if not valid_boundary(block):
            continue
        record = load_json(path)
        if record.get("status") == VALID_JOURNAL_STATUS and block <= producer:
            verified = max(verified, block)

    target = producer
    snapshot = snapshots / f"v12-block-{target}.archive.gz"
    metadata = snapshots / f"v12-block-{target}.json"
    start = target - INTERVAL + 1
    delta = deltas / f"v12-delta-{start}-{target}.tar.gz"
    journal = verification / f"apply-{target}.json"
    journal_status = load_json(journal).get("status") if journal.is_file() else None

    # A standalone historical archive or corrupt metadata is insufficient.
    snapshot_ready = False
    if target >= 0 and snapshot.is_file() and metadata.is_file():
        meta = load_json(metadata)
        snapshot_ready = (
            meta.get("database") == "v12_reconstruction"
            and meta.get("completed_through_block") == target
            and meta.get("archive") == snapshot.name
            and meta.get("archive_bytes") == snapshot.stat().st_size
            and meta.get("status") == "unverified_candidate"
        )

    result = assess(producer, verified, snapshot_ready, delta.is_file(), journal_status)
    result.update({
        "producer_completed": producer,
        "latest_verified_journal": verified,
        "snapshot_metadata_present": snapshot_ready,
        "delta_package_present": delta.is_file(),
        "target_journal_status": journal_status,
    })
    # Do not advertise safe automatic resume: this detector cannot validate
    # database state or delta provenance, even when local markers match.
    result["automatic_resume_safe"] = False
    return result


SIMULATIONS = {
    "ready": dict(producer_block=17_999_999, verified_block=17_999_999),
    "incomplete": dict(producer_block=18_099_999, verified_block=17_999_999),
    "snapshot": dict(producer_block=18_099_999, verified_block=17_999_999, snapshot=True),
    "delta-failed": dict(producer_block=18_099_999, verified_block=17_999_999,
                         snapshot=True, delta=True, journal_status="failed"),
    "verified": dict(producer_block=18_099_999, verified_block=18_099_999),
    "inconsistent": dict(producer_block=18_199_999, verified_block=17_999_999),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulate", choices=sorted(SIMULATIONS),
                        help="Use a synthetic checkpoint state; no files are read")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = assess(**SIMULATIONS[args.simulate]) if args.simulate else inspect()
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"RECOVERY STATUS: {result['status']}")
        print(result["explanation"])
        print("No changes made. Automatic recovery is not enabled.")


if __name__ == "__main__":
    main()
