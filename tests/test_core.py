"""Independent behavioral checks for data integrity and advertised decisions.

Run: python3 -m unittest discover -s tests -v
Fixtures are synthetic and never contain enterprise data or credentials.
"""
import io
import sys
import unittest
from datetime import datetime
from pathlib import Path
from decimal import Decimal

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'server'))
import core


def record(day='2026-10-08', channel='巨量千川', product='酸酶水', spend=100, revenue=200, **kwargs):
    return dict(date=day, channel=channel, product=product, spend=spend, revenue=revenue, **kwargs)


def dataset(records):
    return core.Dataset(core.normalize(records), source='upload', filename='测试合成数据.csv').with_contract({
        'currency': 'CNY', 'amountUnit': 'yuan', 'attributionWindow': '测试合成数据统一7日窗口',
        'revenueBasis': 'platform_attributed', 'confirmed': True, 'comparable': True,
    })


class NormalizeIntegrityTests(unittest.TestCase):
    def test_missing_required_column_is_rejected(self):
        with self.assertRaises(core.DataError):
            core.normalize([{'date': '2026-10-08', 'channel': '巨量千川', 'spend': 1}])

    def test_missing_required_cells_are_not_zero_filled(self):
        for field in ['date', 'channel', 'spend', 'revenue']:
            for missing in [None, '', '  ']:
                with self.subTest(field=field, missing=missing), self.assertRaises(core.DataError):
                    row = record()
                    row[field] = missing
                    core.normalize([row])

    def test_missing_optional_metrics_remain_unknown(self):
        row = core.normalize([record()])[0]
        self.assertIsNone(row['orders'])
        self.assertIsNone(row['clicks'])
        self.assertIsNone(row['impressions'])

    def test_zero_is_distinct_from_missing(self):
        row = core.normalize([record(spend=0, revenue=0, orders=0)])[0]
        self.assertEqual(row['spend'], 0)
        self.assertEqual(row['orders'], 0)
        self.assertIsNone(row['clicks'])

    def test_nonfinite_negative_and_text_numbers_rejected(self):
        for value in ['abc', 'NaN', 'Infinity', '-Infinity', -1, float('nan')]:
            with self.subTest(value=value), self.assertRaises(core.DataError):
                core.normalize([record(spend=value)])

    def test_currency_and_thousands_separator(self):
        row = core.normalize([record(spend='￥1,234.50', revenue='¥2,000')])[0]
        self.assertEqual(row['spend'], 1234.5)
        self.assertEqual(row['revenue'], 2000)

    def test_fractional_event_counts_rejected(self):
        for metric in ['orders', 'clicks', 'impressions']:
            with self.subTest(metric=metric), self.assertRaises(core.DataError):
                core.normalize([record(**{metric: 1.2})])

    def test_normalized_duplicate_records_rejected(self):
        with self.assertRaises(core.DataError):
            core.normalize([record(spend='100.00'), record(spend=100)])

    def test_same_grain_different_values_are_preserved_for_review(self):
        # Independent records can share a day/channel/product; no invented aggregation.
        rows = core.normalize([record(spend=100), record(spend=101)])
        self.assertEqual(len(rows), 2)

    def test_ambiguous_metric_aliases_rejected(self):
        with self.assertRaises(core.DataError):
            core.normalize([dict(record(), cost=5)])

    def test_case_and_space_colliding_headers_rejected(self):
        row = dict(record(), **{' SPEND ': 999})
        with self.assertRaises(core.DataError):
            core.normalize([row])

    def test_invalid_calendar_date_rejected(self):
        for day in ['2026-02-29', '2026-13-01', 'not-a-date']:
            with self.subTest(day=day), self.assertRaises(core.DataError):
                core.normalize([record(day=day)])

    def test_valid_leap_and_slash_dates(self):
        rows = core.normalize([record(day='2024/02/29')])
        self.assertEqual(rows[0]['date'], '2024-02-29')

    def test_junk_after_date_is_not_silently_discarded(self):
        with self.assertRaises(core.DataError):
            core.normalize([record(day='2026-10-08TYPO')])

    def test_finite_cells_cannot_produce_nonfinite_totals(self):
        rows = [record('2026-10-07', 'A', spend=1e308, revenue=1e308),
                record('2026-10-08', 'B', spend=1e308, revenue=1e308)]
        with self.assertRaises(core.DataError):
            core.Dataset(core.normalize(rows)).summary()

    def test_empty_input_rejected(self):
        with self.assertRaises(core.DataError):
            core.normalize([])


