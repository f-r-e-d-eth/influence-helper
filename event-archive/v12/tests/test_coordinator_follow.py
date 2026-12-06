"""Offline tests: follow mode must preserve the fixed-endpoint path."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import coordinator


class FollowTests(unittest.TestCase):
    def test_check_ready_is_read_only(self):
        with patch.object(coordinator, "STOP_FILE", Mock(is_file=Mock(return_value=False))), \
             patch.object(coordinator, "run_to") as run_to, \
             patch.object(coordinator, "check_disk") as disk:
            report = coordinator.follow(check_only=True,
                                        simulated_last=17_999_999,
                                        simulated_latest=18_100_099)
            self.assertEqual(report["status"], "READY")
            run_to.assert_not_called()
            disk.assert_not_called()

    def test_check_waiting_is_read_only(self):
        with patch.object(coordinator, "STOP_FILE", Mock(is_file=Mock(return_value=False))), \
             patch.object(coordinator, "run_to") as run_to:
            report = coordinator.follow(check_only=True,
                                        simulated_last=17_999_999,
                                        simulated_latest=18_100_098)
            self.assertEqual(report["blocks_to_wait"], 1)
            run_to.assert_not_called()

    def test_follow_processes_one_interval_then_stops(self):
        calls = []
        def block(end):
            calls.append(end)
        with patch.object(coordinator, "STOP_FILE", Mock(is_file=Mock(side_effect=[False, False, False, True]))), \
             patch.object(coordinator, "last_verified", return_value=17_999_999), \
             patch.object(coordinator, "latest_juno_block", return_value=19_091_334), \
             patch.object(coordinator, "check_disk"), \
             patch.object(coordinator, "run_to", side_effect=block):
            coordinator.follow()
        self.assertEqual(calls, [18_099_999])

    def test_unavailable_rpc_retries_without_running(self):
        with patch.object(coordinator, "STOP_FILE", Mock(is_file=Mock(side_effect=[False, False, True]))), \
             patch.object(coordinator, "last_verified", return_value=17_999_999), \
             patch.object(coordinator, "latest_juno_block",
                          side_effect=coordinator.subprocess.TimeoutExpired("docker", 60)), \
             patch.object(coordinator, "wait_for_stop") as idle, \
             patch.object(coordinator, "run_to") as run_to:
            coordinator.follow()
        idle.assert_called_once()
        run_to.assert_not_called()

    def test_simulation_cannot_trigger_reconstruction(self):
        with self.assertRaises(ValueError):
            coordinator.follow(simulated_last=17_999_999, simulated_latest=19_091_334)

    def test_invalid_poll_interval(self):
        with self.assertRaises(ValueError):
            coordinator.follow(poll_seconds=0, check_only=True)


if __name__ == "__main__":
    unittest.main()
