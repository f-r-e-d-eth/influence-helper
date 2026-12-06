"""Offline recovery classification tests; never touch Docker or MongoDB."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recovery_check


class RecoveryTests(unittest.TestCase):
    def test_synthetic_scenarios(self):
        expected = {
            "ready": "READY",
            "incomplete": "INCOMPLETE_OR_MISSING_SNAPSHOT",
            "snapshot": "SNAPSHOT_READY",
            "delta-failed": "DELTA_REVIEW",
            "verified": "READY",
            "inconsistent": "MULTIPLE_UNVERIFIED",
        }
        for scenario, status in expected.items():
            with self.subTest(scenario=scenario):
                self.assertEqual(
                    recovery_check.assess(**recovery_check.SIMULATIONS[scenario])["status"],
                    status,
                )

    def test_progress_alone_does_not_count_as_verified(self):
        self.assertEqual(
            recovery_check.assess(18_099_999, 17_999_999)["status"],
            "INCOMPLETE_OR_MISSING_SNAPSHOT",
        )

    def test_missing_progress(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(recovery_check.inspect(Path(d))["status"], "NOT_INSTALLED")

    def test_real_files_snapshot_and_failed_delta(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            snapshots = root / "v12_data/snapshots"
            verification = root / "v12_data/verification"
            deltas = root / "v12_data/deltas"
            for folder in (snapshots, verification, deltas):
                folder.mkdir(parents=True, exist_ok=True)
            (snapshots / "progress.json").write_text(json.dumps({
                "database": "v12_reconstruction", "last_completed": 18_099_999
            }))
            (verification / "apply-17999999.json").write_text(
                json.dumps({"status": "applied_checkpoint_verified"})
            )
            snap = snapshots / "v12-block-18099999.archive.gz"
            snap.write_bytes(b"dummy")
            (snapshots / "v12-block-18099999.json").write_text(json.dumps({
                "database": "v12_reconstruction",
                "completed_through_block": 18_099_999,
                "archive": snap.name, "archive_bytes": 5,
                "status": "unverified_candidate",
            }))
            self.assertEqual(recovery_check.inspect(root)["status"], "SNAPSHOT_READY")
            (deltas / "v12-delta-18000000-18099999.tar.gz").write_bytes(b"dummy")
            (verification / "apply-18099999.json").write_text(json.dumps({"status": "failed"}))
            report = recovery_check.inspect(root)
            self.assertEqual(report["status"], "DELTA_REVIEW")
            self.assertFalse(report["automatic_resume_safe"])

    def test_invalid_boundary(self):
        with self.assertRaises(ValueError):
            recovery_check.assess(18_099_998, 17_999_999)

    def test_multiple_unverified_blocks_never_auto_resume(self):
        result = recovery_check.assess(18_199_999, 17_999_999)
        self.assertEqual(result["status"], "MULTIPLE_UNVERIFIED")
        self.assertFalse(result["automatic_resume_safe"])


if __name__ == "__main__":
    unittest.main()