class UploadTests(unittest.TestCase):
    HEADER = '日期,渠道,商品,消耗,归因成交金额,订单数\n'

    def test_chinese_utf8_bom_csv(self):
        raw = (self.HEADER + '2026-10-08,巨量千川,酸酶水,100,200,2\n').encode('utf-8-sig')
        rows = core.parse_upload(raw, '日报.csv')
        self.assertEqual(rows[0]['product'], '酸酶水')
        self.assertEqual(rows[0]['orders'], 2)

    def test_chinese_gb18030_csv(self):
        raw = (self.HEADER + '2026-10-08,小红书聚光,白棉片,10,25,1\n').encode('gb18030')
        self.assertEqual(core.parse_upload(raw, '日报.CSV')[0]['channel'], '小红书聚光')

    def test_csv_duplicate_headers_rejected(self):
        raw = b'date,channel,spend,revenue,revenue\n2026-10-08,A,1,2,3\n'
        with self.assertRaises(core.DataError):
            core.parse_upload(raw, 'bad.csv')

    def test_csv_empty_header_rejected(self):
        raw = b'date,channel,spend,revenue,\n2026-10-08,A,1,2,x\n'
        with self.assertRaises(core.DataError):
            core.parse_upload(raw, 'bad.csv')

    def test_csv_extra_cells_are_not_silently_lost(self):
        raw = b'date,channel,spend,revenue\n2026-10-08,A,1,2,unexpected\n'
        with self.assertRaises(core.DataError):
            core.parse_upload(raw, 'bad.csv')

    def test_csv_truncated_required_cell_rejected(self):
        raw = b'date,channel,spend,revenue\n2026-10-08,A,1\n'
        with self.assertRaises(core.DataError):
            core.parse_upload(raw, 'bad.csv')

    def test_xlsx_dates_and_blank_lines(self):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['日期', '渠道', '商品', '消耗', '归因成交金额', '点击数'])
        ws.append([datetime(2026, 10, 8), '巨量千川', '酸酶水', 100, 200, None])
        ws.append([None] * 6)
        buf = io.BytesIO()
        wb.save(buf)
        rows = core.parse_upload(buf.getvalue(), '日报.xlsx')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['date'], '2026-10-08')
        self.assertIsNone(rows[0]['clicks'])

    def test_xlsx_formula_without_cached_value_rejected(self):
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active.append(['date', 'channel', 'spend', 'revenue'])
        wb.active.append(['2026-10-08', 'A', 100, '=100*2'])
        buf = io.BytesIO()
        wb.save(buf)
        with self.assertRaises(core.DataError):
            core.parse_upload(buf.getvalue(), 'formula.xlsx')

    def test_invalid_xlsx_is_controlled_error(self):
        with self.assertRaises(core.DataError):
            core.parse_upload(b'not a zip archive', 'bad.xlsx')

    def test_old_xls_rejected(self):
        with self.assertRaises(core.DataError):
            core.parse_upload(b'', 'old.xls')


class QueryBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.ds = dataset([
            record('2026-10-06', '甲渠道', '酸酶水', 100, 100, clicks=100, orders=1),
            record('2026-10-07', '乙渠道', '白棉片', 300, 50, clicks=50, orders=1),
            record('2026-10-08', '丙渠道', '酸酶水', 50, 500, clicks=10, orders=2),
        ])

    def test_explicit_date_filter_and_product_are_parameterized(self):
        result = self.ds.ask('2026-10-06 到 2026-10-07 酸酶水的成交金额')
        self.assertEqual(result['evidence']['matchedRows'], 1)
        self.assertEqual(result['evidence']['parameters'], ['酸酶水', '2026-10-06', '2026-10-07'])
        self.assertNotIn('酸酶水', result['sql'])
        self.assertNotIn('2026-10-06', result['sql'])
        self.assertEqual(result['table'][0]['revenue'], 100)

    def test_quote_in_real_product_name_is_safe_parameter(self):
        ds = dataset([record(product="O'Reilly")])
        result = ds.ask("O'Reilly 的成交金额")
        self.assertNotIn("O'Reilly", result['sql'])
        self.assertIn("O'Reilly", result['evidence']['parameters'])
        self.assertEqual(result['evidence']['matchedRows'], 1)

    def test_non_sql_business_question_stays_readonly(self):
        result = self.ds.ask('SELECT * FROM facts; DROP TABLE facts')
        self.assertEqual(result['table'], [])
        self.assertEqual(self.ds.summary()['rows'], 3)

    def test_product_grouping(self):
        result = self.ds.ask('各商品成交金额')
        self.assertEqual({r['product']: r['revenue'] for r in result['table']}, {'酸酶水': 600, '白棉片': 50})

    def test_daily_grouping_is_chronological(self):
        result = self.ds.ask('每日成交趋势')
        self.assertEqual([r['date'] for r in result['table']], ['2026-10-06', '2026-10-07', '2026-10-08'])

    def test_recent_days_anchor_on_dataset_latest_date(self):
        result = self.ds.ask('最近2天每日消耗')
        self.assertEqual(result['evidence']['matchedRows'], 2)
        self.assertEqual(result['evidence']['filters']['dateRange'], ['2026-10-07', '2026-10-08'])

    def test_no_match_does_not_report_zero(self):
        result = self.ds.ask('2026-01-01 的成交金额')
        self.assertEqual(result['table'], [])
        self.assertIn('没有匹配', result['answer'])

    def test_invalid_question_date_rejected(self):
        with self.assertRaises(core.DataError):
            self.ds.ask('2026-02-30 的成交金额')

    def test_roas_rank_respects_ratio(self):
        result = self.ds.ask('各渠道 ROAS 排名')
        self.assertEqual([r['channel'] for r in result['table']], ['丙渠道', '甲渠道', '乙渠道'])

    def test_short_latin_channel_does_not_match_inside_metric_name(self):
        ds = dataset([record(channel='A'), record(channel='B', revenue=300)])
        result = ds.ask('各渠道 ROAS 排名')
        self.assertEqual(result['evidence']['matchedRows'], 2)
        self.assertNotIn('channel', result['evidence']['filters'])

    def test_full_product_name_does_not_include_its_shorter_prefix(self):
        ds = dataset([record(product='酸酶水', revenue=200), record(product='酸酶水精华', revenue=300)])
        result = ds.ask('酸酶水精华的成交金额')
        self.assertEqual(result['evidence']['matchedRows'], 1)
        self.assertEqual(result['evidence']['parameters'], ['酸酶水精华'])

    def test_spend_rank_respects_asked_metric(self):
        result = self.ds.ask('各渠道消耗排名')
        self.assertEqual([r['channel'] for r in result['table']], ['乙渠道', '甲渠道', '丙渠道'])

    def test_click_rank_respects_asked_metric(self):
        result = self.ds.ask('各渠道点击数排名')
        self.assertEqual([r['channel'] for r in result['table']], ['甲渠道', '乙渠道', '丙渠道'])

    def test_partially_missing_metric_is_unknown_in_table(self):
        ds = dataset([record('2026-10-07', clicks=10), record('2026-10-08', clicks=None)])
        result = ds.ask('各渠道点击数')
        self.assertIsNone(result['table'][0]['clicks'])
        self.assertIsNone(ds.summary()['kpis']['clicks'])

    def test_missing_requested_metric_is_explained(self):
        ds = dataset([record()])
        result = ds.ask('各渠道订单数')
        self.assertTrue(any(s in result['answer'] for s in ['缺失', '未知', '无法', '未提供']), result['answer'])

    def test_unknown_named_product_never_becomes_full_dataset_query(self):
        result = self.ds.ask('面霜的成交金额')
        self.assertEqual(result['table'], [])
        self.assertEqual(result['sql'], '')
        self.assertIn('未识别', result['answer'])

    def test_roi_requires_business_definition_even_without_spaces(self):
        for question in ['各渠道 ROI 排名', '各渠道ROI排名']:
            with self.subTest(question=question):
                result = self.ds.ask(question)
                self.assertEqual(result['table'], [])
                self.assertEqual(result['sql'], '')
                self.assertIn('定义', result['answer'])
                self.assertIn('ROAS', result['answer'])

    def test_unsupported_relative_dates_do_not_silently_query_all_rows(self):
        for question in ['昨天的成交金额', '上周各渠道消耗', '本月成交趋势']:
            with self.subTest(question=question):
                result = self.ds.ask(question)
                self.assertEqual(result['table'], [])
                self.assertEqual(result['sql'], '')
                self.assertIn('日期', result['answer'])

    def test_zero_spend_has_no_roas(self):
        result = dataset([record(spend=0, revenue=10)]).ask('各渠道ROAS')
        self.assertIsNone(result['table'][0]['roas'])


