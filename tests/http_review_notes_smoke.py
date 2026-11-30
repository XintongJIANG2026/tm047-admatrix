"""Persistent-note HTTP behavior on an owned synthetic service only.

Reuses the existing temporary-service harness, never port 8765, enterprise
snapshots, browser state, credentials, or external APIs.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

import http_source_audit_smoke as source_runner

ROOT = Path(__file__).resolve().parents[1]


class ReviewNotesHttpSmoke(unittest.TestCase):
    tearDownClass = classmethod(source_runner.SourceAuditHttpSmoke.tearDownClass.__func__)
    request = classmethod(source_runner.SourceAuditHttpSmoke.request.__func__)
    stop_server = classmethod(source_runner.SourceAuditHttpSmoke.stop_server.__func__)
    load_fixture = source_runner.SourceAuditHttpSmoke.load_fixture
    private_files = source_runner.SourceAuditHttpSmoke.private_files

    @classmethod
    def setUpClass(cls):
        cls.storage = tempfile.TemporaryDirectory(prefix='admatrix-review-notes-http-')
        # macOS /var is a symlink; the store correctly requires canonical paths.
        cls.private = Path(cls.storage.name).resolve() / 'private'
        cls.process = None
        try:
            cls.start_owned_server()
        except Exception:
            cls.stop_server()
            cls.storage.cleanup()
            raise

    @classmethod
    def start_owned_server(cls):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            cls.port = probe.getsockname()[1]
        assert cls.port != 8765
        cls.base = f'http://127.0.0.1:{cls.port}'
        cls.process = subprocess.Popen([sys.executable, str(ROOT / 'server/app.py')], cwd=ROOT,
            env=dict(os.environ, ADMATRIX_PORT=str(cls.port), ADMATRIX_PRIVATE_DIR=str(cls.private)),
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if cls.process.poll() is not None: raise AssertionError('Owned synthetic service exited during startup')
            try:
                if cls.request('/api/health')[0] == 200: return
            except OSError: pass
            time.sleep(.05)
        raise AssertionError('Owned synthetic service did not recover')

    def setUp(self):
        source_runner.SourceAuditHttpSmoke.setUp(self)
        self.notes_path = self.private / 'review_notes.json'
        for path in self.private.iterdir():
            if 'review_notes' in path.name:
                path.unlink()
        self.summary = self.request('/api/summary')[1]

    def create_payload(self, **changes):
        payload = dict(datasetId=self.summary['datasetId'], filters={},
                       requestId=str(uuid.uuid4()), target=dict(kind='manual', title='合成核对事项'),
                       fields=dict(status='open', explanation='保留未披露状态，等待材料。', nextStep='核对原始导出'))
        payload.update(changes)
        return payload

    def create(self, payload=None):
        status, result, _ = self.request('/api/review-notes', payload or self.create_payload())
        self.assertEqual(status, 200, result)
        return result

    def update(self, note, fields, expected=None):
        return self.request('/api/review-notes', dict(datasetId=self.summary['datasetId'], filters={},
                            id=note['id'], expectedRevision=note['revision'] if expected is None else expected,
                            fields=fields))

    def test_agent_reuses_reviewed_memory_only_with_current_evidence(self):
        question = '哪些渠道缺失成交金额？'
        payload = {'question': question}
        baseline = self.request('/api/ask', payload)[1]
        self.assertNotIn('reviewMemory', baseline)
        self.assertEqual(baseline['queryPlan']['intent'], 'missing')
        note = self.create(self.create_payload(target=dict(kind='diagnostic', findingId='revenue_disclosure')))
        self.assertNotIn('reviewMemory', self.request('/api/ask', payload)[1])

        fields = dict(status='documented', outcome='该来源仅披露投放花费，成交保持未披露。',
                      evidenceNote='核对合成导出中的空白成交字段。')
        self.assertEqual(self.update(note, fields)[0], 200)
        learned = self.request('/api/ask', payload)[1]
        remembered = learned.pop('reviewMemory')
        self.assertEqual(learned, baseline)
        self.assertEqual([(item['id'], item['revision'], item['outcome']) for item in remembered],
                         [(note['id'], 2, fields['outcome'])])
        self.assertTrue(remembered[0]['sourceRows'])
        self.assertNotIn('reviewMemory', self.request('/api/ask', {'question': '各渠道的花费是多少？'})[1])

        self.stop_server()
        self.start_owned_server()
        self.assertEqual(self.request('/api/ask', payload)[1]['reviewMemory'], remembered)
        old_id = self.summary['datasetId']
        self.load_fixture([source_runner.line('1.5-1.11', 'AD', spend='120', revenue='')])
        self.assertNotEqual(self.summary['datasetId'], old_id)
        newer = self.request('/api/ask', payload)[1]
        self.assertEqual(newer['queryPlan']['intent'], 'missing')
        self.assertNotIn('reviewMemory', newer)

    def test_empty_list_does_not_create_files(self):
        before = sorted(path.name for path in self.private.iterdir())
        code, result, _ = self.request('/api/review-notes')
        self.assertEqual(code, 200)
        self.assertEqual(result['items'], [])
        self.assertEqual(result['counts']['total'], 0)
        self.assertEqual(before, sorted(path.name for path in self.private.iterdir()))

    def test_saved_text_and_private_permissions(self):
        payload = self.create_payload(fields=dict(status='open', explanation='<script>synthetic</script>\n零与未披露分别保留。'))
        note = self.create(payload)
        self.assertEqual(note['id'], payload['requestId'])
        self.assertEqual(note['revision'], 1)
        self.assertEqual(note['fields']['explanation'], payload['fields']['explanation'])
        self.assertNotIn('createFingerprint', note)
        self.assertEqual(self.notes_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.private.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.request('/api/review-notes')[1]['items'][0]['id'], note['id'])

    def test_diagnostic_origin_is_recomputed(self):
        diagnostic = self.request('/api/diagnostics')[1]
        finding = next(item for item in diagnostic['findings'] if item.get('id'))
        note = self.create(self.create_payload(target=dict(kind='diagnostic', findingId=finding['id'])))
        self.assertEqual(note['target']['kind'], 'diagnostic')
        self.assertEqual(note['target']['description'], finding['text'])
        bad = self.create_payload(target=dict(kind='diagnostic', findingId='client-invented-finding'))
        self.assertEqual(self.request('/api/review-notes', bad)[0], 400)
        bad['target'] = dict(kind='diagnostic', findingId=finding['id'], sourceRows=[99999])
        self.assertEqual(self.request('/api/review-notes', bad)[0], 400)

    def test_historical_duplicate_source_group_keeps_all_rows(self):
        note = self.create(self.create_payload(target=dict(kind='source', periodStart='2026-01-12',
                           periodEnd='2026-01-18', tool='豆荚')))
        self.assertEqual(note['target']['sourceRows'], [5, 6])
        self.assertEqual(note['target']['periodStart'], '2026-01-12')
        self.assertEqual(self.request('/api/summary')[1]['rows'], self.summary['rows'])

    def test_invalid_source_target_does_not_create_note(self):
        bad = self.create_payload(target=dict(kind='source', periodStart='2026-01-12',
                                  periodEnd='2026-01-18', tool='CLIENT_UNKNOWN_TOOL'))
        self.assertEqual(self.request('/api/review-notes', bad)[0], 400)
        self.assertFalse(self.notes_path.exists())

    def test_scope_isolation_and_explicit_other_scope_listing(self):
        all_note = self.create()
        ad_note = self.create(self.create_payload(filters={'channel': 'AD'}))
        filtered = self.request('/api/review-notes?channel=AD')[1]
        self.assertEqual([item['id'] for item in filtered['items']], [ad_note['id']])
        others = self.request('/api/review-notes?channel=AD&includeOther=1')[1]
        indexed = {item['id']: item for item in others['items']}
        self.assertTrue(indexed[ad_note['id']]['inCurrentScope'])
        self.assertFalse(indexed[all_note['id']]['inCurrentScope'])
        self.assertTrue(indexed[all_note['id']]['currentVersion'])
        self.assertEqual(others['counts']['currentScope'], 1)
        self.assertEqual(others['counts']['currentVersion'], 2)

    def test_scoped_update_requires_original_scope_and_returns_current_flags(self):
        note = self.create(self.create_payload(filters={'channel': 'AD'}))
        payload = dict(datasetId=self.summary['datasetId'], filters={'channel': 'AD'},
                       id=note['id'], expectedRevision=1, fields={'nextStep': '合成 AD 范围补材料'})
        code, saved, _ = self.request('/api/review-notes', payload)
        self.assertEqual(code, 200, saved)
        self.assertTrue(saved['currentVersion'])
        self.assertTrue(saved['inCurrentScope'])
        before = self.notes_path.read_bytes()
        payload.update(filters={}, expectedRevision=2)
        code, error, _ = self.request('/api/review-notes', payload)
        self.assertEqual((code, error['category']), (400, 'wrong_scope'))
        self.assertEqual(self.notes_path.read_bytes(), before)

    def test_known_absence_can_leave_a_note_without_invented_source_rows(self):
        audit = self.request('/api/source-audit')[1]
        period, tool = next((period, tool) for period in audit['matrix']
                            for tool in period['tools'] if tool['status'] == 'not_present')
        note = self.create(self.create_payload(target=dict(kind='source',
            periodStart=period['period']['start'], periodEnd=period['period']['end'], tool=tool['tool'])))
        self.assertEqual(note['target']['sourceRows'], [])
        self.assertIn('不表示', note['target']['description'])
        self.assertEqual(self.request('/api/review-notes')[1]['items'][0]['target']['sourceRows'], [])
        self.assertEqual(self.request('/api/summary')[1], self.summary)

    def test_revision_conflict_preserves_first_saved_edit(self):
        note = self.create()
        code, updated, _ = self.update(note, {'explanation': '第一位合成编辑者保存'})
        self.assertEqual(code, 200)
        before = self.notes_path.read_bytes()
        code, error, _ = self.update(note, {'explanation': '第二位合成编辑者的旧版本'})
        self.assertEqual(code, 409)
        self.assertEqual(error['category'], 'revision_conflict')
        self.assertEqual(self.notes_path.read_bytes(), before)
        self.assertEqual(self.request('/api/review-notes')[1]['items'][0]['revision'], updated['revision'])

    def test_create_retry_is_idempotent_and_changed_retry_conflicts(self):
        payload = self.create_payload()
        first = self.create(payload)
        again = self.create(payload)
        self.assertEqual(first['id'], again['id'])
        self.assertEqual(self.request('/api/review-notes')[1]['counts']['total'], 1)
        changed = copy.deepcopy(payload)
        changed['fields']['explanation'] = '不同内容必须先处理已保存记录'
        code, error, _ = self.request('/api/review-notes', changed)
        self.assertEqual((code, error['category']), (409, 'idempotency_conflict'))
        self.update(first, {'nextStep': '已经更新过的下一步'})
        retried = self.create(payload)
        self.assertEqual(retried['revision'], 2)
        self.assertEqual(retried['fields']['nextStep'], '已经更新过的下一步')

    def test_documented_requires_conclusion_and_basis(self):
        note = self.create()
        before = self.notes_path.read_bytes()
        self.assertEqual(self.update(note, {'status': 'documented', 'outcome': '人工说明'})[0], 400)
        self.assertEqual(self.notes_path.read_bytes(), before)
        code, result, _ = self.update(note, {'status': 'documented', 'outcome': '人工说明', 'evidenceNote': '合成导出文件位置，由人核对'})
        self.assertEqual(code, 200)
        self.assertEqual(result['fields']['status'], 'documented')
        self.assertFalse(any(key in result for key in ('approved', 'executed', 'audited')))

    def test_stale_version_visible_but_readonly(self):
        note = self.create()
        self.assertEqual(self.request('/api/demo', {})[0], 200)
        current = self.request('/api/summary')[1]
        self.assertNotEqual(current['datasetId'], self.summary['datasetId'])
        self.assertEqual(self.request('/api/review-notes')[1]['items'], [])
        old = self.request('/api/review-notes?includeOther=1')[1]['items'][0]
        self.assertFalse(old['currentVersion'])
        before = self.notes_path.read_bytes()
        payload = dict(datasetId=current['datasetId'], filters={}, id=note['id'], expectedRevision=1,
                       fields=dict(explanation='不能把旧来源当当前结论'))
        code, error, _ = self.request('/api/review-notes', payload)
        self.assertEqual((code, error['category']), (400, 'stale_note'))
        self.assertEqual(self.notes_path.read_bytes(), before)

    def test_stale_create_and_unknown_fields_rejected(self):
        bad = self.create_payload(datasetId='stale-synthetic-version')
        self.assertEqual(self.request('/api/review-notes', bad)[0], 400)
        bad = self.create_payload(untrustedApproval=True)
        self.assertEqual(self.request('/api/review-notes', bad)[0], 400)
        self.assertFalse(self.notes_path.exists())

    def test_strict_json_and_request_size(self):
        for raw in (b'{"datasetId":"a","datasetId":"b"}', b'{"expectedRevision":NaN}',
                    b'{"expectedRevision":1e309}', b'[]', b'{'):
            self.assertEqual(self.request('/api/review-notes', raw=raw)[0], 400)
        self.assertEqual(self.request('/api/review-notes', raw=b' ' * (64 * 1024 + 1))[0], 400)
        self.assertFalse(self.notes_path.exists())

    def test_query_and_origin_guards(self):
        for query in ('includeOther=2', 'channel=AD&channel=AD', 'budget=10', 'unexpected=1'):
            self.assertEqual(self.request('/api/review-notes?' + query)[0], 400)
        self.assertEqual(self.request('/api/review-notes?channel=AD', self.create_payload())[0], 400)
        self.assertEqual(self.request('/api/review-notes', self.create_payload(), headers={'Origin': 'https://outside.invalid'})[0], 403)
        self.assertFalse(self.notes_path.exists())

    def test_note_changes_leave_business_and_snapshot_bytes_unchanged(self):
        digest = hashlib.sha256(self.active.read_bytes()).digest()
        before = self.request('/api/summary')[1]
        note = self.create()
        self.assertEqual(self.update(note, {'explanation': '仅修改人工记录'})[0], 200)
        self.assertEqual(self.request('/api/summary')[1], before)
        self.assertEqual(hashlib.sha256(self.active.read_bytes()).digest(), digest)

    def test_corrupt_store_fails_without_exposing_path_or_data(self):
        self.create()
        corrupt = b'{"privateMarker":"SYNTHETIC_DO_NOT_ECHO"'
        self.notes_path.write_bytes(corrupt)
        code, result, _ = self.request('/api/review-notes')
        self.assertEqual(code, 500)
        serialized = json.dumps(result)
        self.assertNotIn(str(self.private), serialized)
        self.assertNotIn('SYNTHETIC_DO_NOT_ECHO', serialized)
        self.assertEqual(self.notes_path.read_bytes(), corrupt)
        self.assertEqual(self.request('/api/health')[0], 200)

    def test_restart_restores_saved_note_without_changing_source(self):
        note = self.create()
        stored = self.notes_path.read_bytes()
        digest = hashlib.sha256(self.active.read_bytes()).digest()
        cls = type(self)
        cls.stop_server()
        cls.start_owned_server()
        recovered = self.request('/api/review-notes')[1]['items'][0]
        self.assertEqual(recovered['id'], note['id'])
        self.assertEqual(self.notes_path.read_bytes(), stored)
        self.assertEqual(hashlib.sha256(self.active.read_bytes()).digest(), digest)


if __name__ == '__main__':
    unittest.main(verbosity=2)
