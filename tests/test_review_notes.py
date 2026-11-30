"""Synthetic local notes checks; no enterprise/private source or network access.

Run: python3 -B -m unittest discover -s tests -p test_review_notes.py -v
Every storage directory belongs to this test and is deleted afterwards.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import review_notes
from review_notes import ReviewNotesError, ReviewNotesStore
from diagnostics import diagnostics
from period_data import PeriodDataset
from snapshot_review import review_snapshot
from test_period_data import METADATA, dataset, line, payload
from test_snapshot_review import capture


class ReviewNotesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='admatrix-review-notes-test-')
        self.addCleanup(self.temporary.cleanup)
        self.parent = Path(self.temporary.name).resolve()
        self.directory = self.parent / 'private'
        self.store = ReviewNotesStore(self.directory)
        self.data = dataset([line(channel='豆荚'), line(channel='AD', revenue='')])

    def request(self, **changes):
        request = dict(requestId=str(uuid.uuid4()), datasetId=self.data.dataset_id, filters={},
                       target=dict(kind='manual', title='合成核对事项'), fields={})
        request.update(changes)
        return request

    def edit(self, note, **changes):
        result = dict(datasetId=self.data.dataset_id, id=note['id'], expectedRevision=note['revision'],
                      filters=copy.deepcopy(note.get('context', {}).get('scope', {})),
                      fields=dict(explanation='已核对合成记录'))
        result.update(changes)
        return result

    def assert_error(self, category, call, *args, **kwargs):
        with self.assertRaises(ReviewNotesError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.category, category)
        self.assertNotIn(str(self.parent), str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def saved(self):
        return (self.directory / review_notes.FILENAME).read_bytes()

    def write_raw(self, encoded):
        self.directory.mkdir(mode=0o700, exist_ok=True)
        file = self.directory / review_notes.FILENAME
        file.write_bytes(encoded)
        file.chmod(0o600)

    def test_read_empty_does_not_create_directory_or_files(self):
        result = self.store.list(self.data)
        self.assertFalse(self.directory.exists())
        self.assertEqual(result['items'], [])
        self.assertEqual(result['counts'], dict(currentScope=0, currentVersion=0, otherVersions=0, total=0))
        self.assertEqual(result['storage'], 'local_private')
        self.assertEqual(result['maxItems'], 500)

    def test_read_existing_empty_directory_does_not_create_lock_or_file(self):
        self.directory.mkdir(mode=0o700)
        self.assertEqual(self.store.list(self.data)['items'], [])
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_create_persists_restart_and_private_permissions_without_mutating_data(self):
        before = copy.deepcopy(self.data.summary())
        note = self.store.create(self.data, self.request())
        self.assertEqual(note['revision'], 1)
        self.assertEqual(note['createdAt'], note['updatedAt'])
        self.assertTrue(note['currentVersion'])
        self.assertTrue(note['inCurrentScope'])
        self.assertEqual(note['target']['sourceRows'], [])
        self.assertEqual(note['fields']['status'], 'open')
        self.assertNotIn('createFingerprint', note)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        for file in self.directory.iterdir():
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        restored = ReviewNotesStore(self.directory).list(self.data)
        self.assertEqual(restored['items'], [note])
        self.assertEqual(self.data.summary(), before)
        self.assertEqual({file.name for file in self.directory.iterdir()}, {'review_notes.json', 'review_notes.lock'})

    def test_scope_and_dataset_version_isolation(self):
        root = self.store.create(self.data, self.request())
        scoped = self.store.create(self.data, self.request(filters={'channel': 'AD'}))
        old = self.store.create(self.data, self.request())
        other = PeriodDataset.from_tsv(payload([line(channel='豆荚'), line(channel='AD', revenue='')]),
                                      'different-year.tsv', **dict(METADATA, year=2025))
        self.assertEqual([note['id'] for note in self.store.list(self.data, {'channel': 'AD'})['items']], [scoped['id']])
        self.assertEqual(len(self.store.list(self.data)['items']), 2)
        result = self.store.list(other, include_other=True)
        self.assertEqual(result['counts'], dict(currentScope=0, currentVersion=0, otherVersions=3, total=3))
        self.assertTrue(all(not note['currentVersion'] and not note['inCurrentScope'] for note in result['items']))
        result = self.store.list(self.data, include_other=True)
        self.assertEqual(result['counts'], dict(currentScope=2, currentVersion=3, otherVersions=0, total=3))
        flags = {note['id']: note['inCurrentScope'] for note in result['items']}
        self.assertEqual(flags, {root['id']: True, scoped['id']: False, old['id']: True})

    def test_equivalent_normalized_scope_is_the_same_scope(self):
        note = self.store.create(self.data, self.request(filters={'channel': ' AD ', 'start': ''}))
        self.assertEqual(note['context']['scope'], {'channel': 'AD'})
        self.assertEqual(self.store.list(self.data, {'channel': 'AD'})['items'], [note])

    def test_diagnostic_target_is_derived_from_filtered_server_evidence(self):
        view = self.data.filtered({'channel': 'AD'})
        finding = next(item for item in diagnostics(view)['findings'] if item['id'] == 'revenue_disclosure')
        note = self.store.create(self.data, self.request(filters={'channel': 'AD'},
                                 target=dict(kind='diagnostic', findingId='revenue_disclosure')))
        self.assertEqual(note['target']['sourceRows'], [3])
        self.assertEqual(note['target']['title'], finding['title'])
        self.assertEqual(note['target']['description'], finding['text'])
        self.assertEqual(note['target']['key'], 'diagnostic:revenue_disclosure')

    def test_client_evidence_and_unknown_diagnostics_are_rejected(self):
        for target in [dict(kind='diagnostic', findingId='unknown'),
                       dict(kind='diagnostic', findingId='scope', sourceRows=[999]),
                       dict(kind='manual', title='事项', sourceRows=[2]),
                       dict(kind='manual', title=''), dict(kind='manual', title='x' * 181)]:
            with self.subTest(target=target):
                self.assert_error('invalid_target', self.store.create, self.data, self.request(target=target))
        self.assertFalse(self.directory.exists())

    def test_source_target_can_reference_captured_history_without_activation(self):
        raw, data = capture()
        audit = review_snapshot(raw, data)
        before = copy.deepcopy(data.summary())
        note = self.store.create(data, self.request(datasetId=data.dataset_id,
                                 target=dict(kind='source', periodStart='2026-01-12', periodEnd='2026-01-18', tool='豆荚')),
                                 audit=audit)
        self.assertEqual(note['target']['sourceRows'], [5, 6])
        self.assertIn('重复候选', note['target']['description'])
        self.assertIn('历史保持未核验', note['target']['description'])
        self.assertEqual(note['context']['dateRange'], ['2026-01-05', '2026-01-11'])
        self.assertEqual(data.summary(), before)
        self.assertFalse(data.summary()['capabilities']['optimize'])

    def test_source_target_missing_unknown_wrong_version_or_incomplete_audit_is_rejected(self):
        raw, data = capture()
        audit = review_snapshot(raw, data)
        request = self.request(datasetId=data.dataset_id,
                               target=dict(kind='source', periodStart='2026-01-12', periodEnd='2026-01-18', tool='AD'))
        for invalid in [None, dict(audit, datasetId='stale'), dict(audit, rawSha256='stale'),
                        dict(audit, activeSourceRows=[]), dict(audit, rows=audit['rows'][:2])]:
            with self.subTest(audit=type(invalid).__name__):
                self.assert_error('audit_unavailable', self.store.create, data, request, invalid)
        request['target']['tool'] = '未知工具'
        self.assert_error('invalid_target', self.store.create, data, request, audit)
        self.assertFalse(self.directory.exists())

    def test_source_absence_can_be_documented_without_claiming_zero_or_mutating_data(self):
        raw, data = capture()
        audit = review_snapshot(raw, data)
        before = copy.deepcopy(data.summary())
        note = self.store.create(data, self.request(datasetId=data.dataset_id,
                                 target=dict(kind='source', periodStart='2026-01-12', periodEnd='2026-01-18', tool='粉条')),
                                 audit=audit)
        self.assertEqual(note['target']['sourceRows'], [])
        self.assertIn('采集选区未出现对应行', note['target']['description'])
        self.assertIn('不表示未投放或零值', note['target']['description'])
        self.assertEqual(note['fields']['status'], 'open')
        self.assertEqual(data.summary(), before)
        self.assertEqual(ReviewNotesStore(self.directory).list(data)['items'], [note])

    def test_documented_is_human_record_and_requires_outcome_and_evidence(self):
        for fields in [dict(status='documented'), dict(status='documented', outcome='记录结果'),
                       dict(status='documented', evidenceNote='依据')]:
            self.assert_error('invalid_fields', self.store.create, self.data, self.request(fields=fields))
        note = self.store.create(self.data, self.request(fields=dict(status='documented', outcome='合成结果', evidenceNote='合成依据')))
        self.assertEqual(note['fields']['status'], 'documented')
        self.assertNotIn('approved', note)
        self.assertIn('不代表源表已审计', note['target']['description'])

    def test_fields_types_lengths_status_dates_and_unknown_keys_are_strict(self):
        invalid = [dict(status='approved'), dict(status=True), dict(explanation=None), dict(owner=3),
                   dict(explanation='x' * 2001), dict(nextStep='x' * 1001), dict(outcome='x' * 2001),
                   dict(evidenceNote='x' * 2001), dict(owner='x' * 121), dict(dueDate='2026-02-30'),
                   dict(dueDate='2026-2-01'), dict(dueDate='2026-01-01Z'), dict(secret='x'),
                   dict(explanation='\x00'), dict(explanation='\ud800')]
        for fields in invalid:
            with self.subTest(fields=list(fields)):
                self.assert_error('invalid_fields', self.store.create, self.data, self.request(fields=fields))
        note = self.store.create(self.data, self.request(fields=dict(dueDate='2028-02-29', explanation=' 第一行\n第二行 ')))
        self.assertEqual(note['fields']['dueDate'], '2028-02-29')
        self.assertEqual(note['fields']['explanation'], '第一行\n第二行')

    def test_request_schema_and_current_dataset_id_are_required(self):
        for changes in [dict(extra=True), dict(filters=[]), dict(requestId='not-uuid'), dict(requestId=str(uuid.uuid1())),
                        dict(target=None), dict(fields=None)]:
            request = self.request(**changes)
            self.assert_error('invalid_payload' if 'extra' in changes or 'requestId' in changes else
                              'invalid_context' if 'filters' in changes else
                              'invalid_fields' if 'fields' in changes else 'invalid_target',
                              self.store.create, self.data, request)
        missing = self.request()
        del missing['requestId']
        self.assert_error('invalid_payload', self.store.create, self.data, missing)
        self.assert_error('stale_dataset', self.store.create, self.data, self.request(datasetId='stale'))
        self.assertFalse(self.directory.exists())

    def test_create_retry_returns_same_note_after_uncertain_network_result(self):
        request = self.request()
        note = self.store.create(self.data, request)
        saved = self.saved()
        retry = ReviewNotesStore(self.directory).create(self.data, copy.deepcopy(request))
        self.assertEqual(retry, note)
        self.assertEqual(self.saved(), saved)
        self.assertEqual(self.store.list(self.data)['counts']['total'], 1)

    def test_create_retry_after_later_update_returns_updated_record_without_recreating(self):
        request = self.request()
        first = self.store.create(self.data, request)
        updated = self.store.update(self.data, self.edit(first, fields=dict(status='waiting', nextStep='等待核对')))
        saved = self.saved()
        self.assertEqual(self.store.create(self.data, request), updated)
        self.assertEqual(self.saved(), saved)
        self.assertEqual(updated['revision'], 2)

    def test_same_create_key_different_content_is_conflict_without_writing(self):
        request = self.request()
        self.store.create(self.data, request)
        saved = self.saved()
        for changed in [dict(request, fields=dict(explanation='另一份草案')),
                        dict(request, filters={'channel': 'AD'}),
                        dict(request, target=dict(kind='manual', title='另一个事项'))]:
            self.assert_error('idempotency_conflict', self.store.create, self.data, changed)
            self.assertEqual(self.saved(), saved)

    def test_update_partial_fields_retains_context_target_creation_and_initial_fingerprint(self):
        first = self.store.create(self.data, self.request(filters={'channel': 'AD'}, fields=dict(owner='合成复核人')))
        internal = json.loads(self.saved())['items'][0]['createFingerprint']
        updated = self.store.update(self.data, self.edit(first, fields=dict(status='waiting', nextStep='等待合成来源')))
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['context'], first['context'])
        self.assertEqual(updated['target'], first['target'])
        self.assertEqual(updated['createdAt'], first['createdAt'])
        self.assertGreaterEqual(updated['updatedAt'], first['updatedAt'])
        self.assertEqual(updated['fields']['owner'], '合成复核人')
        self.assertTrue(updated['inCurrentScope'])
        self.assertEqual(json.loads(self.saved())['items'][0]['createFingerprint'], internal)

    def test_filtered_update_returns_current_scope_flags_and_wrong_scope_is_read_only(self):
        note = self.store.create(self.data, self.request(filters={'channel': 'AD'}))
        saved = self.saved()
        self.assert_error('wrong_scope', self.store.update, self.data, self.edit(note, filters={}))
        self.assertEqual(self.saved(), saved)
        self.assert_error('wrong_scope', self.store.update, self.data, self.edit(note, filters={'channel': '豆荚'}))
        self.assertEqual(self.saved(), saved)
        updated = self.store.update(self.data, self.edit(note, filters={'channel': ' AD '}))
        self.assertTrue(updated['currentVersion'])
        self.assertTrue(updated['inCurrentScope'])
        self.assertEqual(updated['context']['scope'], {'channel': 'AD'})

    def test_unsupported_platform_import_and_construction_are_safe_operations_are_controlled(self):
        with patch('review_notes._supports_private_io', return_value=False):
            store = ReviewNotesStore(self.directory)
            self.assert_error('platform_unavailable', store.list, self.data)
            self.assert_error('platform_unavailable', store.create, self.data, self.request())
            self.assert_error('platform_unavailable', store.update, self.data,
                              self.edit(dict(id=str(uuid.uuid4()), revision=1)))
        self.assertFalse(self.directory.exists())

    def test_revision_conflict_reloads_across_store_instances_and_does_not_write(self):
        first = self.store.create(self.data, self.request())
        other = ReviewNotesStore(self.directory)
        other.update(self.data, self.edit(first))
        saved = self.saved()
        self.assert_error('revision_conflict', self.store.update, self.data, self.edit(first))
        self.assertEqual(self.saved(), saved)

    def test_old_version_note_is_read_only_even_with_current_request_dataset_id(self):
        first = self.store.create(self.data, self.request())
        different = dataset([line(spend='99')])
        saved = self.saved()
        self.assert_error('stale_note', self.store.update, different, dict(self.edit(first), datasetId=different.dataset_id))
        self.assertEqual(self.saved(), saved)

    def test_update_cannot_mutate_target_context_or_accept_invalid_revision(self):
        note = self.store.create(self.data, self.request())
        saved = self.saved()
        for changes in [dict(target=dict(kind='manual', title='改目标')), dict(context={}),
                        dict(expectedRevision=True), dict(expectedRevision=0), dict(expectedRevision='1')]:
            self.assert_error('invalid_payload', self.store.update, self.data, self.edit(note, **changes))
            self.assertEqual(self.saved(), saved)
        self.assert_error('stale_dataset', self.store.update, self.data, self.edit(note, datasetId='stale'))

    def test_missing_update_does_not_create_storage(self):
        note = dict(id=str(uuid.uuid4()), revision=1)
        self.assert_error('not_found', self.store.update, self.data, self.edit(note))
        self.assertFalse(self.directory.exists())

    def test_failed_atomic_replace_preserves_previous_file_and_removes_temporary(self):
        note = self.store.create(self.data, self.request())
        saved = self.saved()
        with patch('review_notes.os.replace', side_effect=OSError('sensitive/private/path')):
            self.assert_error('storage_failure', self.store.update, self.data, self.edit(note))
        self.assertEqual(self.saved(), saved)
        self.assertFalse(any(path.name.endswith('.tmp') for path in self.directory.iterdir()))

    def test_missing_file_atomic_failure_leaves_no_partial_record(self):
        with patch('review_notes.os.replace', side_effect=OSError('sensitive/private/path')):
            self.assert_error('storage_failure', self.store.create, self.data, self.request())
        self.assertFalse((self.directory / review_notes.FILENAME).exists())
        self.assertEqual(self.store.list(self.data)['items'], [])
        self.assertFalse(any(path.name.endswith('.tmp') for path in self.directory.iterdir()))

    def test_item_limit_allows_idempotent_retry_but_rejects_new_note(self):
        request = self.request()
        first = self.store.create(self.data, request)
        with patch('review_notes.MAX_ITEMS', 1):
            self.assertEqual(self.store.create(self.data, request), first)
            self.assert_error('item_limit', self.store.create, self.data, self.request())

    def test_oversized_write_does_not_replace_previous_store(self):
        note = self.store.create(self.data, self.request())
        saved = self.saved()
        with patch('review_notes.MAX_BYTES', len(saved) + 2):
            self.assert_error('size_limit', self.store.update, self.data, self.edit(note, fields=dict(explanation='x' * 1000)))
        self.assertEqual(self.saved(), saved)

    def test_malformed_duplicate_nonfinite_and_oversized_json_are_rejected_without_rewrite(self):
        for raw in [b'{bad', b'{"schemaVersion":"1.0","items":[],"items":[]}',
                    b'{"schemaVersion":"1.0","items":[],"other":NaN}',
                    b'{"schemaVersion":"1.0","items":[],"other":1e309}',
                    b'{"schemaVersion":"1.0","items":[{}]}', b'[]']:
            with self.subTest(raw=raw[:20]):
                self.write_raw(raw)
                self.assert_error('corrupt_store', self.store.list, self.data)
                self.assert_error('corrupt_store', self.store.create, self.data, self.request())
                self.assertEqual(self.saved(), raw)
        self.write_raw(b'x' * 101)
        with patch('review_notes.MAX_BYTES', 100):
            self.assert_error('size_limit', self.store.list, self.data)

    def test_strict_stored_structure_rejects_unknown_fields_revision_and_status(self):
        self.store.create(self.data, self.request())
        original = json.loads(self.saved())
        for change in ['extra', 'revision', 'status', 'target', 'dateRange', 'duplicate']:
            document = copy.deepcopy(original)
            note = document['items'][0]
            if change == 'extra':
                note['approved'] = True
            elif change == 'revision':
                note['revision'] = True
            elif change == 'status':
                note['fields']['status'] = 'approved'
            elif change == 'target':
                note['target']['sourceRows'] = [True]
            elif change == 'dateRange':
                note['context']['dateRange'] = ['not-a-date']
            else:
                document['items'].append(copy.deepcopy(note))
            raw = json.dumps(document).encode()
            self.write_raw(raw)
            self.assert_error('corrupt_store', self.store.list, self.data)
            self.assertEqual(self.saved(), raw)

    def test_project_cloud_relative_and_traversal_paths_are_rejected(self):
        project = Path(__file__).resolve().parents[1]
        for directory, category in [(project / 'notes-private', 'forbidden_directory'),
                                    (Path.home() / 'Library' / 'Mobile Documents' / 'com~apple~CloudDocs' / 'notes', 'forbidden_directory'),
                                    (Path.home() / 'Library' / 'CloudStorage' / 'notes', 'forbidden_directory'),
                                    (self.parent / 'Dropbox' / 'notes', 'forbidden_directory'),
                                    (self.parent / 'OneDrive - Company' / 'notes', 'forbidden_directory'),
                                    (self.parent / 'Google Drive' / 'notes', 'forbidden_directory'),
                                    (Path('relative-notes'), 'invalid_directory'),
                                    (self.parent / '..' / 'notes', 'invalid_directory')]:
            self.assert_error(category, ReviewNotesStore, directory)
        self.assert_error('forbidden_directory', ReviewNotesStore, self.parent / 'blocked' / 'notes', forbidden_roots=[self.parent / 'blocked'])

    def test_symlink_directory_and_ancestor_are_rejected(self):
        destination = self.parent / 'safe'
        destination.mkdir(mode=0o700)
        self.directory.symlink_to(destination, target_is_directory=True)
        self.assert_error('unsafe_path', self.store.list, self.data)
        self.assert_error('unsafe_path', self.store.create, self.data, self.request())
        self.assert_error('unsafe_path', ReviewNotesStore(self.directory / 'nested').list, self.data)

    def test_unsafe_directory_permissions_and_ownership_are_rejected(self):
        self.directory.mkdir(mode=0o755)
        self.directory.chmod(0o755)
        self.assert_error('insecure_permissions', self.store.list, self.data)
        self.directory.chmod(0o700)
        with patch('review_notes.os.getuid', return_value=os.getuid() + 1):
            self.assert_error('ownership_mismatch', self.store.list, self.data)

    def test_symlink_hardlink_fifo_and_file_permissions_are_rejected(self):
        self.directory.mkdir(mode=0o700)
        file = self.directory / review_notes.FILENAME
        outside = self.parent / 'outside.json'
        outside.write_bytes(b'{}')
        outside.chmod(0o600)
        file.symlink_to(outside)
        self.assert_error('unsafe_path', self.store.list, self.data)
        file.unlink()
        os.link(outside, file)
        self.assert_error('unsafe_path', self.store.list, self.data)
        file.unlink()
        os.mkfifo(file, mode=0o600)
        self.assert_error('unsafe_path', self.store.list, self.data)
        file.unlink()
        self.write_raw(b'{"schemaVersion":"1.0","items":[]}')
        file.chmod(0o644)
        self.assert_error('insecure_permissions', self.store.list, self.data)
        file.chmod(0o600)
        with patch('review_notes.os.getuid', return_value=os.getuid() + 1):
            self.assert_error('ownership_mismatch', self.store.list, self.data)

    def test_unsafe_lock_file_and_unavailable_lock_prevent_writes(self):
        self.directory.mkdir(mode=0o700)
        lock = self.directory / review_notes.LOCK_FILENAME
        outside = self.parent / 'outside-lock'
        outside.write_bytes(b'')
        outside.chmod(0o600)
        lock.symlink_to(outside)
        self.assert_error('unsafe_path', self.store.list, self.data)
        self.assert_error('unsafe_path', self.store.create, self.data, self.request())
        lock.unlink()
        with patch('review_notes.fcntl', None):
            self.assert_error('locking_unavailable', self.store.create, self.data, self.request())
        self.assertFalse((self.directory / review_notes.FILENAME).exists())

    def test_read_and_write_reject_hardlinked_fifo_or_insecure_lock_files(self):
        self.directory.mkdir(mode=0o700)
        lock = self.directory / review_notes.LOCK_FILENAME
        outside = self.parent / 'external-lock'
        outside.write_bytes(b'')
        outside.chmod(0o600)
        os.link(outside, lock)
        self.assert_error('unsafe_path', self.store.list, self.data)
        self.assert_error('unsafe_path', self.store.create, self.data, self.request())
        lock.unlink()
        os.mkfifo(lock, mode=0o600)
        self.assert_error('unsafe_path', self.store.list, self.data)
        self.assert_error('unsafe_path', self.store.create, self.data, self.request())
        lock.unlink()
        lock.write_bytes(b'')
        lock.chmod(0o644)
        self.assert_error('insecure_permissions', self.store.list, self.data)
        self.assert_error('insecure_permissions', self.store.create, self.data, self.request())
        self.assertFalse((self.directory / review_notes.FILENAME).exists())

    def test_include_other_must_be_boolean_and_bad_scope_does_not_write(self):
        self.assert_error('invalid_payload', self.store.list, self.data, include_other='true')
        self.assert_error('invalid_context', self.store.list, self.data, {'unknown': 'x'})
        self.assert_error('invalid_context', self.store.create, self.data, self.request(filters={'start': '2026-01-06'}))
        self.assertFalse(self.directory.exists())

    def test_two_processes_preserve_every_distinct_create(self):
        script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from review_notes import ReviewNotesStore
from test_period_data import dataset, line
data = dataset([line(channel='豆荚'), line(channel='AD', revenue='')])
store = ReviewNotesStore(Path(sys.argv[3]))
for identifier in sys.argv[4:]:
    store.create(data, dict(requestId=identifier, datasetId=data.dataset_id, filters={}, target=dict(kind='manual',title='并发合成核对'),fields={}))
"""
        root = Path(__file__).resolve().parents[1]
        identifiers = [str(uuid.uuid4()) for _ in range(8)]
        processes = [subprocess.Popen([sys.executable, '-B', '-c', script, str(root / 'server'), str(root / 'tests'),
                                       str(self.directory), *part], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for part in [identifiers[:4], identifiers[4:]]]
        try:
            for process in processes:
                output, error = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, 'Synthetic concurrent writer failed.')
                self.assertEqual(output, b'')
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
        result = self.store.list(self.data)
        self.assertEqual({note['id'] for note in result['items']}, set(identifiers))
        self.assertEqual(result['counts']['total'], 8)


if __name__ == '__main__':
    unittest.main(verbosity=2)