class BudgetDecisionTests(unittest.TestCase):
    def setUp(self):
        self.ds = dataset([
            record('2026-10-07', 'A', spend=100, revenue=100),
            record('2026-10-08', 'A', spend=120, revenue=400),
            record('2026-10-07', 'B', spend=120, revenue=300),
            record('2026-10-08', 'B', spend=100, revenue=200),
            record('2026-10-08', 'C', spend=70, revenue=0),
        ])

    def test_exact_cents_conservation_all_objectives(self):
        for goal in ['balanced', 'revenue', 'efficiency']:
            with self.subTest(goal=goal):
                result = self.ds.optimize(1234.57, objective=goal)
                allocated = sum(Decimal(str(r['proposed'])) for r in result['allocations'])
                self.assertEqual(allocated, Decimal('1234.57'))

    def test_bounds_apply_to_budget_scaled_baseline(self):
        budget = 1000.01
        for change in [0, .2, .5]:
            with self.subTest(change=change):
                result = self.ds.optimize(budget, max_change=change)
                hist = {r['channel']: r['spend'] for r in self.ds.summary()['channels']}
                for row in result['allocations']:
                    reference = budget * hist[row['channel']] / sum(hist.values())
                    # One cent is the explicitly documented currency rounding allowance.
                    self.assertGreaterEqual(row['proposed'] + .0100001, reference * (1-change))
                    self.assertLessEqual(row['proposed'] - .0100001, reference * (1+change))

    def test_max_change_zero_preserves_reported_baseline(self):
        result = self.ds.optimize(1000, max_change=0)
        self.assertTrue(all(abs(r['delta']) <= .01 for r in result['allocations']))

    def test_zero_income_is_not_division_error_or_fake_lift(self):
        ds = dataset([record(channel='A', spend=100, revenue=0), record(channel='B', spend=200, revenue=0)])
        result = ds.optimize(1000)
        self.assertEqual(result['estimatedRevenue'], 0)
        self.assertEqual(result['baselineRevenue'], 0)
        self.assertIsNone(result['estimatedLift'])
        self.assertEqual(sum(Decimal(str(r['proposed'])) for r in result['allocations']), Decimal('1000'))

    def test_all_zero_spend_requires_more_data(self):
        ds = dataset([record(spend=0, revenue=100)])
        with self.assertRaises(core.DataError):
            ds.optimize(1000)

    def test_zero_spend_channel_is_excluded_and_disclosed(self):
        ds = dataset([record(channel='A'), record(channel='B', spend=0)])
        result = ds.optimize(1000)
        self.assertEqual([r['channel'] for r in result['allocations']], ['A'])
        self.assertTrue(any('零消耗' in x for x in result['assumptions']))

    def test_invalid_budget_and_change_ranges(self):
        for value in [0, -1, float('nan'), float('inf'), 'abc', 1e9 + 1]:
            with self.subTest(budget=value), self.assertRaises(core.DataError):
                self.ds.optimize(value)
        for value in [-.01, .51, float('nan'), float('inf'), 'abc']:
            with self.subTest(change=value), self.assertRaises(core.DataError):
                self.ds.optimize(1000, max_change=value)

    def test_unknown_objective_is_rejected(self):
        with self.assertRaises(core.DataError):
            self.ds.optimize(1000, objective='magic')

    def test_decision_does_not_mutate_imported_data(self):
        before = [dict(r) for r in self.ds.rows]
        self.ds.optimize(1000)
        self.assertEqual(self.ds.rows, before)

    def test_direct_dataset_with_missing_history_has_controlled_error(self):
        # Future adapters can construct Dataset without normalize. Confirming
        # a contract must not convert a missing financial observation to zero.
        for field in ['spend', 'revenue']:
            for missing in [None, 'absent_key']:
                rows = [dict(self.ds.rows[0]), dict(self.ds.rows[1])]
                if missing == 'absent_key':
                    rows[1].pop(field)
                else:
                    rows[1][field] = None
                ds = core.Dataset(rows)  # synthetic, confirmed demo contract
                with self.subTest(field=field, missing=missing), self.assertRaisesRegex(core.DataError, '缺失'):
                    ds.optimize(1000)
                self.assertEqual(ds.rows, rows)

    def test_direct_dataset_rejects_invalid_financial_observations(self):
        for field in ['spend', 'revenue']:
            for value in [float('nan'), float('inf'), -float('inf'), -1, True, '200', 1e16, 10**400, 1e-300]:
                row = dict(self.ds.rows[0], **{field: value})
                ds = core.Dataset([row])
                with self.subTest(field=field, value=value), self.assertRaisesRegex(core.DataError, '非负有限数字'):
                    ds.optimize(1000)

    def test_missing_revenue_on_zero_spend_row_is_not_silently_excluded(self):
        rows = [dict(self.ds.rows[0]), dict(self.ds.rows[0], channel='B', spend=0, revenue=None)]
        with self.assertRaisesRegex(core.DataError, '缺失'):
            core.Dataset(rows).optimize(1000)

    def test_financial_eligibility_is_checked_on_selected_scope(self):
        rows = [dict(self.ds.rows[0]), dict(self.ds.rows[0], channel='B', revenue=None)]
        ds = core.Dataset(rows)
        with self.assertRaises(core.DataError):
            ds.optimize(1000)
        result = ds.filtered({'channel': 'A'}).optimize(1000)
        self.assertEqual(len(result['allocations']), 1)
        self.assertEqual(result['allocations'][0]['channel'], 'A')
        self.assertEqual(result['allocations'][0]['proposed'], 1000)
        self.assertIsNone(ds.rows[1]['revenue'])

    def test_optional_missing_metrics_do_not_block_complete_financial_history(self):
        # Clicks/orders/exposures are not inputs to this explicit log scenario.
        ds = core.Dataset([dict(self.ds.rows[0], orders=None, clicks=None, impressions=None)])
        result = ds.optimize(1000)
        self.assertEqual(result['allocations'][0]['proposed'], 1000)
        self.assertIsNone(ds.rows[0]['impressions'])

    def test_default_synthetic_demo_remains_eligible_and_conserves_budget(self):
        ds = core.Dataset()
        result = ds.optimize(1000.01)
        self.assertEqual(result['evidence']['source'], 'demo')
        self.assertEqual(result['evidence']['rows'], len(ds.rows))
        self.assertEqual(sum(Decimal(str(r['proposed'])) for r in result['allocations']), Decimal('1000.01'))
        self.assertTrue(all(r['estimatedRevenue'] >= 0 for r in result['allocations']))
        self.assertIn('非强化学习', result['method'])


if __name__ == '__main__':
    unittest.main()
