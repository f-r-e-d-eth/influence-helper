"""Offline tests for the read-only V12 checkpoint detector."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chain_tip


class ChainTipTests(unittest.TestCase):
    def test_ready_with_margin(self):
        r = chain_tip.readiness(17_999_999, 19_085_458)
        self.assertEqual(r["next_start"], 18_000_000)
        self.assertEqual(r["next_end"], 18_099_999)
        self.assertEqual(r["status"], "READY")

    def test_waiting_below_threshold(self):
        r = chain_tip.readiness(17_999_999, 18_100_098)
        self.assertEqual(r["required_juno_block"], 18_100_099)
        self.assertEqual(r["status"], "WAITING")
        self.assertEqual(r["blocks_to_wait"], 1)

    def test_exact_threshold(self):
        self.assertEqual(chain_tip.readiness(17_999_999, 18_100_099)["status"], "READY")

    def test_initial_bootstrap(self):
        r = chain_tip.readiness(-1, 100_099)
        self.assertEqual((r["next_start"], r["next_end"], r["status"]), (0, 99_999, "READY"))

    def test_invalid_inputs(self):
        for args in [(17_999_998, 19_085_458, 100), (17_999_999, -5, 100),
                     (17_999_999, 19_085_458, -1), (17_999_999, 19_085_458, 100001)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                chain_tip.readiness(*args)

    def test_requires_verified_journal(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            progress = base / "progress.json"
            journal = base / "apply-17999999.json"
            progress.write_text(json.dumps({"database": "v12_reconstruction",
                                            "last_completed": 17_999_999}))
            with self.assertRaises(FileNotFoundError):
                chain_tip.last_verified(progress, base)
            journal.write_text(json.dumps({"status": "applied_checkpoint_verified"}))
            self.assertEqual(chain_tip.last_verified(progress, base), 17_999_999)
            journal.write_text(json.dumps({"status": "applying"}))
            with self.assertRaises(ValueError):
                chain_tip.last_verified(progress, base)

    def test_rpc_response_parsing(self):
        with patch.object(chain_tip.subprocess, "run") as run:
            run.return_value.stdout = "19085458\\n"
            self.assertEqual(chain_tip.latest_juno_block("influence-juno-mainnet", "influence-server:latest"), 19085458)
            command = run.call_args.args[0]
            self.assertIn("container:influence-juno-mainnet", command)
            self.assertEqual(command[0:3], ["docker", "run", "--rm"])
            run.return_value.stdout = "bad"
            with self.assertRaises(ValueError):
                chain_tip.latest_juno_block("influence-juno-mainnet", "influence-server:latest")


if __name__ == "__main__":
    unittest.main()
