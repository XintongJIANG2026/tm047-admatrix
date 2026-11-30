"""Synthetic private staging tests; no enterprise data, credentials or network."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from feishu_staging import FeishuStagingStore, MAX_BYTES, StagingError


class FeishuStagingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='admatrix-stage-synthetic-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.root = self.directory / 'staging'
        self.store = FeishuStagingStore(self.root)
        self.payload = {'activation': False, 'source': {'kind': 'synthetic'},
                        'read': {'values': [[None, 0, '0.00', '独立合成']], 'complete': True}}

    def assert_category(self, category, operation):
        with self.assertRaises(StagingError) as caught:
            operation()
        self.assertEqual(caught.exception.category, category)
        return caught.exception

    def stage_files(self):
        return {path.relative_to(self.root).as_posix(): path.read_bytes()
                for path in self.root.rglob('*') if path.is_file()} if self.root.exists() else {}

    def test_roundtrip_private_permissions_and_bounded_manifest(self):
        receipt = self.store.save(self.payload, secrets=['synthetic-token-never-in-payload'])
        self.assertEqual(set(receipt), {'schemaVersion', 'runId', 'createdAt', 'payloadFile', 'sha256', 'bytes'})
        self.assertEqual(uuid.UUID(receipt['runId']).version, 4)
        stage = self.root / receipt['runId']
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(stage.stat().st_mode & 0o777, 0o700)
        for filename in ('payload.json', 'manifest.json'):
            self.assertEqual((stage / filename).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.store.load(receipt['runId']), self.payload)
        raw = (stage / 'payload.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), receipt['sha256'])
        self.assertEqual(len(raw), receipt['bytes'])
        self.assertNotIn('values', receipt)
        self.assertFalse(any(path.name.startswith('.stage-') for path in self.root.iterdir()))

    def test_each_save_is_immutable_and_active_files_unchanged(self):
        self.root.mkdir(mode=0o700)
        active, previous = self.root / 'active_snapshot.json', self.root / 'previous_snapshot.json'
        active.write_bytes(b'synthetic-active-unchanged')
        previous.write_bytes(b'synthetic-previous-unchanged')
        first = self.store.save(self.payload)
        before = self.stage_files()
        second = self.store.save({'activation': False, 'synthetic': 'second'})
        self.assertNotEqual(first['runId'], second['runId'])
        for name, raw in before.items():
            self.assertEqual((self.root / name).read_bytes(), raw)
        self.assertEqual(active.read_bytes(), b'synthetic-active-unchanged')
        self.assertEqual(previous.read_bytes(), b'synthetic-previous-unchanged')
        with patch('feishu_staging.uuid.uuid4', return_value=uuid.UUID(first['runId'])):
            self.assert_category('stage_exists', lambda: self.store.save({'replacement': True}))
        self.assertEqual(self.store.load(first['runId']), self.payload)

    def test_credentials_literal_escaped_keys_and_numbers_rejected_before_mkdir(self):
        for payload, secret in [({'echo': 'Bearer SYNTHETIC-SECRET-123'}, 'SYNTHETIC-SECRET-123'),
                                ({'echo': 'SYNTHETIC"\\TOKEN'}, 'SYNTHETIC"\\TOKEN'),
                                ({'SYNTHETIC-KEY': 'value'}, 'SYNTHETIC-KEY'),
                                ({'value': 123456789}, '123456789')]:
            with self.subTest(payload=payload):
                self.assert_category('credential_reflection', lambda: self.store.save(payload, secrets=[secret]))
                self.assertFalse(self.root.exists())
        self.assert_category('invalid_secrets', lambda: self.store.save({}, secrets='wrong-iterable-type'))
        self.assert_category('invalid_secrets', lambda: self.store.save({}, secrets=[None]))
        self.assertFalse(self.root.exists())

    def test_non_json_nonfinite_oversize_and_cycles_do_not_create_root(self):
        cyclic = {}; cyclic['cycle'] = cyclic
        for payload in ([], {'v': float('nan')}, {'v': float('inf')}, {'v': float('-inf')},
                        {1: 'numeric key'}, {'tuple': (1, 2)}, {'v': {1, 2}}, cyclic):
            self.assert_category('invalid_payload', lambda: self.store.save(payload))
        self.assert_category('size_limit', lambda: self.store.save({'v': 'x' * (MAX_BYTES + 1)}))
        self.assert_category('size_limit', lambda: self.store.save({'v': '汉' * (MAX_BYTES // 3 + 1)}))
        self.assertFalse(self.root.exists())

    def test_forbidden_relative_and_parent_traversal_roots(self):
        forbidden = self.directory / 'project'
        self.assert_category('forbidden_directory', lambda: FeishuStagingStore(forbidden / 'nested', forbidden_roots=[forbidden]))
        self.assert_category('forbidden_directory', lambda: FeishuStagingStore(Path(__file__).resolve().parents[1] / 'private-stage'))
        self.assert_category('forbidden_directory', lambda: FeishuStagingStore(Path.home() / 'Library/CloudStorage/synthetic-stage'))
        self.assert_category('forbidden_directory', lambda: FeishuStagingStore(Path.home() / 'Library/Mobile Documents/com~apple~CloudDocs/synthetic-stage'))
        self.assert_category('invalid_directory', lambda: FeishuStagingStore(Path('relative')))
        self.assert_category('invalid_directory', lambda: FeishuStagingStore(self.directory / 'a/../b'))
        self.assertFalse(forbidden.exists())

    def test_root_and_ancestor_symlinks_never_followed(self):
        target = self.directory / 'target'; target.mkdir(mode=0o700)
        link = self.directory / 'link'; link.symlink_to(target, target_is_directory=True)
        self.assert_category('unsafe_path', lambda: FeishuStagingStore(link).save(self.payload))
        self.assert_category('unsafe_path', lambda: FeishuStagingStore(link / 'nested').save(self.payload))
        self.assertEqual(list(target.iterdir()), [])

    def test_forbidden_paths_ignore_case_and_unicode_normalization(self):
        forbidden = self.directory / 'ForbiddenSynthetic'
        self.assert_category('forbidden_directory', lambda: FeishuStagingStore(
            self.directory / 'forbiddensynthetic/nested', forbidden_roots=[forbidden]))
        forbidden_unicode = self.directory / '研究Café'
        for spelling in ('研究Cafe\u0301', '研究CAFÉ', '研究CAFE\u0301'):
            self.assert_category('forbidden_directory', lambda: FeishuStagingStore(
                self.directory / spelling / 'nested', forbidden_roots=[forbidden_unicode]))
        self.assertFalse(forbidden.exists())
        self.assertFalse(forbidden_unicode.exists())

    def test_default_cloud_and_project_case_variants_are_forbidden(self):
        for path in (Path.home() / 'library/cloudstorage/synthetic-stage',
                     Path.home() / 'library/mobile documents/com~APPLE~clouddocs/synthetic-stage',
                     Path(__file__).resolve().parents[1].with_name(Path(__file__).resolve().parents[1].name.swapcase()) / 'synthetic-stage'):
            self.assert_category('forbidden_directory', lambda: FeishuStagingStore(path))

    def test_forbidden_root_filesystem_identity_covers_an_alias(self):
        target = self.directory / 'actual-forbidden'; target.mkdir(mode=0o700)
        alias = self.directory / 'forbidden-alias'; alias.symlink_to(target, target_is_directory=True)
        store = FeishuStagingStore(target / 'nested-stage', forbidden_roots=[alias])
        self.assert_category('forbidden_directory', lambda: store.save(self.payload))
        self.assertEqual(list(target.iterdir()), [])

    def test_existing_root_permissions_and_ownership_not_changed(self):
        self.root.mkdir(mode=0o755); self.root.chmod(0o755)
        self.assert_category('insecure_permissions', lambda: self.store.save(self.payload))
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o755)
        self.root.chmod(0o700)
        current_uid = os.getuid()
        with patch('feishu_staging.os.getuid', return_value=current_uid + 1):
            self.assert_category('ownership_mismatch', lambda: self.store.save(self.payload))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_and_invalid_run_ids_do_not_write(self):
        for run_id in ('../active_snapshot.json', 'active_snapshot.json', str(uuid.uuid4()).upper(), 'x', None, str(uuid.UUID(int=0))):
            self.assert_category('invalid_run_id', lambda: self.store.load(run_id))
        self.assert_category('not_found', lambda: self.store.load(str(uuid.uuid4())))
        self.assertFalse(self.root.exists())

    def test_corrupt_payload_manifest_and_extra_files_are_rejected(self):
        receipt = self.store.save(self.payload)
        stage = self.root / receipt['runId']
        original_payload = (stage / 'payload.json').read_bytes()
        original_manifest = (stage / 'manifest.json').read_bytes()
        (stage / 'payload.json').write_bytes(b'{}')
        self.assert_category('corrupt_stage', lambda: self.store.load(receipt['runId']))
        (stage / 'payload.json').write_bytes(original_payload)
        for mutation in ({**receipt, 'runId': str(uuid.uuid4())}, {**receipt, 'payloadFile': '../active_snapshot.json'},
                         {**receipt, 'bytes': True}, {**receipt, 'schemaVersion': True},
                         {**receipt, 'createdAt': '2026-99-99T00:00:00Z'}, {**receipt, 'unexpected': 'field'}):
            (stage / 'manifest.json').write_text(json.dumps(mutation))
            self.assert_category('corrupt_stage', lambda: self.store.load(receipt['runId']))
        (stage / 'manifest.json').write_bytes(original_manifest)
        (stage / 'extra.json').write_bytes(b'{}')
        self.assert_category('corrupt_stage', lambda: self.store.load(receipt['runId']))

    def test_load_rejects_duplicate_json_keys_and_nonfinite_even_with_matching_hash(self):
        receipt = self.store.save(self.payload)
        stage = self.root / receipt['runId']
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":Infinity}', b'[]'):
            (stage / 'payload.json').write_bytes(raw)
            manifest = {**receipt, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
            (stage / 'manifest.json').write_text(json.dumps(manifest))
            self.assert_category('corrupt_stage', lambda: self.store.load(receipt['runId']))

    def test_stage_and_file_symlinks_and_hardlinks_rejected(self):
        receipt = self.store.save(self.payload)
        stage = self.root / receipt['runId']
        raw = (stage / 'payload.json').read_bytes()
        target = self.directory / 'outside.json'; target.write_bytes(raw); target.chmod(0o600)
        (stage / 'payload.json').unlink(); (stage / 'payload.json').symlink_to(target)
        self.assert_category('unsafe_path', lambda: self.store.load(receipt['runId']))
        self.assertEqual(target.read_bytes(), raw)
        (stage / 'payload.json').unlink(); os.link(target, stage / 'payload.json')
        self.assert_category('unsafe_path', lambda: self.store.load(receipt['runId']))
        other_id = str(uuid.uuid4()); (self.root / other_id).symlink_to(stage, target_is_directory=True)
        self.assert_category('unsafe_path', lambda: self.store.load(other_id))

    def test_load_rejects_stage_or_file_permissions(self):
        receipt = self.store.save(self.payload)
        stage = self.root / receipt['runId']
        stage.chmod(0o755)
        self.assert_category('insecure_permissions', lambda: self.store.load(receipt['runId']))
        stage.chmod(0o700); (stage / 'payload.json').chmod(0o644)
        self.assert_category('insecure_permissions', lambda: self.store.load(receipt['runId']))

    def test_substituted_fifo_is_rejected_without_waiting_for_a_writer(self):
        receipt = self.store.save(self.payload)
        stage = self.root / receipt['runId']
        (stage / 'payload.json').unlink()
        os.mkfifo(stage / 'payload.json', 0o600)
        self.assert_category('unsafe_path', lambda: self.store.load(receipt['runId']))

    def test_failed_write_cleans_temp_and_preserves_prior_stage(self):
        first = self.store.save(self.payload)
        before = self.stage_files()
        original_write = self.store._write_file
        def fail_manifest(fd, name, encoded):
            if name == 'manifest.json':
                raise OSError('SYNTHETIC-SENSITIVE-PATH-AND-TOKEN')
            return original_write(fd, name, encoded)
        with patch.object(self.store, '_write_file', side_effect=fail_manifest):
            error = self.assert_category('storage_failure', lambda: self.store.save({'synthetic': 'second'}))
        self.assertNotIn('SYNTHETIC', str(error))
        self.assertEqual(self.stage_files(), before)
        self.assertEqual({path.name for path in self.root.iterdir()}, {first['runId']})

    def test_existing_temporary_or_new_destination_is_never_removed(self):
        self.root.mkdir(mode=0o700)
        run_id = str(uuid.uuid4())
        temporary = self.root / ('.stage-' + run_id)
        temporary.mkdir(mode=0o700)
        with patch('feishu_staging.uuid.uuid4', return_value=uuid.UUID(run_id)):
            self.assert_category('stage_exists', lambda: self.store.save(self.payload))
        self.assertTrue(temporary.is_dir())
        self.assertEqual(list(temporary.iterdir()), [])
        temporary.rmdir()
        original_write = self.store._write_file
        def concurrent_destination(fd, name, encoded):
            result = original_write(fd, name, encoded)
            if name == 'manifest.json':
                (self.root / run_id).mkdir(mode=0o700)
            return result
        with patch('feishu_staging.uuid.uuid4', return_value=uuid.UUID(run_id)), patch.object(self.store, '_write_file', side_effect=concurrent_destination):
            self.assert_category('stage_exists', lambda: self.store.save(self.payload))
        self.assertEqual({path.name for path in self.root.iterdir()}, {run_id})
        self.assertEqual(list((self.root / run_id).iterdir()), [])

    def test_failed_rename_cleans_temp_and_suppresses_raw_error_chain(self):
        with patch('feishu_staging.os.rename', side_effect=PermissionError('SYNTHETIC-SECRET-PATH')):
            try:
                self.store.save(self.payload)
            except StagingError as error:
                self.assertEqual(error.category, 'storage_failure')
                formatted = ''.join(traceback.format_exception(error))
                self.assertNotIn('SYNTHETIC-SECRET-PATH', formatted)
                self.assertNotIn(str(self.root), str(error))
            else:
                self.fail('A failed rename must return a controlled error')
        self.assertEqual(list(self.root.iterdir()), [])

    def test_failed_directory_fsync_rolls_back_only_new_stage(self):
        first = self.store.save(self.payload)
        before = self.stage_files()
        real_fsync = os.fsync
        def fail_root(fd):
            observed = os.fstat(fd)
            if observed.st_ino == self.root.stat().st_ino:
                raise OSError('synthetic durability failure')
            return real_fsync(fd)
        with patch('feishu_staging.os.fsync', side_effect=fail_root):
            self.assert_category('storage_failure', lambda: self.store.save({'synthetic': 'second'}))
        self.assertEqual(self.stage_files(), before)
        self.assertEqual({path.name for path in self.root.iterdir()}, {first['runId']})


if __name__ == '__main__':
    unittest.main()
