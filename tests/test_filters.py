"""Independent scope checks: filters must never widen or mislabel report data.

Fixtures are synthetic. No HTTP, model calls, UI or enterprise data are used.
"""
import copy
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import core


SYNTHETIC_CONTRACT = dict(currency='CNY', amountUnit='yuan', attributionWindow='测试合成数据统一7日窗口',
                          revenueBasis='platform_attributed', confirmed=True, comparable=True)


def scoped_fixture(confirmed=True):
    # Missing clicks are only in the older white-pad row, and missing orders
    # only in the newer white-pad row, so filtering changes metric eligibility.
    raw = [
        dict(date='2026-10-01', channel='甲渠道', product='酸酶水', spend=10, revenue=30, orders=1, clicks=5, impressions=50),
        dict(date='2026-10-01', channel='甲渠道', product='白棉片', spend=20, revenue=20, orders=2, clicks=None, impressions=100),
        dict(date='2026-10-02', channel='甲渠道', product='酸酶水', spend=30, revenue=90, orders=3, clicks=15, impressions=150),
        dict(date='2026-10-02', channel='乙渠道', product='酸酶水', spend=40, revenue=80, orders=4, clicks=20, impressions=200),
        dict(date='2026-10-03', channel='乙渠道', product='白棉片', spend=50, revenue=100, orders=None, clicks=25, impressions=250),
        dict(date='2026-10-04', channel='乙渠道', product='修护精华', spend=60, revenue=240, orders=6, clicks=30, impressions=300),
    ]
    data = core.Dataset(core.normalize(raw), source='imported', filename='筛选独立合成.csv')
    return data.with_contract(SYNTHETIC_CONTRACT) if confirmed else data


class FilterIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.data = scoped_fixture()

    def test_no_filter_matches_original_summary(self):
        for value in [None, {}, {'start': '', 'end': '', 'channel': '', 'product': ''}]:
            with self.subTest(value=value):
                self.assertEqual(self.data.filtered(value).summary(), self.data.summary())

    def test_null_and_whitespace_values_are_omitted(self):
        self.assertEqual(self.data.filtered({'start': None, 'channel': '   '}).summary(), self.data.summary())

    def test_date_range_is_inclusive(self):
        result = self.data.filtered({'start': '2026-10-02', 'end': '2026-10-03'}).summary()
        self.assertEqual(result['rows'], 3)
        self.assertEqual(result['kpis']['spend'], 120)
        self.assertEqual(result['kpis']['revenue'], 270)
        self.assertEqual(result['dateRange'], ['2026-10-02', '2026-10-03'])

    def test_start_only_and_end_only(self):
        self.assertEqual(self.data.filtered({'start': '2026-10-03'}).summary()['kpis']['spend'], 110)
        self.assertEqual(self.data.filtered({'end': '2026-10-01'}).summary()['kpis']['spend'], 30)

    def test_channel_and_product_require_exact_values(self):
        self.assertEqual(self.data.filtered({'channel': '甲渠道'}).summary()['kpis']['spend'], 60)
        self.assertEqual(self.data.filtered({'product': '酸酶水'}).summary()['kpis']['revenue'], 200)
        for filters in [{'channel': '甲'}, {'product': '酸酶'}]:
            with self.subTest(filters=filters), self.assertRaises(core.DataError):
                self.data.filtered(filters)

    def test_combined_filters_intersect(self):
        filters = {'start': '2026-10-02', 'end': '2026-10-02', 'channel': '甲渠道', 'product': '酸酶水'}
        result = self.data.filtered(filters).summary()
        self.assertEqual(result['rows'], 1)
        self.assertEqual(result['kpis'], dict(spend=30, revenue=90, orders=3, clicks=15, impressions=150, roas=3))
        self.assertEqual(result['filters'], filters)

    def test_root_identity_and_source_are_preserved(self):
        child = self.data.filtered({'channel': '乙渠道'})
        self.assertEqual(child.dataset_id, self.data.dataset_id)
        self.assertEqual(child.source, 'imported')
        self.assertEqual(child.filename, '筛选独立合成.csv')
        self.assertEqual(child.evidence()['rows'], 3)
        self.assertEqual(child.evidence()['scope'], {'channel': '乙渠道'})

    def test_filter_and_queries_do_not_mutate_root(self):
        before = copy.deepcopy(self.data.rows)
        before_summary = copy.deepcopy(self.data.summary())
        child = self.data.filtered({'product': '酸酶水'})
        child.ask('各渠道成交金额')
        child.optimize(1000.01)
        self.assertEqual(self.data.rows, before)
        self.assertEqual(self.data.summary(), before_summary)

    def test_invalid_date_format_and_calendar_rejected(self):
        for value in ['2026-02-30', '2026-13-01', '2026-2-01', '2026/10/01', '2026-10-01TYPO']:
            for key in ['start', 'end']:
                with self.subTest(value=value, key=key), self.assertRaises(core.DataError):
                    self.data.filtered({key: value})

    def test_reversed_date_range_rejected(self):
        with self.assertRaises(core.DataError):
            self.data.filtered({'start': '2026-10-03', 'end': '2026-10-01'})

    def test_unknown_entities_rejected_even_if_date_range_empty(self):
        for key in ['channel', 'product']:
            with self.subTest(key=key), self.assertRaises(core.DataError):
                self.data.filtered({'start': '2099-01-01', key: '不存在'})

    def test_unknown_filter_key_rejected(self):
        for filters in [{'channels': '甲渠道'}, {'start': '', 'currency': ''}]:
            with self.subTest(filters=filters), self.assertRaises(core.DataError):
                self.data.filtered(filters)

    def test_filter_container_and_values_have_controlled_errors(self):
        for value in [[], '甲渠道', 47, False]:
            with self.subTest(value=value), self.assertRaises(core.DataError):
                self.data.filtered(value)
        for value in [[], {}, 47, True]:
            for key in ['start', 'channel']:
                with self.subTest(value=value, key=key), self.assertRaises(core.DataError):
                    self.data.filtered({key: value})

    def test_legitimate_empty_scope_has_zero_money_and_unknown_metrics(self):
        result = self.data.filtered({'start': '2099-01-01'}).summary()
        self.assertEqual(result['rows'], 0)
        self.assertEqual(result['dateRange'], [])
        self.assertEqual(result['kpis']['spend'], 0)
        self.assertEqual(result['kpis']['revenue'], 0)
        for key in ['orders', 'clicks', 'impressions', 'roas']:
            self.assertIsNone(result['kpis'][key])
        for key in ['channels', 'products', 'daily']:
            self.assertEqual(result[key], [])
        self.assertEqual(result['datasetId'], self.data.dataset_id)

    def test_empty_combination_of_known_entities_is_not_unknown_entity(self):
        result = self.data.filtered({'channel': '甲渠道', 'product': '修护精华'}).summary()
        self.assertEqual(result['rows'], 0)
        self.assertEqual(result['filters'], {'channel': '甲渠道', 'product': '修护精华'})

    def test_missing_metric_eligibility_uses_only_selected_rows(self):
        self.assertIsNone(self.data.summary()['kpis']['clicks'])
        self.assertIsNone(self.data.summary()['kpis']['orders'])
        selected = self.data.filtered({'product': '酸酶水'}).summary()
        self.assertEqual(selected['kpis']['clicks'], 40)
        self.assertEqual(selected['kpis']['orders'], 8)
        self.assertEqual(selected['quality']['missing']['orders'], 0)

    def test_channel_product_and_daily_totals_match_selected_kpis(self):
        selected = self.data.filtered({'start': '2026-10-02', 'end': '2026-10-03'}).summary()
        for dimension in ['channels', 'products', 'daily']:
            with self.subTest(dimension=dimension):
                for metric in ['spend', 'revenue', 'impressions']:
                    self.assertEqual(sum(r[metric] for r in selected[dimension]), selected['kpis'][metric])

    def test_question_uses_scope_and_exposes_evidence(self):
        child = self.data.filtered({'channel': '甲渠道'})
        result = child.ask('各渠道消耗排名')
        self.assertEqual([r['channel'] for r in result['table']], ['甲渠道'])
        self.assertEqual(result['table'][0]['spend'], 60)
        self.assertEqual(result['evidence']['matchedRows'], 3)
        self.assertEqual(result['evidence']['rows'], 3)
        self.assertEqual(result['evidence']['scope'], {'channel': '甲渠道'})
        self.assertEqual(result['evidence']['datasetId'], self.data.dataset_id)

    def test_question_cannot_widen_scope_to_another_known_channel(self):
        result = self.data.filtered({'channel': '甲渠道'}).ask('乙渠道的消耗')
        self.assertEqual(result['table'], [])
        self.assertEqual(result['evidence']['matchedRows'], 0)
        self.assertIn('没有匹配', result['answer'])
        self.assertIn('当前全局筛选范围内', result['answer'])

    def test_scoped_generic_question_does_not_claim_unfiltered_dataset(self):
        filters = {'channel': '甲渠道', 'start': '2026-10-02', 'end': '2026-10-02'}
        result = self.data.filtered(filters).ask('各渠道CTR排名')
        self.assertEqual(result['evidence']['matchedRows'], 1)
        self.assertEqual(result['evidence']['scope'], filters)
        self.assertEqual(result['evidence']['filters'], {})
        self.assertIn('当前全局筛选范围内', result['answer'])
        self.assertNotIn('当前数据集全部记录', result['answer'])

    def test_global_and_question_filters_are_disclosed_independently(self):
        filters = {'channel': '甲渠道', 'start': '2026-10-02', 'end': '2026-10-03'}
        result = self.data.filtered(filters).ask('酸酶水 2026-10-02 成交金额')
        self.assertEqual(result['evidence']['scope'], filters)
        self.assertEqual(result['evidence']['filters'], {'product': ['酸酶水'], 'dateRange': ['2026-10-02', '2026-10-02']})
        self.assertEqual(result['evidence']['matchedRows'], 1)
        self.assertEqual(result['table'][0]['revenue'], 90)
        self.assertIn('当前全局筛选范围内', result['answer'])
        self.assertIn('进一步按问题中的筛选条件', result['answer'])
        self.assertNotIn('当前数据集全部记录', result['answer'])

    def test_root_question_filter_does_not_claim_all_records(self):
        result = self.data.ask('酸酶水成交金额')
        self.assertEqual(result['evidence']['scope'], {})
        self.assertEqual(result['evidence']['filters'], {'product': ['酸酶水']})
        self.assertEqual(result['evidence']['matchedRows'], 3)
        self.assertIn('由问题中的筛选条件限定', result['answer'])
        self.assertNotIn('当前数据集全部记录', result['answer'])

    def test_unfiltered_question_correctly_names_all_rows(self):
        result = self.data.ask('各渠道成交金额')
        self.assertEqual(result['evidence']['scope'], {})
        self.assertEqual(result['evidence']['filters'], {})
        self.assertEqual(result['evidence']['matchedRows'], 6)
        self.assertIn('查询范围为当前数据集全部记录', result['answer'])

    def test_question_date_filter_intersects_view_dates(self):
        result = self.data.filtered({'start': '2026-10-02', 'end': '2026-10-03'}).ask('2026-10-01 到 2026-10-02 每日消耗趋势')
        self.assertEqual([r['date'] for r in result['table']], ['2026-10-02'])
        self.assertEqual(result['table'][0]['spend'], 70)
        self.assertEqual(result['evidence']['matchedRows'], 2)

    def test_recent_days_anchor_to_selected_data_latest_date(self):
        result = self.data.filtered({'channel': '甲渠道'}).ask('最近1天每日消耗趋势')
        self.assertEqual([r['date'] for r in result['table']], ['2026-10-02'])
        self.assertEqual(result['table'][0]['spend'], 30)

    def test_empty_scope_question_does_not_call_max_on_empty(self):
        result = self.data.filtered({'start': '2099-01-01'}).ask('最近7天每日消耗趋势')
        self.assertEqual(result['table'], [])
        self.assertIn('没有匹配', result['answer'])
        self.assertEqual(result['evidence']['rows'], 0)

    def test_optimization_uses_selected_history_and_period(self):
        child = self.data.filtered({'start': '2026-10-02', 'end': '2026-10-03'})
        result = child.optimize(1000.01, max_change=0)
        self.assertEqual(result['currentBudget'], 120)
        self.assertEqual(result['period'], ['2026-10-02', '2026-10-03'])
        self.assertEqual(result['evidence']['rows'], 3)
        self.assertEqual(result['evidence']['scope'], {'start': '2026-10-02', 'end': '2026-10-03'})
        self.assertEqual(sum(Decimal(str(r['proposed'])) for r in result['allocations']), Decimal('1000.01'))
        allocations = {r['channel']: r for r in result['allocations']}
        self.assertEqual(allocations['甲渠道']['referenceShare'], 0.25)
        self.assertEqual(allocations['乙渠道']['referenceShare'], 0.75)

    def test_single_channel_scope_cannot_allocate_to_excluded_channel(self):
        result = self.data.filtered({'channel': '甲渠道'}).optimize(1000.01)
        self.assertEqual(len(result['allocations']), 1)
        self.assertEqual(result['allocations'][0]['channel'], '甲渠道')
        self.assertEqual(result['allocations'][0]['proposed'], 1000.01)

    def test_empty_scope_optimization_has_controlled_error(self):
        with self.assertRaises(core.DataError):
            self.data.filtered({'start': '2099-01-01'}).optimize(1000)

    def test_nested_date_filters_preserve_the_actual_intersection_scope(self):
        child = self.data.filtered({'start': '2026-10-03', 'end': '2026-10-04'})
        result = child.filtered({'start': '2026-10-01', 'end': '2026-10-03'}).summary()
        self.assertEqual(result['filters'], {'start': '2026-10-03', 'end': '2026-10-03'})
        self.assertEqual(result['rows'], 1)
        self.assertEqual(result['kpis']['spend'], 50)

    def test_nested_entity_switch_is_rejected_instead_of_mislabelled(self):
        with self.assertRaises(core.DataError):
            self.data.filtered({'channel': '甲渠道'}).filtered({'channel': '乙渠道'})

    def test_reported_observed_daily_roas_cv_is_distinct_from_small_sample_penalty(self):
        result = self.data.optimize(1000)
        allocations = {r['channel']: r for r in result['allocations']}
        self.assertEqual(allocations['甲渠道']['dailyRoasCV'], .2857)
        self.assertEqual(allocations['乙渠道']['dailyRoasCV'], .3536)
        one_day = self.data.filtered({'end': '2026-10-01'}).optimize(1000)['allocations'][0]
        self.assertEqual(one_day['dailyRoasCV'], 0)
        self.assertGreater(one_day['stabilityPenaltyCV'], one_day['dailyRoasCV'])


