"""Synthetic graph/draft HTTP checks on an owned ephemeral local service.

Uses a fresh temporary ADMATRIX_PRIVATE_DIR and never contacts port 8765 or
reads the application's normal private directory. Run this file with Python.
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

from test_period_data import METADATA, payload
from test_decision_tools import source_rows

ROOT = Path(__file__).resolve().parents[1]


class DecisionHttpSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.storage = tempfile.TemporaryDirectory(prefix='admatrix-decision-http-')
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
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if cls.process.poll() is not None:
                    raise AssertionError('Owned synthetic service failed: ' + cls.process.stderr.read().decode())
                try:
                    if cls.request('/api/health')[0] == 200:
                        # Give a bind failure time to surface before any mutation.
                        time.sleep(.05)
                        if cls.process.poll() is not None:
                            raise AssertionError('Synthetic service lost ephemeral-port ownership.')
                        return
                except (URLError, ConnectionError, TimeoutError):
                    pass
                time.sleep(.05)
            raise AssertionError('Owned synthetic service did not start within 30 seconds.')
        except Exception:
            cls.stop_server()
            cls.storage.cleanup()
            raise

    @classmethod
    def request(cls, path, body=None):
        raw = None if body is None else json.dumps(body, ensure_ascii=True).encode()
        req = Request(cls.base + path, data=raw, headers={'Content-Type': 'application/json'})
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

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
        fixture = dict(tsv=payload(source_rows()).decode('utf-8-sig'),
                       filename='synthetic-decision-week.tsv', **METADATA)
        status, self.summary = self.request('/api/feishu-snapshot', fixture)
        self.assertEqual(status, 200, self.summary)
        self.saved = (self.private / 'active_snapshot.json').read_bytes()

    def test_question_rejects_stale_dataset_before_query(self):
        status, result = self.request('/api/ask', {'question': '各渠道消耗', 'datasetId': 'stale-release-version'})
        self.assertEqual(status, 409)
        self.assertEqual(result['code'], 'DATASET_CHANGED')
        self.assert_unchanged()
        status, result = self.request('/api/ask', {'question': '各渠道消耗', 'datasetId': self.summary['datasetId']})
        self.assertEqual(status, 200, result)
        self.assertEqual(result['evidence']['datasetId'], self.summary['datasetId'])

    def test_weekly_demo_preserves_working_file_and_loads_from_demo(self):
        status, _ = self.request('/api/demo-weekly', {'datasetId': self.summary['datasetId']})
        self.assertEqual(status, 400)
        self.assert_unchanged()
        status, initial = self.request('/api/demo', {})
        self.assertEqual(status, 200)
        status, weekly = self.request('/api/demo-weekly', {'datasetId': initial['datasetId']})
        self.assertEqual(status, 200, weekly)
        self.assertEqual(weekly['rows'], 12)
        self.assertIn('合成', weekly['filename'])
        self.assertEqual(weekly['provenance']['granularity'], 'weekly')
        self.assertEqual(self.request('/api/demo-weekly', {'datasetId': weekly['datasetId']})[0], 400)

    def draft(self, **changes):
        result = dict(datasetId=self.summary['datasetId'], totalBudget='0.03', mode='historical_share')
        result.update(changes)
        return result

    def assert_unchanged(self):
        status, summary = self.request('/api/summary')
        self.assertEqual(status, 200)
        self.assertEqual(summary, self.summary)
        self.assertEqual((self.private / 'active_snapshot.json').read_bytes(), self.saved)

    def test_model_mode_is_opt_in_and_missing_private_key_never_claims_connected(self):
        status, connections = self.request('/api/connectors')
        self.assertEqual(status, 200)
        self.assertFalse(connections['llm']['configured'])
        self.assertEqual(connections['llm']['tokensUsed'], 0)
        status, result = self.request('/api/ask', {'question': '消耗', 'parser': 'model'})
        self.assertEqual(status, 400)
        self.assertIn('模型尚未启用', result['error'])
        status, result = self.request('/api/ask', {'question': '消耗'})
        self.assertEqual(status, 200)
        self.assertNotIn('modelUnderstanding', result)
        self.assertEqual(self.request('/api/ask', {'question': '消耗', 'parser': 'other'})[0], 400)
        self.assert_unchanged()

    def test_budget_comparison_is_same_total_same_constraints_and_read_only(self):
        status, result = self.request('/api/budget-draft', self.draft())
        self.assertEqual(status, 200, result)
        comparison = result['scenarioComparison']
        self.assertEqual(comparison['status'], 'available')
        self.assertEqual([row['id'] for row in comparison['scenarios']], ['current', 'historical_share', 'equal_share'])
        for row in comparison['scenarios']:
            self.assertTrue(row['certificate']['sameTotal'])
            self.assertTrue(row['certificate']['sameConstraints'])
            self.assertTrue(row['certificate']['boundsSatisfied'])
            self.assertEqual(sum(item['amountCents'] for item in row['allocations']), 3)
        self.assertFalse(comparison['predictsRevenue'])
        self.assertFalse(comparison['executed'])
        self.assert_unchanged()

    def test_question_plan_preserves_product_grouping_and_missing_source_evidence(self):
        status, result = self.request('/api/ask', {'question': '按商品汇总消耗与成交金额'})
        self.assertEqual(status, 200, result)
        self.assertEqual(result['queryPlan']['groupBy'], 'product')
        self.assertEqual(len(result['table']), 1)
        self.assertEqual(result['table'][0]['sourceRows'], [2, 3, 4, 5])
        self.assertIsNone(result['table'][0]['revenue'])
        status, result = self.request('/api/ask', {'question': '哪些渠道缺失成交金额？'})
        self.assertEqual(status, 200, result)
        self.assertEqual(result['queryPlan']['intent'], 'missing')
        self.assertEqual(result['table'][0]['missingSourceRows'], [5])
        self.assert_unchanged()

    def test_graph_get_returns_current_evidence_and_noncausal_structure(self):
        status, graph = self.request('/api/knowledge-graph')
        self.assertEqual(status, 200, graph)
        self.assertEqual(graph['datasetId'], self.summary['datasetId'])
        self.assertEqual(graph['coverage']['sourceRows'], [2, 3, 4, 5])
        self.assertTrue(all(e['causal'] is False for e in graph['edges']))
        self.assertFalse(graph['coverage']['fullDocumentUnderstanding'])
        self.assert_unchanged()

    def test_diagnostics_preserve_unknown_total_and_two_coverage_denominators(self):
        status, review = self.request('/api/diagnostics')
        self.assertEqual(status, 200, review)
        self.assertEqual(review['datasetId'], self.summary['datasetId'])
        self.assertEqual(review['rowCount'], 4)
        self.assertIsNone(review['totals']['revenue'])
        revenue = review['coverage']['revenue']
        self.assertEqual(revenue['knownSubtotal'], 75)
        self.assertEqual(revenue['rowRatio'], .75)
        self.assertAlmostEqual(revenue['spendWeightedRatio'], .6)
        self.assertEqual(revenue['missingSourceRows'], [5])
        self.assertFalse(review['capabilities']['trend'])
        self.assertFalse(review['capabilities']['budgetRecommendation'])
        self.assert_unchanged()

    def test_diagnostics_filtered_denominators_and_evidence_match_scope(self):
        status, review = self.request('/api/diagnostics?channel=AD&start=2026-01-05&end=2026-01-11')
        self.assertEqual(status, 200, review)
        self.assertEqual(review['scope']['channel'], 'AD')
        self.assertEqual(review['rowCount'], 1)
        self.assertEqual(review['evidence']['sourceRows'], [3])
        self.assertEqual(review['coverage']['revenue']['rowRatio'], 1)
        self.assertEqual(review['coverage']['revenue']['spendWeightedRatio'], 1)
        self.assertEqual(review['tools'][0]['spendShare'], 1)
        self.assert_unchanged()

    def test_diagnostics_reject_non_scope_duplicate_and_partial_period_inputs(self):
        for query in ['?budget=3', '?unknown=1', '?channel=AD&channel=AD',
                      '?start=2026-01-06&end=2026-01-11', '?channel=unknown']:
            with self.subTest(query=query):
                status, result = self.request('/api/diagnostics' + query)
                self.assertEqual(status, 400, result)
                self.assert_unchanged()

    def test_diagnostics_post_is_not_a_mutation_route(self):
        status, result = self.request('/api/diagnostics', {})
        self.assertEqual(status, 404, result)
        self.assert_unchanged()

    def test_graph_filters_restrict_source_rows(self):
        status, graph = self.request('/api/knowledge-graph?channel=AD&start=2026-01-05&end=2026-01-11')
        self.assertEqual(status, 200, graph)
        self.assertEqual(graph['coverage']['sourceRows'], [3])
        self.assertEqual(graph['scope']['channel'], 'AD')
        self.assert_unchanged()

    def test_graph_unknown_duplicate_and_partial_period_filters_are_400(self):
        for query in ['?budget=3', '?unknown=1', '?channel=AD&channel=AD',
                      '?start=2026-01-06&end=2026-01-11', '?channel=unknown']:
            with self.subTest(query=query):
                status, result = self.request('/api/knowledge-graph' + query)
                self.assertEqual(status, 400, result)
                self.assert_unchanged()

    def test_budget_explicit_historical_share_conserves_three_cents(self):
        status, draft = self.request('/api/budget-draft', self.draft())
        self.assertEqual(status, 200, draft)
        self.assertEqual(draft['totalBudgetCents'], 3)
        self.assertEqual(sum(a['amountCents'] for a in draft['allocations']), 3)
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertFalse(draft['executed'])
        self.assertFalse(draft['optimizeUnlocked'])
        self.assert_unchanged()

    def test_budget_custom_overallocation_is_a_visible_unexecuted_draft(self):
        status, draft = self.request('/api/budget-draft', self.draft(mode='custom', allocations=[dict(channel='AD', amount='0.04')]))
        self.assertEqual(status, 200, draft)
        self.assertEqual(draft['overAllocatedCents'], 1)
        self.assertFalse(draft['checks']['arithmeticReady'])
        self.assertFalse(draft['executed'])
        self.assertIsNone(next(a for a in draft['allocations'] if a['channel'] == '豆荚')['amount'])
        self.assert_unchanged()

    def test_budget_invalid_version_unknown_fields_and_invalid_period_are_400(self):
        for changes in [dict(datasetId='old'), dict(objective='roi'),
                        dict(mode='custom', allocations=[dict(channel='unknown', amount='1')]),
                        dict(period=dict(start='2026-01-06', end='2026-01-11')),
                        dict(filters=dict(start='2026-01-06', end='2026-01-11')),
                        dict(totalBudget='0.001'), dict(maxChange=True)]:
            with self.subTest(changes=changes):
                status, result = self.request('/api/budget-draft', self.draft(**changes))
                self.assertEqual(status, 400, result)
                self.assert_unchanged()

    def test_budget_caps_and_change_flags_do_not_unlock_existing_optimizer(self):
        status, draft = self.request('/api/budget-draft', self.draft(totalBudget='100.10', maxChange='0',
                                                                   limits=[dict(channel='AD', maxAmount='0')]))
        self.assertEqual(status, 200, draft)
        self.assertTrue(draft['checks']['declaredLimitsSatisfied'])
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertTrue(draft['checks']['reviewFlags'])
        self.assertEqual(next(a for a in draft['allocations'] if a['channel'] == 'AD')['amountCents'], 0)
        for path, request in [('/api/optimize', dict(budget=100, objective='balanced')),
                              ('/api/contract', dict(datasetId=self.summary['datasetId'], confirmed=True, comparable=True))]:
            status, result = self.request(path, request)
            self.assertEqual(status, 400, result)
        self.assert_unchanged()

    def test_planning_period_and_reason_do_not_change_source_evidence(self):
        allocations = [dict(channel=channel, amount=amount, reason='待业务复核的合成调整依据')
                       for channel, amount in [('豆荚', '10.01'), ('AD', '20.02'),
                                               ('合约', '30.03'), ('粉条', '40.04')]]
        planning = dict(targetPeriod=dict(start='2026-01-12', end='2026-01-18'),
                        objective='核对下一期人工计划', basisNote='合成约束验收，不代表真实经营计划',
                        reviewOwner='测试复核角色')
        status, draft = self.request('/api/budget-draft', self.draft(
            mode='custom', totalBudget='100.10', allocations=allocations, planning=planning))
        self.assertEqual(status, 200, draft)
        self.assertEqual(draft['sourcePeriod'], dict(start='2026-01-05', end='2026-01-11'))
        self.assertEqual(draft['period'], ['2026-01-05', '2026-01-11'])
        self.assertEqual(draft['targetPeriod'], planning['targetPeriod'])
        self.assertEqual(draft['planning'], planning)
        self.assertTrue(draft['planningReadiness']['readyForReview'])
        self.assertTrue(all(a['reason'] == '待业务复核的合成调整依据' for a in draft['allocations']))
        self.assertEqual(draft['evidence']['scope'], {})
        self.assertTrue(draft['requiresHumanReview'])
        self.assertFalse(draft['executed'])
        self.assert_unchanged()

    def test_fixed_minimum_and_cap_are_respected_during_historical_drafting(self):
        status, draft = self.request('/api/budget-draft', self.draft(
            totalBudget='100.10', limits=[dict(channel='合约', fixedAmount='30.03'),
                                         dict(channel='AD', minAmount='20.00'),
                                         dict(channel='豆荚', maxAmount='12.00')]))
        self.assertEqual(status, 200, draft)
        self.assertEqual(sum(a['amountCents'] for a in draft['allocations']), 10010)
        by_tool = {a['channel']: a for a in draft['allocations']}
        self.assertEqual(by_tool['合约']['amountCents'], 3003)
        self.assertGreaterEqual(by_tool['AD']['amountCents'], 2000)
        self.assertLessEqual(by_tool['豆荚']['amountCents'], 1200)
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertFalse(draft['planningReadiness']['readyForReview'])
        self.assertIsNone(draft['targetPeriod'])
        self.assert_unchanged()

    def test_custom_constraint_violations_and_missing_plan_remain_visible(self):
        status, draft = self.request('/api/budget-draft', self.draft(
            mode='custom', totalBudget='1.00', allocations=[dict(channel='AD', amount='1.00')],
            limits=[dict(channel='AD', minAmount='2.00'), dict(channel='合约', fixedAmount='0.50')]))
        self.assertEqual(status, 200, draft)
        by_tool = {a['channel']: a for a in draft['allocations']}
        self.assertTrue(by_tool['AD']['belowMinimum'])
        self.assertIsNone(by_tool['合约']['amount'])
        self.assertEqual(by_tool['合约']['fixedAmountCents'], 50)
        self.assertFalse(draft['planningReadiness']['readyForReview'])
        self.assertFalse(draft['checks']['arithmeticReady'])
        self.assert_unchanged()

    def test_infeasible_or_malformed_planning_requests_cannot_modify_snapshot(self):
        for changes in [
                dict(totalBudget='0.01', limits=[dict(channel='合约', fixedAmount='0.02')]),
                dict(limits=[dict(channel=c, maxAmount='0') for c in ['豆荚', 'AD', '合约', '粉条']]),
                dict(planning=dict(targetPeriod=dict(start='2026-02-30', end='2026-03-01'))),
                dict(planning=dict(reviewOwner=True)),
                dict(planning=dict(approved=True)),
                dict(limits=[dict(channel='AD', minAmount='2', maxAmount='1')])]:
            with self.subTest(changes=changes):
                status, result = self.request('/api/budget-draft', self.draft(**changes))
                self.assertEqual(status, 400, result)
                self.assert_unchanged()

    def test_generic_demo_budget_is_rejected_without_promotion(self):
        status, demo = self.request('/api/demo', {})
        self.assertEqual(status, 200, demo)
        status, result = self.request('/api/budget-draft', self.draft(datasetId=demo['datasetId']))
        self.assertEqual(status, 400, result)
        status, current = self.request('/api/summary')
        self.assertEqual(status, 200, current)
        self.assertEqual(current, demo)


if __name__ == '__main__':
    unittest.main(verbosity=2)
