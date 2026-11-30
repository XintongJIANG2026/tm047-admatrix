"""Synthetic source-audit HTTP checks on an owned ephemeral local service.

Uses only a fresh temporary ADMATRIX_PRIVATE_DIR. Never contacts port 8765,
opens the normal private directory, or imports enterprise records.
"""
from __future__ import annotations

import base64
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
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from test_period_data import METADATA, line
from test_snapshot_review import capture

ROOT = Path(__file__).resolve().parents[1]


class SourceAuditHttpSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.storage = tempfile.TemporaryDirectory(prefix='admatrix-source-audit-http-')
        cls.private = Path(cls.storage.name) / 'private'
        cls.process = None
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            cls.port = probe.getsockname()[1]
        assert cls.port != 8765
        cls.base = f'http://127.0.0.1:{cls.port}'
        env = dict(os.environ, ADMATRIX_PORT=str(cls.port), ADMATRIX_PRIVATE_DIR=str(cls.private))
        cls.process = subprocess.Popen([sys.executable, str(ROOT / 'server' / 'app.py')],
                                       cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if cls.process.poll() is not None:
                    raise AssertionError('Owned synthetic service failed: ' + cls.process.stderr.read().decode())
                try:
                    if cls.request('/api/health')[0] == 200:
                        # Confirm our child still owns the port before any POST.
                        time.sleep(.05)
                        if cls.process.poll() is not None:
                            raise AssertionError('Synthetic service lost ephemeral-port ownership.')
                        return
                except (URLError, ConnectionError, TimeoutError):
                    pass
                time.sleep(.05)
            raise AssertionError('Owned synthetic service did not start within 10 seconds.')
        except Exception:
            cls.stop_server()
            cls.storage.cleanup()
            raise

    @classmethod
    def request(cls, path, body=None, *, raw=None, headers=None):
        if body is not None:
            if raw is not None:
                raise ValueError('Choose JSON or raw bytes, not both.')
            raw = json.dumps(body, ensure_ascii=True).encode()
        req = Request(cls.base + path, data=raw,
                      headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.loads(response.read()), dict(response.headers)
        except HTTPError as exc:
            return exc.code, json.loads(exc.read()), dict(exc.headers)

    @classmethod
    def stop_server(cls):
        if cls.process is not None:
            cls.process.terminate()
            try:
                cls.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.process.kill()
                cls.process.wait(timeout=5)
            cls.process.stderr.close()
            cls.process = None

    @classmethod
    def tearDownClass(cls):
        cls.stop_server()
        cls.storage.cleanup()

    def setUp(self):
        self.active = self.private / 'active_snapshot.json'
        self.previous = self.private / 'previous_snapshot.json'
        self.load_fixture()

    def load_fixture(self, lines=None):
        raw, _ = capture(lines)
        fixture = dict(tsv=raw.decode('utf-8-sig'), filename='synthetic-source-audit.tsv',
                       **METADATA, only_period='1.5-1.11')
        status, self.summary, _ = self.request('/api/feishu-snapshot', fixture)
        self.assertEqual(status, 200, self.summary)
        self.saved = self.active.read_bytes()
        self.files = self.private_files()

    def private_files(self):
        return {path.relative_to(self.private).as_posix(): path.read_bytes()
                for path in self.private.rglob('*') if path.is_file()}

    def assert_unchanged(self, *, files=None, summary=None):
        status, current, _ = self.request('/api/summary')
        self.assertEqual(status, 200, current)
        self.assertEqual(current, self.summary if summary is None else summary)
        self.assertEqual(self.private_files(), self.files if files is None else files)

    @staticmethod
    def cell(review, start, tool):
        period = next(item for item in review['matrix'] if item['period']['start'] == start)
        return next(item for item in period['tools'] if item['tool'] == tool)

    def test_root_reviews_complete_capture_without_activating_history(self):
        status, review, _ = self.request('/api/source-audit')
        self.assertEqual(status, 200, review)
        self.assertTrue(review['available'])
        self.assertEqual(review['kind'], 'snapshot_structure_review')
        self.assertEqual(review['datasetId'], self.summary['datasetId'])
        stored = json.loads(self.saved)
        self.assertEqual(review['rawSha256'], stored['sha256'])
        self.assertEqual(review['activeSourceRows'], [2, 3])
        self.assertEqual(review['scopeSourceRows'], [2, 3])
        self.assertEqual(review['counts']['capturedRows'], 9)
        self.assertEqual(review['counts']['summaryRows'], 2)
        self.assertEqual(review['counts']['includedRows'], 2)
        self.assertEqual(review['counts']['notVerifiedDetailRows'], 3)
        self.assertEqual(review['counts']['validPeriods'], 3)
        self.assertEqual(review['duplicateCandidates'][0]['sourceRows'], [5, 6])
        self.assertEqual(review['duplicateCandidates'][0]['includedRows'], [])
        self.assertFalse(any(review['capabilities'].values()))
        self.assertTrue(review['currentCalculationUnchanged'])
        self.assertEqual(len(self.summary['periodSeries']), 1)
        self.assert_unchanged()

    def test_filter_changes_scope_only_and_keeps_root_classification(self):
        query = '?channel=AD&start=2026-01-05&end=2026-01-11'
        status, review, _ = self.request('/api/source-audit' + query)
        self.assertEqual(status, 200, review)
        status, filtered, _ = self.request('/api/summary' + query)
        self.assertEqual(status, 200, filtered)
        self.assertEqual(review['scope'], filtered['filters'])
        self.assertEqual(review['scopeSourceRows'], filtered['sourceRows'])
        self.assertEqual(review['scopeSourceRows'], [3])
        self.assertEqual(review['activeSourceRows'], [2, 3])
        self.assertEqual(review['counts']['scopeRows'], filtered['rows'])
        excluded = self.cell(review, '2026-01-05', '豆荚')
        self.assertEqual(excluded['includedRows'], [2])
        self.assertEqual(excluded['scopeRows'], [])
        self.assertEqual(next(row for row in review['rows'] if row['sourceRow'] == 2)['verificationStatus'], 'included')
        self.assertEqual(self.cell(review, '2026-01-12', 'AD')['scopeRows'], [])
        self.assert_unchanged()

    def test_empty_filter_result_does_not_fall_back_to_root_rows(self):
        status, review, _ = self.request('/api/source-audit?start=2030-01-01')
        self.assertEqual(status, 200, review)
        self.assertTrue(review['available'])
        self.assertEqual(review['scopeSourceRows'], [])
        self.assertEqual(review['counts']['scopeRows'], 0)
        self.assertEqual(review['activeSourceRows'], [2, 3])
        self.assertEqual(review['counts']['includedRows'], 2)
        self.assertTrue(all(not row['inCurrentScope'] for row in review['rows']))
        self.assert_unchanged()

    def test_captured_history_filter_cannot_promote_unverified_rows(self):
        status, review, _ = self.request('/api/source-audit?start=2026-01-12&end=2026-01-18')
        self.assertEqual(status, 200, review)
        self.assertEqual(review['scopeSourceRows'], [])
        historical = self.cell(review, '2026-01-12', '豆荚')
        self.assertEqual(historical['sourceRows'], [5, 6])
        self.assertEqual(historical['includedRows'], [])
        self.assertEqual(historical['scopeRows'], [])
        self.assertFalse(review['capabilities']['activateHistory'])
        self.assert_unchanged()

    def test_unknown_repeated_and_invalid_queries_are_rejected(self):
        for query in ['?budget=3', '?activateHistory=true', '?unknown=1',
                      '?channel=AD&channel=AD', '?start=2026-01-05&start=',
                      '?start=2026-01-06&end=2026-01-11', '?start=2026-02-30',
                      '?start=2026-01-11&end=2026-01-05', '?channel=unknown', '?product=unknown']:
            with self.subTest(query=query):
                status, result, _ = self.request('/api/source-audit' + query)
                self.assertEqual(status, 400, result)
                self.assertEqual(set(result), {'error'})
                self.assert_unchanged()

    def test_financial_values_and_invalid_raw_secrets_are_not_echoed(self):
        sensitive = 'DO_NOT_ECHO_SECRET_777.77'
        invalid_metric = line('1.12-1.18', 'AD', spend=sensitive)
        self.load_fixture([line(spend='128.37', impressions='654321', revenue='256.74',
                                cpm='1.234', search_roi='2.123'),
                           invalid_metric,
                           line('BAD_PERIOD_' + sensitive, '豆荚'),
                           line('1.19-1.25', 'UNKNOWN_' + sensitive)])
        status, review, _ = self.request('/api/source-audit')
        self.assertEqual(status, 200, review)
        encoded = json.dumps(review, ensure_ascii=False, allow_nan=False)
        for secret in [sensitive, 'BAD_PERIOD_', 'UNKNOWN_', '128.37', '654321', '256.74', '1.234', '2.123']:
            self.assertNotIn(secret, encoded)
        self.assertNotIn('totals', review)
        self.assertNotIn('raw', review)
        self.assertTrue({'invalid_metric_format', 'invalid_period', 'unrecognized_tool'} <=
                        {issue['type'] for issue in review['issues']})
        self.assertEqual(self.cell(review, '2026-01-12', 'AD')['metricCoverage']['spend']['invalidFormat'], 1)
        self.assert_unchanged()

    def test_missing_raw_fails_without_fallback_to_private_backup(self):
        self.previous.write_bytes(self.saved)
        self.active.unlink()
        before = self.private_files()
        status, result, _ = self.request('/api/source-audit')
        self.assertEqual(status, 400, result)
        self.assertIn('原始采集选区不可用', result['error'])
        self.assertIn('不会使用其他版本或私有备份', result['error'])
        self.assert_unchanged(files=before)
        self.assertFalse(self.active.exists())

    def test_valid_but_stale_raw_hash_fails_without_reloading_business_data(self):
        self.previous.write_bytes(self.saved)
        changed = json.loads(self.saved)
        changed_raw = base64.b64decode(changed['raw']) + b'\n'
        changed['raw'] = base64.b64encode(changed_raw).decode('ascii')
        changed['sha256'] = hashlib.sha256(changed_raw).hexdigest()
        self.active.write_bytes(json.dumps(changed, ensure_ascii=False).encode())
        before = self.private_files()
        status, result, _ = self.request('/api/source-audit')
        self.assertEqual(status, 400, result)
        self.assertIn('版本', result['error'])
        self.assert_unchanged(files=before)

    def test_corrupt_raw_state_fails_explicitly_without_repair_or_fallback(self):
        self.previous.write_bytes(self.saved)
        checksum = json.loads(self.saved)
        checksum['sha256'] = '0' * 64
        invalid_base64 = json.loads(self.saved)
        invalid_base64['raw'] = 'DO_NOT_ECHO_CORRUPT_SECRET_987.65'
        for raw in [b'{DO_NOT_ECHO_CORRUPT_SECRET_987.65',
                    json.dumps(checksum).encode(), json.dumps(invalid_base64).encode()]:
            with self.subTest(variant=raw[:1]):
                self.active.write_bytes(raw)
                before = self.private_files()
                status, result, _ = self.request('/api/source-audit')
                self.assertEqual(status, 400, result)
                self.assertIn('校验失败', result['error'])
                self.assertIn('不会改用演示数字', result['error'])
                self.assertNotIn('987.65', json.dumps(result))
                self.assert_unchanged(files=before)

    def test_regular_import_has_no_audit_even_with_previous_snapshot(self):
        raw = b'date,channel,product,spend,revenue\n2026-01-05,A,synthetic,12.50,25.00\n'
        status, imported, _ = self.request('/api/import', raw=raw,
                                          headers={'X-Filename': 'synthetic.csv', 'Content-Type': 'text/csv'})
        self.assertEqual(status, 200, imported)
        self.assertTrue(self.previous.exists())
        before = self.private_files()
        status, review, _ = self.request('/api/source-audit')
        self.assertEqual(status, 200, review)
        self.assertFalse(review['available'])
        self.assertEqual(review['datasetId'], imported['datasetId'])
        self.assertNotIn('matrix', review)
        self.assert_unchanged(files=before, summary=imported)

    def test_demo_has_no_audit_even_with_previous_snapshot(self):
        status, demo, _ = self.request('/api/demo', {})
        self.assertEqual(status, 200, demo)
        self.assertTrue(self.previous.exists())
        before = self.private_files()
        status, review, _ = self.request('/api/source-audit')
        self.assertEqual(status, 200, review)
        self.assertFalse(review['available'])
        self.assertEqual(review['datasetId'], demo['datasetId'])
        self.assertNotIn('matrix', review)
        self.assert_unchanged(files=before, summary=demo)

    def test_demo_does_not_read_an_unrelated_corrupt_active_file(self):
        status, demo, _ = self.request('/api/demo', {})
        self.assertEqual(status, 200, demo)
        self.active.write_bytes(b'{DO_NOT_ECHO_UNRELATED_SECRET_987.65')
        before = self.private_files()
        status, review, _ = self.request('/api/source-audit')
        self.assertEqual(status, 200, review)
        self.assertFalse(review['available'])
        self.assertEqual(review['datasetId'], demo['datasetId'])
        self.assertNotIn('987.65', json.dumps(review))
        self.assert_unchanged(files=before, summary=demo)

    def test_post_is_not_a_source_audit_mutation_route(self):
        status, result, _ = self.request('/api/source-audit', {'activateHistory': True})
        self.assertEqual(status, 404, result)
        self.assert_unchanged()

    def test_response_cache_and_local_origin_boundaries(self):
        status, review, headers = self.request('/api/source-audit')
        self.assertEqual(status, 200, review)
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertIn("frame-ancestors 'none'", headers.get('Content-Security-Policy', ''))
        for headers in [{'Origin': 'https://external.invalid'}, {'Host': 'external.invalid'}]:
            with self.subTest(headers=headers):
                status, result, response_headers = self.request('/api/source-audit', headers=headers)
                self.assertEqual(status, 403, result)
                self.assertEqual(response_headers.get('Cache-Control'), 'no-store')
        self.assert_unchanged()


if __name__ == '__main__':
    unittest.main(verbosity=2)