class DataContractTests(unittest.TestCase):
    def test_import_defaults_to_unknown_unconfirmed_contract(self):
        data = scoped_fixture(confirmed=False)
        contract = data.summary()['contract']
        self.assertIs(contract['confirmed'], False)
        self.assertIs(contract['comparable'], False)
        self.assertEqual(contract['currency'], 'UNKNOWN')
        self.assertEqual(contract['amountUnit'], 'UNKNOWN')
        self.assertTrue(any('尚未确认' in w for w in data.summary()['quality']['warnings']))
        with self.assertRaises(core.DataError):
            data.optimize(1000)

    def test_demo_contract_is_explicitly_synthetic(self):
        contract = core.Dataset().summary()['contract']
        self.assertIs(contract['confirmed'], True)
        self.assertIs(contract['comparable'], True)
        self.assertIn('合成', contract['attributionWindow'])

    def test_confirmation_preserves_rows_identity_and_root_state(self):
        raw = scoped_fixture(confirmed=False)
        before = copy.deepcopy(raw.summary())
        confirmed = raw.with_contract(SYNTHETIC_CONTRACT)
        self.assertEqual(confirmed.rows, raw.rows)
        self.assertEqual(confirmed.dataset_id, raw.dataset_id)
        self.assertEqual(confirmed.source, raw.source)
        self.assertEqual(confirmed.filename, raw.filename)
        self.assertIs(confirmed.summary()['contract']['confirmed'], True)
        self.assertIn('confirmedAt', confirmed.summary()['contract'])
        self.assertEqual(raw.summary(), before)
        self.assertIsInstance(confirmed.optimize(1000)['allocations'], list)

    def test_filtered_view_preserves_confirmed_contract(self):
        confirmed = scoped_fixture()
        child = confirmed.filtered({'channel': '甲渠道'})
        self.assertEqual(child.summary()['contract'], confirmed.summary()['contract'])
        self.assertEqual(child.ask('各渠道消耗')['evidence']['contract'], confirmed.summary()['contract'])
        self.assertEqual(child.optimize(1000)['evidence']['contract'], confirmed.summary()['contract'])

    def test_reconfirming_filtered_view_does_not_erase_scope_or_known_entities(self):
        child = scoped_fixture().filtered({'channel': '甲渠道'})
        updated = child.with_contract(SYNTHETIC_CONTRACT)
        self.assertEqual(updated.evidence()['scope'], {'channel': '甲渠道'})
        self.assertEqual(updated.known_entities, child.known_entities)
        self.assertEqual(updated.ask('乙渠道的消耗')['table'], [])

    def test_confirmed_but_noncomparable_contract_still_blocks_optimization(self):
        data = scoped_fixture(confirmed=False).with_contract(dict(SYNTHETIC_CONTRACT, comparable=False))
        self.assertIs(data.summary()['contract']['confirmed'], True)
        self.assertIs(data.summary()['contract']['comparable'], False)
        with self.assertRaises(core.DataError):
            data.optimize(1000)

    def test_fresh_dataset_does_not_inherit_confirmation_from_same_content(self):
        confirmed = scoped_fixture()
        fresh = core.Dataset(copy.deepcopy(confirmed.rows), 'imported', '重新导入合成.csv')
        self.assertEqual(fresh.dataset_id, confirmed.dataset_id)
        self.assertIs(fresh.summary()['contract']['confirmed'], False)
        with self.assertRaises(core.DataError):
            fresh.optimize(1000)

    def test_invalid_contract_payloads_are_controlled_errors(self):
        invalid = [None, [], {}, dict(SYNTHETIC_CONTRACT, currency='USD'),
                   dict(SYNTHETIC_CONTRACT, amountUnit='fen'), dict(SYNTHETIC_CONTRACT, revenueBasis='net_profit'),
                   dict(SYNTHETIC_CONTRACT, confirmed=False), dict(SYNTHETIC_CONTRACT, confirmed=1),
                   dict(SYNTHETIC_CONTRACT, comparable=1), dict(SYNTHETIC_CONTRACT, attributionWindow='  '),
                   dict(SYNTHETIC_CONTRACT, attributionWindow='x' * 101),
                   dict(SYNTHETIC_CONTRACT, extra='ignored?')]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(core.DataError):
                scoped_fixture(confirmed=False).with_contract(payload)

    def test_mixed_currency_unit_and_attribution_metadata_are_rejected(self):
        for column, first, second in [('currency', 'CNY', 'USD'), ('金额单位', '元', '分'), ('归因窗口', '7日', '15日')]:
            rows = [dict(date='2026-10-01', channel='甲', spend=1, revenue=2, **{column: first}),
                    dict(date='2026-10-02', channel='乙', spend=1, revenue=2, **{column: second})]
            with self.subTest(column=column), self.assertRaises(core.DataError):
                core.normalize(rows)

    def test_single_unsupported_currency_or_unit_is_rejected(self):
        for column, value in [('currency', 'USD'), ('金额单位', '分'), ('amount_unit', 'thousand_yuan')]:
            row = dict(date='2026-10-01', channel='甲', spend=1, revenue=2, **{column: value})
            with self.subTest(column=column, value=value), self.assertRaises(core.DataError):
                core.normalize([row])

    def test_uniform_cny_yuan_metadata_does_not_auto_confirm(self):
        row = dict(date='2026-10-01', channel='甲', spend=1, revenue=2, currency='CNY', amount_unit='yuan', attribution_window='7日')
        data = core.Dataset(core.normalize([row]), source='imported')
        self.assertIs(data.summary()['contract']['confirmed'], False)


