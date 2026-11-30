"""Isolated HTTP checks for synthetic weekly snapshots and private persistence.

Run directly with Python. This script starts and stops its own service on port
8767 with a temporary ADMATRIX_PRIVATE_DIR; it never reads enterprise TSVs or
contacts an existing product service. All imported values come from the local
synthetic fixture in test_period_data.py.
"""
from __future__ import annotations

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

from test_period_data import METADATA, payload, synthetic_rows

ROOT = Path(__file__).resolve().parents[1]
PORT = 8767
BASE = f'http://127.0.0.1:{PORT}'


def request(path, body=None):
    raw = None if body is None else json.dumps(body, ensure_ascii=True).encode()
    req = Request(BASE + path, data=raw, headers={'Content-Type': 'application/json'})
    try:
        with urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read())


def fixture():
    return dict(tsv=payload(synthetic_rows()).decode('utf-8-sig'),
                filename='独立合成周报.tsv', only_period='1.12-1.18', **METADATA)


class SnapshotHttpSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Never issue reset/import requests to a service we did not start.
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', PORT))
            except OSError as exc:
                raise unittest.SkipTest('隔离测试端口 8767 已占用，拒绝使用现有服务。') from exc
        cls.storage = tempfile.TemporaryDirectory(prefix='admatrix-http-snapshot-')
        cls.private = Path(cls.storage.name) / 'private'
        cls.process = None
        try:
            cls.start_server()
        except Exception:
            cls.stop_server()
            cls.storage.cleanup()
            raise

    @classmethod
    def start_server(cls):
        env = dict(os.environ, ADMATRIX_PORT=str(PORT), ADMATRIX_PRIVATE_DIR=str(cls.private))
        cls.process = subprocess.Popen([sys.executable, str(ROOT / 'server' / 'app.py')],
                                       cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if cls.process.poll() is not None:
                raise AssertionError('隔离服务启动失败: ' + cls.process.stderr.read().decode())
            try:
                if request('/api/health')[0] == 200:
                    return
            except (URLError, ConnectionError, TimeoutError):
                pass
            time.sleep(0.05)
        raise AssertionError('隔离服务未在 10 秒内启动。')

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
        self.assertEqual(request('/api/demo', {})[0], 200)
        status, self.summary = request('/api/feishu-snapshot', fixture())
        self.assertEqual(status, 200)
        self.saved = (self.private / 'active_snapshot.json').read_bytes()

    def assert_unchanged(self):
        status, current = request('/api/summary')
        self.assertEqual(status, 200)
        self.assertEqual(current, self.summary)
        self.assertEqual((self.private / 'active_snapshot.json').read_bytes(), self.saved)

    def test_import_preserves_period_nulls_and_known_subtotal(self):
        result = self.summary
        self.assertEqual(result['source'], 'feishu_snapshot')
        self.assertEqual(result['rows'], 4)
        self.assertEqual(result['dateRange'], ['2026-01-12', '2026-01-18'])
        self.assertEqual(result['kpis']['spend'], 220)
        self.assertIsNone(result['kpis']['revenue'])
        self.assertEqual(result['kpis']['knownRevenue'], 260)
        self.assertEqual(result['kpis']['revenueCoverage']['knownRows'], 2)
        self.assertEqual(result['kpis']['revenueCoverage']['totalRows'], 4)
        self.assertIsNone(result['kpis']['searchRoi'])
        self.assertIsNone(result['kpis']['roas'])
        self.assertEqual(result['daily'], [])
        self.assertEqual(len(result['periodSeries']), 1)
        self.assertFalse(result['capabilities']['optimize'])
        self.assertEqual((self.private / 'active_snapshot.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.private.stat().st_mode & 0o777, 0o700)

    def test_each_missing_required_field_is_400_without_overwrite(self):
        for field in ('tsv', 'filename', 'title', 'url', 'captured_at'):
            with self.subTest(field=field):
                bad = fixture()
                del bad[field]
                status, result = request('/api/feishu-snapshot', bad)
                self.assertEqual(status, 400, result)
                self.assert_unchanged()

    def test_wrong_types_are_400_without_overwrite(self):
        for field, value in [('tsv', 42), ('filename', []), ('title', None),
                             ('url', {}), ('captured_at', False), ('year', '2026'),
                             ('year', True), ('only_period', [])]:
            with self.subTest(field=field, value=value):
                bad = dict(fixture(), **{field: value})
                status, result = request('/api/feishu-snapshot', bad)
                self.assertEqual(status, 400, result)
                self.assert_unchanged()

    def test_invalid_urls_are_400_without_overwrite(self):
        for url in ['https://[broken', 'https://external.example/docx/a',
                    'https://u:p@synthetic.feishu.cn/docx/a',
                    'https://synthetic.feishu.cn:444/docx/a']:
            with self.subTest(url=url):
                status, result = request('/api/feishu-snapshot', dict(fixture(), url=url))
                self.assertEqual(status, 400, result)
                self.assert_unchanged()

    def test_bad_content_and_unknown_fields_are_400_without_overwrite(self):
        cases = [dict(fixture(), tsv='invalid headers'), dict(fixture(), unknown='value'),
                 dict(fixture(), tsv='\ud800'), [], {'tsv': 'missing metadata'}]
        for bad in cases:
            with self.subTest(case=type(bad).__name__):
                status, result = request('/api/feishu-snapshot', bad)
                self.assertEqual(status, 400, result)
                self.assert_unchanged()

    def test_optimize_and_contract_cannot_promote_weekly_snapshot(self):
        status, result = request('/api/optimize', {'budget': 100, 'objective': 'balanced'})
        self.assertEqual(status, 400, result)
        status, result = request('/api/contract', dict(datasetId=self.summary['datasetId'],
                                                     confirmed=True, comparable=True))
        self.assertEqual(status, 400, result)
        self.assert_unchanged()

    def test_partial_week_filters_are_rejected_and_full_week_is_available(self):
        status, result = request('/api/summary?start=2026-01-13&end=2026-01-18')
        self.assertEqual(status, 400, result)
        status, result = request('/api/summary?start=2026-01-12&end=2026-01-18')
        self.assertEqual(status, 200, result)
        self.assertEqual(result['rows'], 4)
        self.assert_unchanged()

    def test_service_restart_restores_same_snapshot_and_nulls(self):
        self.stop_server()
        self.start_server()
        self.assert_unchanged()


if __name__ == '__main__':
    unittest.main(verbosity=2)
