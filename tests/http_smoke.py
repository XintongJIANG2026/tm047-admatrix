"""Local API integration checks using synthetic reports only.

Run only against a separate synthetic service on port 8766 with a temporary
ADMATRIX_PRIVATE_DIR, never against the user's current product on port 8765:
    python3 tests/http_smoke.py
The finalizer restores /api/demo even when a check fails. Pre-existing imported
or real data is refused before any mutation.
"""
import csv
import io
import json
import os
import unittest
from decimal import Decimal
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

BASE = os.environ.get('ADMATRIX_TEST_URL', 'http://127.0.0.1:8766')


def request(path, payload=None, raw=None, headers=None):
    hdr = {'Content-Type': 'application/json'}
    hdr.update(headers or {})
    body = raw if raw is not None else json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = Request(BASE + path, data=body, headers=hdr)
    try:
        with urlopen(req, timeout=10) as r:
            data = r.read()
            return r.status, dict(r.headers), json.loads(data) if r.headers.get_content_type() == 'application/json' else data
    except HTTPError as e:
        data = e.read()
        return e.code, dict(e.headers), json.loads(data)


def csv_fixture():
    return ('日期,渠道,商品,消耗,归因成交金额,订单数,点击数,曝光数\n'
            '2026-10-07,甲渠道,酸酶水,100,200,2,50,1000\n'
            '2026-10-08,乙渠道,白棉片,200,300,3,80,2000\n').encode('utf-8-sig')


def import_csv():
    return request('/api/import', raw=csv_fixture(), headers={'X-Filename': quote('HTTP合成.csv'), 'Content-Type': 'text/csv'})


SYNTHETIC_CONTRACT = dict(currency='CNY', amountUnit='yuan', attributionWindow='HTTP测试合成同一7日窗口',
                          revenueBasis='platform_attributed', confirmed=True, comparable=True)


def confirm_contract(comparable=True, dataset_id=None):
    current_id = request('/api/summary')[2]['datasetId'] if dataset_id is None else dataset_id
    return request('/api/contract', payload=dict(SYNTHETIC_CONTRACT, comparable=comparable, datasetId=current_id))


def import_filter_fixture():
    raw = ('日期,渠道,商品,消耗,归因成交金额,订单数,点击数,曝光数\n'
           '2026-10-01,甲渠道,酸酶水,10,30,1,5,50\n'
           '2026-10-01,甲渠道,白棉片,20,20,2,,100\n'
           '2026-10-02,甲渠道,酸酶水,30,90,3,15,150\n'
           '2026-10-02,乙渠道,酸酶水,40,80,4,20,200\n'
           '2026-10-03,乙渠道,白棉片,50,100,,25,250\n'
           '2026-10-04,乙渠道,修护精华,60,240,6,30,300\n').encode('utf-8-sig')
    return request('/api/import', raw=raw, headers={'X-Filename': quote('HTTP筛选合成.csv'), 'Content-Type': 'text/csv'})


class LocalHttpSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if request('/api/summary')[2].get('source') != 'demo':
            raise unittest.SkipTest('拒绝覆盖已加载的导入/真实数据；请使用隔离的合成演示服务。')

    @classmethod
    def tearDownClass(cls):
        status, _, body = request('/api/demo', payload={})
        if status != 200 or body.get('source') != 'demo' or body.get('rows') != 336:
            raise AssertionError('Failed to restore synthetic demo state')

    def setUp(self):
        self.assertEqual(request('/api/demo', payload={})[0], 200)

    def test_health(self):
        status, headers, body = request('/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(body['status'], 'ok')
        self.assertIs(body['localOnly'], True)
        self.assertEqual(headers['Cache-Control'], 'no-store')

    def test_summary_declares_synthetic_source(self):
        status, _, body = request('/api/summary')
        self.assertEqual(status, 200)
        self.assertEqual(body['source'], 'demo')
        self.assertEqual(body['rows'], 336)
        self.assertTrue(any('合成' in s for s in body['quality']['warnings']))

    def test_ask_computes_imported_data_and_source(self):
        self.assertEqual(import_csv()[0], 200)
        status, _, result = request('/api/ask', payload={'question': '各渠道消耗排名'})
        self.assertEqual(status, 200)
        self.assertEqual(result['evidence']['matchedRows'], 2)
        self.assertEqual(result['evidence']['source'], 'imported')
        self.assertEqual(result['table'][0]['channel'], '乙渠道')
        self.assertIn('0 模型 Token', result['mode'])

    def test_optimize_preserves_exact_cents_and_budget(self):
        import_csv()
        self.assertEqual(confirm_contract()[0], 200)
        status, _, result = request('/api/optimize', payload={'budget': 1000.01, 'objective': 'balanced', 'maxChange': 0.2})
        self.assertEqual(status, 200)
        self.assertEqual(sum(Decimal(str(r['proposed'])) for r in result['allocations']), Decimal('1000.01'))
        self.assertIn('非强化学习', result['method'])

    def test_template_is_valid_utf8_csv(self):
        status, headers, body = request('/api/template.csv')
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers['Content-Type'])
        rows = list(csv.DictReader(io.StringIO(body.decode('utf-8-sig'))))
        self.assertEqual(len(rows), 1)
        self.assertIn('归因成交金额', rows[0])

    def test_csv_import_updates_dataset(self):
        status, _, body = import_csv()
        self.assertEqual(status, 200)
        self.assertEqual(body['source'], 'imported')
        self.assertEqual(body['filename'], 'HTTP合成.csv')
        self.assertEqual(body['rows'], 2)
        self.assertEqual(body['kpis']['spend'], 300)
        self.assertEqual(body['kpis']['revenue'], 500)

    def test_xlsx_import_parses_first_worksheet(self):
        import openpyxl
        book = openpyxl.Workbook()
        book.active.append(['日期', '渠道', '商品', '消耗', '归因成交金额'])
        book.active.append(['2026-10-08', '甲渠道', '酸酶水', 12.34, 20])
        buf = io.BytesIO()
        book.save(buf)
        status, _, body = request('/api/import', raw=buf.getvalue(), headers={'X-Filename': quote('HTTP合成.xlsx'), 'Content-Type': 'application/octet-stream'})
        self.assertEqual(status, 200)
        self.assertEqual(body['rows'], 1)
        self.assertEqual(body['kpis']['spend'], 12.34)
        self.assertIsNone(body['kpis']['orders'])

    def test_invalid_import_keeps_previous_dataset(self):
        before = import_csv()[2]
        status, _, body = request('/api/import', raw=b'date,channel,spend,revenue\n2026-02-30,A,100,200\n', headers={'X-Filename': 'bad.csv'})
        self.assertEqual(status, 400)
        self.assertIn('error', body)
        after = request('/api/summary')[2]
        self.assertEqual(after['datasetId'], before['datasetId'])
        self.assertEqual(after['kpis'], before['kpis'])

    def test_invalid_aggregate_keeps_previous_dataset(self):
        before = import_csv()[2]
        raw = b'date,channel,spend,revenue\n2026-10-07,A,1e308,1e308\n2026-10-08,B,1e308,1e308\n'
        status, _, body = request('/api/import', raw=raw, headers={'X-Filename': 'overflow.csv'})
        self.assertEqual(status, 400)
        after_status, _, after = request('/api/summary')
        self.assertEqual(after_status, 200)
        self.assertEqual(after['datasetId'], before['datasetId'])

    def test_json_validation_is_controlled(self):
        self.assertEqual(request('/api/ask', raw=b'not json')[0], 400)
        self.assertEqual(request('/api/optimize', payload=[])[0], 400)
        self.assertEqual(request('/api/optimize', payload={'budget': -1})[0], 400)

    def test_untrusted_host_is_rejected(self):
        status, _, body = request('/api/summary', headers={'Host': 'evil.example'})
        self.assertEqual(status, 403)
        self.assertIn('error', body)

    def test_external_origin_cannot_read_or_mutate(self):
        self.assertEqual(request('/api/summary', headers={'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(request('/api/demo', payload={}, headers={'Origin': 'https://evil.example'})[0], 403)

    def test_connectors_do_not_claim_unconfigured_authorization(self):
        status, _, body = request('/api/connectors')
        self.assertEqual(status, 200)
        self.assertFalse(body['llm']['configured'])
        self.assertEqual(body['llm']['tokensUsed'], 0)
        self.assertTrue(all(c['status'] == 'pending' for c in body['items'] if c['id'] != 'file'))

    def test_csv_exports_include_scenario_label(self):
        import_csv()
        self.assertEqual(confirm_contract()[0], 200)
        status, _, body = request('/api/plan.csv?budget=1000.01&objective=revenue&maxChange=0.2')
        self.assertEqual(status, 200)
        rows = list(csv.DictReader(io.StringIO(body.decode('utf-8-sig'))))
        self.assertTrue(all(row['note'] == 'SCENARIO_ONLY_NOT_CAUSAL' for row in rows))
        self.assertEqual(sum(Decimal(r['proposed']) for r in rows), Decimal('1000.01'))


class LocalHttpFilterSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if request('/api/summary')[2].get('source') != 'demo':
            raise unittest.SkipTest('拒绝覆盖已加载的导入/真实数据；请使用隔离的合成演示服务。')

    @classmethod
    def tearDownClass(cls):
        status, _, body = request('/api/demo', payload={})
        if status != 200 or body.get('source') != 'demo' or body.get('rows') != 336:
            raise AssertionError('Failed to restore 336-row synthetic demo state')

    def setUp(self):
        status, _, self.root_summary = import_filter_fixture()
        self.assertEqual(status, 200)
        self.assertEqual(confirm_contract()[0], 200)

    def test_combined_summary_matches_rows_kpis_and_root_identity(self):
        filters = dict(start='2026-10-02', end='2026-10-02', channel='甲渠道', product='酸酶水')
        status, _, result = request('/api/summary?' + urlencode(filters))
        self.assertEqual(status, 200)
        self.assertEqual(result['rows'], 1)
        self.assertEqual(result['kpis']['spend'], 30)
        self.assertEqual(result['kpis']['revenue'], 90)
        self.assertEqual(result['kpis']['orders'], 3)
        self.assertEqual(result['filters'], filters)
        self.assertEqual(result['datasetId'], self.root_summary['datasetId'])

    def test_date_errors_are_400_and_do_not_replace_data(self):
        for filters in [dict(start='2026-02-30'), dict(end='2026/10/01'), dict(start='2026-10-03', end='2026-10-01')]:
            with self.subTest(filters=filters):
                status, _, body = request('/api/summary?' + urlencode(filters))
                self.assertEqual(status, 400)
                self.assertIn('error', body)
        self.assertEqual(request('/api/summary')[2]['datasetId'], self.root_summary['datasetId'])

    def test_unknown_filter_entities_and_keys_are_400(self):
        for filters in [dict(channel='不存在'), dict(product='面霜'), dict(currency='CNY')]:
            with self.subTest(filters=filters):
                self.assertEqual(request('/api/summary?' + urlencode(filters))[0], 400)
        self.assertEqual(request('/api/ask', payload={'question': '各渠道消耗', 'filters': {'product': '面霜'}})[0], 400)

    def test_duplicate_query_parameters_are_rejected(self):
        for query in ['start=2026-10-01&start=2026-10-02', 'channel=&channel=', 'budget=100&budget=200']:
            with self.subTest(query=query):
                self.assertEqual(request('/api/summary?' + query)[0], 400)

    def test_post_filter_validation_returns_controlled_400(self):
        for filters in [[], '甲渠道', 47, {'start': []}, {'channel': False}, {'channels': '甲渠道'}]:
            with self.subTest(filters=filters):
                self.assertEqual(request('/api/ask', payload={'question': '各渠道消耗', 'filters': filters})[0], 400)
                self.assertEqual(request('/api/optimize', payload={'budget': 1000, 'filters': filters})[0], 400)

    def test_empty_scope_summary_ask_export_and_optimize(self):
        filters = {'start': '2099-01-01'}
        status, _, result = request('/api/summary?' + urlencode(filters))
        self.assertEqual(status, 200)
        self.assertEqual(result['rows'], 0)
        self.assertEqual(result['kpis']['spend'], 0)
        self.assertIsNone(result['kpis']['orders'])
        self.assertEqual(result['dateRange'], [])
        status, _, answer = request('/api/ask', payload={'question': '最近7天每日消耗趋势', 'filters': filters})
        self.assertEqual(status, 200)
        self.assertEqual(answer['table'], [])
        self.assertIn('没有匹配', answer['answer'])
        self.assertEqual(request('/api/optimize', payload={'budget': 1000, 'filters': filters})[0], 400)
        status, _, raw = request('/api/export.csv?' + urlencode(filters))
        self.assertEqual(status, 200)
        self.assertEqual(list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))), [])

    def test_csv_export_only_contains_selected_rows(self):
        filters = {'start': '2026-10-02', 'end': '2026-10-03', 'channel': '乙渠道'}
        status, _, raw = request('/api/export.csv?' + urlencode(filters))
        self.assertEqual(status, 200)
        rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        self.assertEqual(len(rows), 2)
        self.assertEqual({r['channel'] for r in rows}, {'乙渠道'})
        self.assertEqual(sum(Decimal(r['spend']) for r in rows), Decimal('90'))

    def test_scoped_question_cannot_silently_answer_excluded_channel(self):
        filters = {'channel': '甲渠道'}
        status, _, answer = request('/api/ask', payload={'question': '各渠道消耗排名', 'filters': filters})
        self.assertEqual(status, 200)
        self.assertEqual(answer['table'][0]['spend'], 60)
        self.assertEqual(answer['evidence']['scope'], filters)
        self.assertEqual(answer['evidence']['matchedRows'], 3)
        self.assertIn('当前全局筛选范围内', answer['answer'])
        self.assertNotIn('当前数据集全部记录', answer['answer'])
        status, _, answer = request('/api/ask', payload={'question': '乙渠道的消耗', 'filters': filters})
        self.assertEqual(status, 200)
        self.assertEqual(answer['table'], [])
        self.assertEqual(answer['evidence']['matchedRows'], 0)
        self.assertIn('当前全局筛选范围内', answer['answer'])

    def test_scoped_optimization_and_plan_csv_are_the_same_decision(self):
        filters = {'start': '2026-10-02', 'end': '2026-10-03', 'product': '酸酶水'}
        payload = dict(budget=1000.01, objective='balanced', maxChange=.2, filters=filters)
        status, _, decision = request('/api/optimize', payload=payload)
        self.assertEqual(status, 200)
        self.assertEqual(decision['currentBudget'], 70)
        self.assertEqual(decision['period'], ['2026-10-02', '2026-10-02'])
        self.assertEqual(decision['evidence']['rows'], 2)
        self.assertEqual(decision['evidence']['scope'], filters)
        query = dict(filters, budget=payload['budget'], objective=payload['objective'], maxChange=payload['maxChange'])
        status, _, raw = request('/api/plan.csv?' + urlencode(query))
        self.assertEqual(status, 200)
        rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        actual = {r['channel']: Decimal(r['proposed']) for r in rows}
        expected = {r['channel']: Decimal(str(r['proposed'])) for r in decision['allocations']}
        self.assertEqual(actual, expected)
        self.assertEqual(sum(actual.values()), Decimal('1000.01'))
        self.assertTrue(all(json.loads(r['filters']) == filters for r in rows))
        self.assertTrue(all(r['datasetId'] == self.root_summary['datasetId'] for r in rows))
        self.assertTrue(all(r['periodStart'] == '2026-10-02' and r['periodEnd'] == '2026-10-02' for r in rows))

    def test_blank_and_no_filter_have_identical_summary(self):
        original = request('/api/summary')[2]
        empty = request('/api/summary?start=&end=&channel=&product=')[2]
        self.assertEqual(empty, original)

    def test_unconfirmed_import_blocks_plans_but_keeps_read_only_analytics(self):
        status, _, result = import_filter_fixture()
        self.assertEqual(status, 200)
        self.assertIs(result['contract']['confirmed'], False)
        self.assertEqual(request('/api/optimize', payload={'budget': 1000})[0], 400)
        self.assertEqual(request('/api/plan.csv?budget=1000')[0], 400)
        status, _, answer = request('/api/ask', payload={'question': '各渠道消耗排名'})
        self.assertEqual(status, 200)
        self.assertEqual(answer['evidence']['matchedRows'], 6)
        self.assertNotIn('¥', answer['answer'])
        self.assertIn('金额单位尚未确认', answer['answer'])
        self.assertEqual(answer['evidence']['contract']['currency'], 'UNKNOWN')

    def test_contract_confirmation_preserves_data_and_allows_scenario(self):
        before = import_filter_fixture()[2]
        status, _, after = confirm_contract()
        self.assertEqual(status, 200)
        self.assertEqual(after['datasetId'], before['datasetId'])
        self.assertEqual(after['kpis'], before['kpis'])
        self.assertIs(after['contract']['confirmed'], True)
        self.assertIn('confirmedAt', after['contract'])
        self.assertEqual(request('/api/optimize', payload={'budget': 1000})[0], 200)
        status, _, answer = request('/api/ask', payload={'question': '各渠道成交金额'})
        self.assertEqual(status, 200)
        self.assertIn('消耗 ¥210.00', answer['answer'])
        self.assertNotIn('金额单位尚未确认', answer['answer'])
        self.assertEqual(answer['evidence']['datasetId'], before['datasetId'])

    def test_confirmed_noncomparable_reports_cannot_generate_plans(self):
        self.assertEqual(confirm_contract(comparable=False)[0], 200)
        status, _, result = request('/api/summary')
        self.assertEqual(status, 200)
        self.assertIs(result['contract']['confirmed'], True)
        self.assertIs(result['contract']['comparable'], False)
        self.assertEqual(request('/api/optimize', payload={'budget': 1000})[0], 400)
        self.assertEqual(request('/api/plan.csv?budget=1000')[0], 400)

    def test_reimport_same_content_invalidates_prior_confirmation(self):
        confirmed = request('/api/summary')[2]
        imported = import_filter_fixture()[2]
        self.assertEqual(imported['datasetId'], confirmed['datasetId'])
        self.assertIs(imported['contract']['confirmed'], False)
        self.assertEqual(request('/api/optimize', payload={'budget': 1000})[0], 400)

    def test_invalid_contract_does_not_replace_previous_valid_contract(self):
        before = request('/api/summary')[2]
        for payload in [[], {}, dict(SYNTHETIC_CONTRACT, currency='USD'), dict(SYNTHETIC_CONTRACT, comparable=1)]:
            with self.subTest(payload=payload):
                if isinstance(payload, dict):
                    payload = dict(payload, datasetId=before['datasetId'])
                self.assertEqual(request('/api/contract', payload=payload)[0], 400)
                after = request('/api/summary')[2]
                self.assertEqual(after['datasetId'], before['datasetId'])
                self.assertEqual(after['contract'], before['contract'])

    def test_stale_contract_dataset_id_is_rejected(self):
        old_id = self.root_summary['datasetId']
        current = import_csv()[2]
        self.assertNotEqual(current['datasetId'], old_id)
        status, _, error = confirm_contract(dataset_id=old_id)
        self.assertEqual(status, 400)
        self.assertIn('error', error)
        after = request('/api/summary')[2]
        self.assertEqual(after['datasetId'], current['datasetId'])
        self.assertIs(after['contract']['confirmed'], False)
        self.assertEqual(confirm_contract(dataset_id=current['datasetId'])[0], 200)

    def test_contract_confirmation_requires_an_explicit_dataset_id(self):
        self.assertEqual(request('/api/contract', payload=SYNTHETIC_CONTRACT)[0], 400)

    def test_http_question_ratios_and_lowest_sort_keep_metric_semantics(self):
        status, _, ctr = request('/api/ask', payload={'question': '各渠道CTR从低到高排名'})
        self.assertEqual(status, 200)
        self.assertEqual(ctr['table'][0]['channel'], '乙渠道')
        self.assertEqual(ctr['table'][0]['ctr'], .1)
        self.assertIsNone(ctr['table'][1]['ctr'])
        status, _, spend = request('/api/ask', payload={'question': '哪个渠道消耗最低'})
        self.assertEqual(status, 200)
        self.assertEqual(spend['table'][0]['channel'], '甲渠道')


if __name__ == '__main__':
    unittest.main(verbosity=2)