class QuerySemanticRegressionTests(unittest.TestCase):
    def test_unconfirmed_import_amounts_have_no_currency_symbol_and_keep_evidence(self):
        data = scoped_fixture(confirmed=False)
        original_evidence = copy.deepcopy(data.evidence())
        result = data.ask('各渠道成交金额')
        self.assertNotIn('¥', result['answer'])
        self.assertNotIn('￥', result['answer'])
        self.assertIn('消耗 210.00', result['answer'])
        self.assertIn('归因成交 560.00', result['answer'])
        self.assertIn('金额单位尚未确认', result['answer'])
        self.assertEqual(sum(r['spend'] for r in result['table']), 210)
        self.assertEqual(result['evidence']['matchedRows'], 6)
        for key, value in original_evidence.items():
            self.assertEqual(result['evidence'][key], value)
        self.assertEqual(data.evidence(), original_evidence)

    def test_confirmed_cny_changes_currency_presentation_without_changing_query(self):
        raw = scoped_fixture(confirmed=False)
        confirmed = raw.with_contract(SYNTHETIC_CONTRACT)
        before = raw.ask('各渠道成交金额')
        after = confirmed.ask('各渠道成交金额')
        self.assertIn('消耗 ¥210.00', after['answer'])
        self.assertIn('归因成交 ¥560.00', after['answer'])
        self.assertNotIn('金额单位尚未确认', after['answer'])
        self.assertEqual(before['table'], after['table'])
        self.assertEqual(before['sql'], after['sql'])
        self.assertEqual(before['evidence']['datasetId'], after['evidence']['datasetId'])
        self.assertIs(after['evidence']['contract']['confirmed'], True)
        self.assertEqual(after['evidence']['contract']['currency'], 'CNY')

    def test_unconfirmed_filtered_question_keeps_scope_without_currency_assumption(self):
        child = scoped_fixture(confirmed=False).filtered({'channel': '甲渠道'})
        result = child.ask('各渠道消耗')
        self.assertNotIn('¥', result['answer'])
        self.assertIn('消耗 60.00', result['answer'])
        self.assertIn('金额单位尚未确认', result['answer'])
        self.assertEqual(result['evidence']['scope'], {'channel': '甲渠道'})
        self.assertEqual(result['evidence']['matchedRows'], 3)
        self.assertEqual(result['evidence']['contract']['currency'], 'UNKNOWN')

    def test_known_currency_does_not_imply_cross_channel_comparability(self):
        data = scoped_fixture(confirmed=False).with_contract(dict(SYNTHETIC_CONTRACT, comparable=False))
        result = data.ask('各渠道成交金额')
        self.assertIn('消耗 ¥210.00', result['answer'])
        self.assertIs(result['evidence']['contract']['comparable'], False)
        with self.assertRaises(core.DataError):
            data.optimize(1000)

    def test_unknown_product_without_de_is_not_full_query(self):
        result = scoped_fixture().ask('面霜成交金额')
        self.assertEqual(result['table'], [])
        self.assertEqual(result['sql'], '')
        self.assertIn('未识别', result['answer'])

    def test_known_channel_with_unknown_product_is_not_channel_total(self):
        result = scoped_fixture().ask('甲渠道面霜成交金额')
        self.assertEqual(result['table'], [])
        self.assertEqual(result['sql'], '')

    def test_lowest_query_orders_in_ascending_metric_order(self):
        result = scoped_fixture().ask('哪个渠道消耗最低')
        self.assertEqual(result['table'][0]['channel'], '甲渠道')
        self.assertEqual(result['table'][0]['spend'], 60)

    def test_ratio_metrics_are_ratios_of_sums_not_means(self):
        rows = [dict(date='2026-10-01', channel='甲', spend=10, revenue=20, clicks=10, impressions=100, orders=1),
                dict(date='2026-10-02', channel='甲', spend=90, revenue=100, clicks=10, impressions=900, orders=5),
                dict(date='2026-10-01', channel='乙', spend=30, revenue=40, clicks=3, impressions=100, orders=1)]
        data = core.Dataset(core.normalize(rows), source='imported')
        for metric, expected in [('CTR', .02), ('CVR', .3), ('CPC', 5), ('CPM', 100)]:
            with self.subTest(metric=metric):
                result = data.ask(f'各渠道{metric}从低到高排名')
                self.assertEqual(result['table'][0]['channel'], '甲')
                self.assertEqual(result['table'][0][metric.lower()], expected)

    def test_ratio_with_partial_missing_values_is_unknown_and_sorts_last(self):
        result = scoped_fixture().ask('各渠道CTR从低到高排名')
        self.assertEqual(result['table'][0]['channel'], '乙渠道')
        self.assertEqual(result['table'][0]['ctr'], .1)
        self.assertEqual(result['table'][1]['channel'], '甲渠道')
        self.assertIsNone(result['table'][1]['ctr'])

    def test_ratio_with_zero_denominator_is_undefined(self):
        rows = core.normalize([dict(date='2026-10-01', channel='甲', spend=0, revenue=0, clicks=0, impressions=0, orders=0)])
        result = core.Dataset(rows, source='imported').ask('各渠道CTR排名')
        self.assertIsNone(result['table'][0]['ctr'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
