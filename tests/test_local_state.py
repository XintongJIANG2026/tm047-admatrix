"""Persistence tests use synthetic bytes only."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core import DataError
from local_state import LocalState


class LocalStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = LocalState(Path(self.tmp.name) / 'private')

    def test_roundtrip_and_permissions(self):
        raw = 'synthetic\t123\n'.encode()
        meta = {'filename': 'test.tsv', 'title': 'Synthetic report'}
        self.state.save_snapshot(raw, meta)
        self.assertEqual(self.state.load_snapshot(), (raw, meta))
        self.assertEqual(self.state.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.state.directory.stat().st_mode & 0o777, 0o700)

    def test_corruption_does_not_return_demo(self):
        self.state.save_snapshot(b'test', {})
        payload = json.loads(self.state.path.read_text())
        payload['sha256'] = 'wrong'
        self.state.path.write_text(json.dumps(payload))
        with self.assertRaises(DataError): self.state.load_snapshot()

    def test_clear_preserves_recoverable_copy(self):
        self.state.save_snapshot(b'test', {})
        self.state.clear_active()
        self.assertIsNone(self.state.load_snapshot())
        self.assertTrue((self.state.directory / 'previous_snapshot.json').is_file())

    def test_reject_unknown_fields_and_empty(self):
        with self.assertRaises(DataError): self.state.save_snapshot(b'', {})
        with self.assertRaises(DataError): self.state.save_snapshot(b'test', {'access_token': 'synthetic'})

    def test_symlink_cannot_overwrite_target(self):
        target = Path(self.tmp.name) / 'target'
        target.write_text('unchanged')
        self.state.directory.mkdir()
        self.state.path.symlink_to(target)
        with self.assertRaises(DataError): self.state.save_snapshot(b'test', {})
        self.assertEqual(target.read_text(), 'unchanged')


if __name__ == '__main__': unittest.main()
