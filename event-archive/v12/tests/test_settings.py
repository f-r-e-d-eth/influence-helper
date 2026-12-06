"""Offline tests for isolated deployment resource configuration."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import settings


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.base = json.loads((settings.ROOT / "settings.json").read_text())

    def load(self, changed):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.json"
            p.write_text(json.dumps(changed))
            with patch.object(settings, "CONFIG", p):
                return settings.load_settings()

    def test_production_settings(self):
        self.assertEqual(self.load(self.base)["database"], "v12_reconstruction")

    def test_isolated_test_names(self):
        d = json.loads((settings.ROOT / "settings.test.example.json").read_text())
        s = self.load(d)
        self.assertNotEqual(s["mongo_volume"], self.base["mongo_volume"])
        self.assertNotEqual(s["delta_port"], self.base["delta_port"])

    def test_duplicate_container_names_rejected(self):
        d = dict(self.base, worker_container=self.base["mongo_container"])
        with self.assertRaises(ValueError):
            self.load(d)

    def test_unsafe_database_name_rejected(self):
        d = dict(self.base, database="influence_mainnet")
        with self.assertRaises(ValueError):
            self.load(d)

    def test_invalid_cache_rejected(self):
        d = dict(self.base, mongo_cache_gb=0)
        with self.assertRaises(ValueError):
            self.load(d)

    def test_invalid_restore_workers_rejected(self):
        d = dict(self.base, restore_parallel_collections=0)
        with self.assertRaises(ValueError):
            self.load(d)

    def test_invalid_port_rejected(self):
        d = dict(self.base, delta_port=27019.5)
        with self.assertRaises(ValueError):
            self.load(d)


if __name__ == "__main__":
    unittest.main()
