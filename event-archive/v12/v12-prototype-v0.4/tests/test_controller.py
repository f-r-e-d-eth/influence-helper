import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

FILE = Path(__file__).resolve().parents[1] / 'controller.py'
spec = importlib.util.spec_from_file_location('controller', FILE)
controller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)

class ControllerTests(unittest.TestCase):
    def test_seven_intervals(self):
        self.assertEqual(controller.plan(0, 699999, 100000), [
            (i, i+99999) for i in range(0, 700000, 100000)
        ])

    def test_unaligned_rejected(self):
        for values in [(1, 99999, 100000), (0, 100000, 100000), (0, 99999, 1000)]:
            with self.assertRaises(ValueError):
                controller.plan(*values)

    def test_atomic_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state.json'
            controller.atomic_json(path, {'last_completed': 99999})
            self.assertIn('99999', path.read_text())
            self.assertFalse((Path(directory) / 'state.json.tmp').exists())

    def test_command_failure_propagates(self):
        with patch.object(controller.subprocess, 'run', side_effect=controller.subprocess.CalledProcessError(1, ['test'])):
            with self.assertRaises(controller.subprocess.CalledProcessError):
                controller.run(['test'])

if __name__ == '__main__':
    unittest.main()

class RecoveryTests(unittest.TestCase):
    def test_resume_from_latest_recorded_archive(self):
        import hashlib, json
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = b'pretend compressed archive for offline test'
            archive = root / 'v12-block-99999.archive.gz'
            archive.write_bytes(data)
            (root / 'v12-block-99999.json').write_text(json.dumps({
                'database': 'v12_reconstruction', 'completed_through_block': 99999,
                'archive': archive.name, 'archive_bytes': len(data),
                'archive_sha256': hashlib.sha256(data).hexdigest(),
                'status': 'unverified_candidate'
            }))
            (root / 'progress.json').write_text(json.dumps({
                'database': 'v12_reconstruction', 'last_completed': 99999, 'status': 'running'
            }))
            self.assertEqual(controller.recovery_start(root, 0, 'v12_reconstruction'), (100000, 99999))
            archive.write_bytes(b'tampered')
            with self.assertRaises(RuntimeError):
                controller.recovery_start(root, 0, 'v12_reconstruction')

    def test_first_interval_recovers_from_bootstrap(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'progress.json').write_text(json.dumps({
                'database': 'v12_reconstruction', 'last_completed': -1, 'status': 'running'
            }))
            import hashlib
            data = b'bootstrap synthetic archive'
            (root / 'v12-bootstrap.archive.gz').write_bytes(data)
            (root / 'v12-bootstrap.json').write_text(json.dumps({
                'database': 'v12_reconstruction', 'completed_through_block': -1,
                'archive': 'v12-bootstrap.archive.gz', 'archive_bytes': len(data),
                'archive_sha256': hashlib.sha256(data).hexdigest(),
                'status': 'unverified_candidate'
            }))
            self.assertEqual(controller.recovery_start(root, 0, 'v12_reconstruction'), (0, -1))

    def test_resume_after_checkpoint_before_progress(self):
        import hashlib, json
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for block in (99999, 199999):
                data = str(block).encode()
                archive = root / f'v12-block-{block}.archive.gz'
                archive.write_bytes(data)
                (root / f'v12-block-{block}.json').write_text(json.dumps({
                    'database': 'v12_reconstruction', 'completed_through_block': block,
                    'archive': archive.name, 'archive_bytes': len(data),
                    'archive_sha256': hashlib.sha256(data).hexdigest(),
                    'status': 'unverified_candidate'
                }))
            (root / 'progress.json').write_text(json.dumps({
                'database': 'v12_reconstruction', 'last_completed': 99999, 'status': 'running'
            }))
            self.assertEqual(controller.recovery_start(root, 0, 'v12_reconstruction'), (200000, 199999))
            self.assertEqual(json.loads((root / 'progress.json').read_text())['last_completed'], 199999)
