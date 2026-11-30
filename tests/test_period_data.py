"""Independent behavioral checks for imported weekly Feishu snapshots.

Every TSV below is generated in memory from synthetic values.  These tests do
not open enterprise snapshots, contact services, invoke models or operate UI.
Run with: python3 -m unittest discover -s tests -p 'test_period_data.py' -v
"""
import csv
import hashlib
import io
import sys
import unittest
from unittest.mock import patch
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import core
import period_data
from period_data import PeriodDataset


HEADER = [
    '月份', '周期', '平台', '消耗', '环比', '加热曝光', '环比', 'CPM', '环比',
    '商品曝光人数', '环比', '成交金额', '环比', '商品曝光成本', '环比',
    '商品曝光率', '环比', '带搜ROI', '环比',
]
METADATA = dict(
    title='独立合成周报',
    url='https://synthetic.feishu.cn/docx/synthetic-weekly-snapshot',
    captured_at='2026-10-08T12:00:00+08:00',
    year=2026,
)


def line(period='1.5-1.11', channel='豆荚', spend='¥10.00', impressions='1万',
         revenue='¥20.00', month='', cpm='¥1.00', search_roi='2'):
    """Use distinct positions because the source repeats the 环比 header."""
    return [month, period, channel, spend, '3%', impressions, '4%', cpm, '5%',
            '0.1万', '6%', revenue, '7%', '¥0.01', '8%', '10%', '9%',
            search_roi, '11%']


def payload(rows, encoding='utf-8-sig'):
    out = io.StringIO(newline='')
    csv.writer(out, delimiter='\t', lineterminator='\n').writerows([HEADER, *rows])
    return out.getvalue().encode(encoding)


def synthetic_rows():
    # The large excluded subtotals are intentionally unrelated to tool totals.
    return [
        line('1.5-1.11', '豆荚', '¥12.34', '1.2万', '¥24.68', month='1月'),
        line(channel='AD', spend='0.0101万', impressions='0.5万', revenue='0.02525万'),
        line(channel='合约', spend='¥30.00', impressions='2.5万', revenue='¥0'),
        line(channel='粉条', spend='¥20.66', impressions='0.3万', revenue='¥41.32'),
        line(channel='抖音', spend='999万', impressions='999万', revenue='999万'),
        line(channel='抖快', spend='999万', impressions='999万', revenue='999万'),
        line(channel='汇总', spend='999万', impressions='999万', revenue='999万'),
        line('1.12-1.18', '豆荚', '¥40', '4万', '¥120', month='1月'),
        line('1.12-1.18', channel='AD', spend='¥50', impressions='1万', revenue=''),
        line('1.12-1.18', channel='合约', spend='¥60', impressions='6万', revenue=''),
        line('1.12-1.18', channel='粉条', spend='¥70', impressions='7万', revenue='¥140'),
        line('1.12-1.18', channel='汇总', spend='888万', impressions='888万', revenue='888万'),
    ]


def dataset(rows=None, **options):
    return PeriodDataset.from_tsv(
        payload(synthetic_rows() if rows is None else rows),
        '独立合成周报.tsv', **METADATA, **options,
    )


class PeriodParsingTests(unittest.TestCase):
    def setUp(self):
        self.data = dataset()

    def test_positional_header_and_explicit_periods_are_parsed(self):
        self.assertEqual(len(self.data.rows), 8)
        self.assertEqual({r['channel'] for r in self.data.rows}, {'豆荚', 'AD', '合约', '粉条'})
        self.assertEqual({r['product'] for r in self.data.rows}, {'酸酶水'})
        self.assertTrue(all(r['date'] is None for r in self.data.rows))
        self.assertEqual(
            {(r['period_start'], r['period_end']) for r in self.data.rows},
            {('2026-01-05', '2026-01-11'), ('2026-01-12', '2026-01-18')},
        )

    def test_decimal_wan_and_currency_conversion(self):
        rows = {r['channel']: r for r in self.data.rows[:4]}
        self.assertEqual(Decimal(str(rows['豆荚']['spend'])), Decimal('12.34'))
        self.assertEqual(Decimal(str(rows['AD']['spend'])), Decimal('101'))
        self.assertEqual(Decimal(str(rows['AD']['revenue'])), Decimal('252.5'))
        self.assertEqual(rows['豆荚']['impressions'], 12000)
        self.assertEqual(rows['合约']['impressions'], 25000)

    def test_summary_rows_are_excluded_without_double_counting(self):
        summary = self.data.summary()
        self.assertEqual(summary['rows'], 8)
        self.assertEqual(summary['kpis']['spend'], 384)
        self.assertEqual(summary['kpis']['impressions'], 225000)
        self.assertEqual(summary['provenance']['excludedSummaryRows'], 4)

    def test_period_summary_never_invents_daily_observations(self):
        summary = self.data.summary()
        self.assertEqual(summary['daily'], [])
        self.assertEqual(summary['dateRange'], ['2026-01-05', '2026-01-18'])
        series = summary['periodSeries']
        self.assertEqual(len(series), 2)
        self.assertEqual([r['spend'] for r in series], [164, 220])
        self.assertEqual([r['impressions'] for r in series], [45000, 180000])
        self.assertTrue(all(r['dateLabel'] for r in series))
        self.assertEqual([r['period_start'] for r in series], ['2026-01-05', '2026-01-12'])
        self.assertEqual([r['period_end'] for r in series], ['2026-01-11', '2026-01-18'])

    def test_contract_names_source_reported_search_and_blocks_comparability(self):
        summary = self.data.summary()
        contract = summary['contract']
        self.assertEqual(summary['source'], 'feishu_snapshot')
        self.assertEqual(contract['currency'], 'CNY')
        self.assertEqual(contract['amountUnit'], 'yuan')
        self.assertEqual(contract['revenueBasis'], 'source_reported_search')
        self.assertEqual(contract['attributionWindow'], '未确认')
        self.assertIs(contract['confirmed'], True)
        self.assertIs(contract['comparable'], False)
        self.assertIs(summary['capabilities']['daily'], False)
        self.assertIs(summary['capabilities']['optimize'], False)

    def test_missing_revenue_is_unknown_while_known_subtotal_is_separate(self):
        summary = self.data.summary()
        kpis = summary['kpis']
        self.assertIsNone(kpis['revenue'])
        self.assertEqual(kpis['knownRevenue'], 578.5)
        expected = dict(knownRows=6, totalRows=8, complete=False, ratio=0.75)
        self.assertEqual(kpis['revenueCoverage'], expected)
        self.assertEqual(kpis['coverage'], expected)
        self.assertIsNone(kpis['searchRoi'])
        self.assertIsNone(kpis['roas'])

    def test_zero_revenue_is_known_and_not_missing(self):
        selected = self.data.filtered({'channel': '合约', 'end': '2026-01-11'}).summary()['kpis']
        self.assertEqual(selected['revenue'], 0)
        self.assertEqual(selected['knownRevenue'], 0)
        self.assertEqual(selected['revenueCoverage'], dict(knownRows=1, totalRows=1, complete=True, ratio=1))
        self.assertEqual(selected['searchRoi'], 0)
        self.assertIsNone(selected['roas'])

    def test_all_missing_revenue_has_no_known_subtotal(self):
        summary = dataset([line('1.5-1.11', revenue='')]).summary()
        self.assertIsNone(summary['kpis']['revenue'])
        self.assertIsNone(summary['kpis']['knownRevenue'])
        self.assertEqual(summary['kpis']['revenueCoverage'], dict(knownRows=0, totalRows=1, complete=False, ratio=0))
        self.assertIsNone(summary['kpis']['searchRoi'])

    def test_complete_period_search_roi_uses_complete_revenue_and_spend(self):
        kpis = self.data.filtered({'end': '2026-01-11'}).summary()['kpis']
        self.assertEqual(kpis['revenue'], 318.5)
        self.assertEqual(kpis['knownRevenue'], 318.5)
        self.assertAlmostEqual(kpis['searchRoi'], 318.5 / 164, delta=0.0001)
        self.assertIsNone(kpis['roas'])

    def test_invalid_period_dates_have_controlled_errors(self):
        for period in ['not-a-period', '2.29-3.7', '13.1-13.7', '1.11-1.5', '1.5-1.12', '1.6-1.11']:
            with self.subTest(period=period), self.assertRaises(core.DataError):
                dataset([line(period)])

    def test_empty_source_period_is_rejected_without_forward_filling(self):
        with self.assertRaises(core.DataError):
            dataset([line('1.5-1.11'), line('', channel='AD')])

    def test_nonfinite_negative_and_invalid_spend_are_rejected(self):
        for spend in ['NaN', 'Infinity', '-1', '¥-2', '无效', '']:
            with self.subTest(spend=spend), self.assertRaises(core.DataError):
                dataset([line('1.5-1.11', spend=spend)])

    def test_header_mismatch_and_empty_snapshot_are_rejected(self):
        for raw in [b'', payload([]), payload([line('1.5-1.11')]).replace('加热曝光'.encode(), '错列'.encode())]:
            with self.subTest(raw=raw[:40]), self.assertRaises(core.DataError):
                PeriodDataset.from_tsv(raw, '合成.tsv', **METADATA)


class PeriodSourceMetricTests(unittest.TestCase):
    def test_any_explicit_seven_day_period_is_valid(self):
        data = dataset([line('1.6-1.12')])
        self.assertEqual(data.summary()['dateRange'], ['2026-01-06', '2026-01-12'])

    def test_single_source_values_are_preserved_separately_from_recomputed_ratios(self):
        data = dataset([line('1.5-1.11', spend='¥100', impressions='1万',
                             revenue='¥200', cpm='77', search_roi='99')])
        summary = data.summary()
        for metrics in [summary['kpis'], summary['channels'][0], summary['products'][0],
                        summary['periodSeries'][0]]:
            self.assertEqual(metrics['reportedCpm'], 77)
            self.assertEqual(metrics['cpm'], 10)
            self.assertEqual(metrics['reportedSearchRoi'], 99)
            self.assertEqual(metrics['searchRoi'], 2)
            self.assertEqual(metrics['productExposurePeople'], 1000)
            self.assertEqual(metrics['productExposureCost'], 0.01)
            self.assertEqual(metrics['productExposureRate'], 0.1)
            self.assertEqual(metrics['searchRoiBasis'], 'recomputed_from_display_totals')
            self.assertIn('展示值', metrics['searchRoiFormula'])
            self.assertIn('未确认', metrics['searchRoiFormula'])

    def test_source_metric_aliases_have_identical_values(self):
        metrics = dataset([line('1.5-1.11')]).summary()['kpis']
        for alias, original in [('exposurePeople', 'productExposurePeople'),
                                ('exposureCost', 'productExposureCost'),
                                ('exposureRate', 'productExposureRate')]:
            self.assertEqual(metrics[alias], metrics[original])

    def test_multiple_source_rows_do_not_sum_people_or_average_source_costs_and_rates(self):
        data = dataset([line('1.5-1.11', '豆荚'), line('1.5-1.11', 'AD')])
        summary = data.summary()
        for metrics in [summary['kpis'], summary['products'][0], summary['periodSeries'][0]]:
            for field in ['reportedCpm', 'productExposurePeople', 'productExposureCost',
                          'productExposureRate', 'reportedSearchRoi', 'exposurePeople',
                          'exposureCost', 'exposureRate']:
                self.assertIsNone(metrics[field], field)
        self.assertTrue(all(r['productExposurePeople'] == 1000 for r in summary['channels']))

    def test_channel_across_multiple_periods_has_no_invented_unique_people_total(self):
        data = dataset([line('1.5-1.11'), line('1.12-1.18')])
        self.assertIsNone(data.summary()['channels'][0]['productExposurePeople'])
        self.assertTrue(all(r['productExposurePeople'] == 1000 for r in data.summary()['periodSeries']))
        selected = data.filtered({'start': '2026-01-05', 'end': '2026-01-11'}).summary()
        self.assertEqual(selected['channels'][0]['productExposurePeople'], 1000)


class PeriodScopeTests(unittest.TestCase):
    def setUp(self):
        self.data = dataset()

    def test_full_period_filter_is_inclusive_and_keeps_root_identity(self):
        child = self.data.filtered({'start': '2026-01-05', 'end': '2026-01-11'})
        self.assertEqual(child.summary()['rows'], 4)
        self.assertEqual(child.summary()['kpis']['spend'], 164)
        self.assertEqual(child.dataset_id, self.data.dataset_id)
        self.assertEqual(self.data.summary()['rows'], 8)

    def test_a_wider_range_can_contain_complete_periods(self):
        child = self.data.filtered({'start': '2026-01-01', 'end': '2026-01-31'})
        self.assertEqual(child.summary()['kpis']['spend'], 384)

    def test_any_partially_intersecting_period_is_rejected(self):
        for filters in [
            {'start': '2026-01-06'}, {'end': '2026-01-17'},
            {'start': '2026-01-05', 'end': '2026-01-12'},
            {'start': '2026-01-07', 'end': '2026-01-08'},
        ]:
            with self.subTest(filters=filters), self.assertRaises(core.DataError):
                self.data.filtered(filters)

    def test_nonintersecting_range_can_be_empty(self):
        summary = self.data.filtered({'start': '2099-01-01'}).summary()
        self.assertEqual(summary['rows'], 0)
        self.assertEqual(summary['periodSeries'], [])
        self.assertEqual(summary['daily'], [])

    def test_unknown_channel_product_and_filter_key_are_rejected(self):
        for filters in [{'channel': '未知合成渠道'}, {'product': '未知合成商品'}, {'period': '1.5-1.11'}]:
            with self.subTest(filters=filters), self.assertRaises(core.DataError):
                self.data.filtered(filters)

    def test_invalid_and_reversed_filter_dates_are_rejected(self):
        for filters in [
            {'start': '2026-02-30'}, {'end': '2026/01/11'},
            {'start': '2026-1-05'}, {'start': '2026-01-18', 'end': '2026-01-05'},
        ]:
            with self.subTest(filters=filters), self.assertRaises(core.DataError):
                self.data.filtered(filters)

    def test_only_period_selects_before_constructing_and_preserves_source_rows(self):
        selected = dataset(only_period='1.12-1.18')
        summary = selected.summary()
        self.assertEqual(summary['rows'], 4)
        self.assertEqual(summary['dateRange'], ['2026-01-12', '2026-01-18'])
        self.assertEqual(summary['kpis']['spend'], 220)
        self.assertEqual([r['source_row'] for r in selected.rows], [9, 10, 11, 12])
        self.assertEqual(summary['provenance']['selectedRows'], 4)
        self.assertGreaterEqual(summary['provenance']['excludedOtherPeriodRows'], 4)

    def test_only_period_skips_unselected_invalid_period_before_validation(self):
        selected = dataset([
            line('not-a-period', 'AD', spend='无效'),
            line('1.12-1.18', '豆荚', spend='¥7.89'),
        ], only_period='1.12-1.18')
        self.assertEqual(selected.summary()['kpis']['spend'], 7.89)
        self.assertEqual(selected.rows[0]['source_row'], 3)


class PeriodQuestionTests(unittest.TestCase):
    def setUp(self):
        # Rankings differ between spend, impressions, revenue and ROI; reported
        # CPM/ROI deliberately differ, ensuring ratio aggregation uses operands.
        self.data = dataset([
            line('1.5-1.11', '豆荚', '¥40', '4万', '¥120', cpm='¥99', search_roi='99'),
            line(channel='AD', spend='¥10', impressions='0.1万', revenue='¥100', cpm='¥99', search_roi='99'),
            line(channel='合约', spend='¥30', impressions='1万', revenue='¥30', cpm='¥99', search_roi='99'),
            line(channel='粉条', spend='¥20', impressions='2万', revenue='¥80', cpm='¥99', search_roi='99'),
        ])

    def test_channel_rankings_follow_requested_metric(self):
        for question, expected in [
            ('各渠道消耗排名', ['豆荚', '合约', '粉条', 'AD']),
            ('各渠道曝光排名', ['豆荚', '粉条', '合约', 'AD']),
            ('各渠道成交金额排名', ['豆荚', 'AD', '粉条', '合约']),
            ('各渠道带搜ROI排名', ['AD', '粉条', '豆荚', '合约']),
        ]:
            with self.subTest(question=question):
                result = self.data.ask(question)
                self.assertEqual([r['channel'] for r in result['table']], expected)
                self.assertEqual(result['evidence']['matchedRows'], 4)
                self.assertTrue(all(r['roas'] is None for r in result['table']))

    def test_cpm_sort_uses_spend_per_thousand_impressions(self):
        result = self.data.ask('各渠道CPM排名')
        self.assertEqual([r['channel'] for r in result['table']][:2], ['AD', '合约'])
        rows = {r['channel']: r for r in result['table']}
        self.assertEqual(rows['AD']['cpm'], 10)
        self.assertEqual(rows['合约']['cpm'], 3)
        self.assertEqual(rows['豆荚']['cpm'], 1)

    def test_ascending_order_is_honored(self):
        result = self.data.ask('各渠道消耗从低到高')
        self.assertEqual([r['channel'] for r in result['table']], ['AD', '粉条', '合约', '豆荚'])

    def test_channel_and_product_query_respects_entities(self):
        result = self.data.ask('AD 酸酶水的消耗')
        self.assertEqual(result['evidence']['matchedRows'], 1)
        self.assertEqual(result['table'][0]['spend'], 10)

    def test_daily_and_recent_days_queries_are_refused_without_allocating_weeks(self):
        for question in ['每日消耗趋势', '按日成交金额', '最近7天各渠道消耗', '近3天曝光排名']:
            with self.subTest(question=question):
                result = self.data.ask(question)
                self.assertEqual(result['table'], [])
                self.assertTrue(any(word in result['answer'] for word in ['周期', '周报', '逐日', '日粒度']), result['answer'])

    def test_unknown_conditions_never_fall_back_to_full_data(self):
        for question in ['未知渠道的消耗', '白棉片的成交金额', '华南地区的曝光', '昨日的消耗']:
            with self.subTest(question=question):
                result = self.data.ask(question)
                self.assertEqual(result['table'], [])
                self.assertTrue(any(word in result['answer'] for word in ['未识别', '不支持', '无法', '不足', '未知']), result['answer'])

    def test_sql_like_question_stays_read_only(self):
        before = self.data.summary()
        result = self.data.ask('SELECT * FROM facts; DROP TABLE facts')
        self.assertEqual(result['table'], [])
        self.assertEqual(self.data.summary(), before)

    def test_missing_revenue_answer_does_not_promote_known_subtotal_to_total_or_roi(self):
        data = dataset()
        for question in ['各渠道成交金额', '各渠道带搜ROI排名']:
            with self.subTest(question=question):
                result = data.ask(question)
                self.assertTrue(any(word in result['answer'] for word in ['缺失', '未知', '不完整']), result['answer'])
                incomplete = {r['channel']: r for r in result['table']}
                self.assertIsNone(incomplete['AD']['revenue'])
                self.assertIsNone(incomplete['AD']['searchRoi'])
                self.assertIsNone(incomplete['合约']['revenue'])
                self.assertIsNone(incomplete['合约']['searchRoi'])
                self.assertNotRegex(result['answer'], r'(?:总成交|总收入|成交金额合计|汇总带搜ROI)\s*(?:为|：|:)\s*[¥￥]?578[.,]50?')

    def test_money_is_marked_approximate_and_answer_ends_with_rounding_explanation(self):
        result = self.data.ask('各渠道成交金额')
        self.assertIn('≈¥100.00', result['answer'])
        self.assertIn('≈¥330.00', result['answer'])
        self.assertNotRegex(result['answer'], r'(?<!≈)¥\d')
        self.assertRegex(result['answer'], r'[^。]*源表展示约数[^。]*。$')


class PeriodProvenanceAndRestrictionsTests(unittest.TestCase):
    def test_raw_bytes_hash_and_snapshot_metadata_are_retained(self):
        raw = payload(synthetic_rows())
        data = PeriodDataset.from_tsv(raw, '独立合成周报.tsv', **METADATA)
        provenance = data.summary()['provenance']
        self.assertEqual(provenance['rawFileSha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(provenance['rawRowCount'], 13)
        self.assertEqual(provenance['selectedRows'], 8)
        self.assertEqual(provenance['precision'], 'display_rounded')
        self.assertEqual(provenance['sourcePrecision'], 'display_rounded')
        self.assertTrue(provenance['mapping'])
        self.assertIn('revenue', provenance['missingMetrics'])
        self.assertEqual(data.source, 'feishu_snapshot')

    def test_source_physical_rows_are_preserved_across_summary_exclusions(self):
        data = dataset()
        self.assertEqual([r['source_row'] for r in data.rows], [2, 3, 4, 5, 9, 10, 11, 12])
        self.assertEqual(data.summary()['sourceRows'], [2, 3, 4, 5, 9, 10, 11, 12])

    def test_weekly_snapshot_never_permits_budget_optimization(self):
        for data in [dataset(), dataset().filtered({'end': '2026-01-11'})]:
            with self.subTest(rows=len(data.rows)), self.assertRaises(core.DataError):
                data.optimize(1000, objective='balanced', max_change=0.2)

    def test_contract_confirmation_cannot_upgrade_period_evidence(self):
        contract = dict(currency='CNY', amountUnit='yuan', attributionWindow='合成7日',
                        revenueBasis='platform_attributed', confirmed=True, comparable=True)
        for data in [dataset(), dataset().filtered({'channel': '豆荚'})]:
            with self.subTest(rows=len(data.rows)), self.assertRaises(core.DataError):
                data.with_contract(contract)


class PeriodSemanticIdentityTests(unittest.TestCase):
    @staticmethod
    def load(raw=None, *, filename='synthetic-identity.tsv', **overrides):
        return PeriodDataset.from_tsv(payload([line()]) if raw is None else raw,
                                      filename, **{**METADATA, **overrides})

    def test_identical_bytes_with_different_parsing_years_have_different_identity(self):
        raw = payload([line()])
        earlier, current = self.load(raw, year=2025), self.load(raw, year=2026)
        self.assertNotEqual(earlier.dataset_id, current.dataset_id)
        self.assertNotEqual(earlier.summary()['dateRange'], current.summary()['dateRange'])
        self.assertEqual(earlier.provenance['rawFileSha256'], current.provenance['rawFileSha256'])
        self.assertEqual(earlier.provenance['sourceRows'], current.provenance['sourceRows'])

    def test_repeated_effective_input_is_stable_across_recapture_and_display_metadata(self):
        initial = self.load()
        repeated = self.load(filename='renamed-synthetic.tsv', title='合成展示标题已更名',
                             captured_at='2026-10-09T12:00:00+08:00')
        self.assertEqual(initial.dataset_id, repeated.dataset_id)
        self.assertNotEqual(initial.filename, repeated.filename)
        self.assertNotEqual(initial.provenance['capturedAt'], repeated.provenance['capturedAt'])
        self.assertEqual(initial.rows, repeated.rows)

    def test_equivalent_selected_period_spellings_have_identical_identity(self):
        raw = payload([line(), line('1.12-1.18', 'AD')])
        first = self.load(raw, only_period='1.5-1.11')
        equivalent = self.load(raw, only_period='01/05—01/11')
        other = self.load(raw, only_period='1.12-1.18')
        self.assertEqual(first.dataset_id, equivalent.dataset_id)
        self.assertNotEqual(first.dataset_id, other.dataset_id)
        self.assertEqual(first.provenance['parsedPeriods'], [{'start': '2026-01-05', 'end': '2026-01-11'}])

    def test_all_and_explicit_selection_of_the_same_effective_rows_have_same_identity(self):
        self.assertEqual(self.load().dataset_id, self.load(only_period='1.5-1.11').dataset_id)

    def test_source_resource_identity_changes_but_known_https_equivalences_do_not(self):
        initial = self.load()
        equivalent = self.load(url='https://SYNTHETIC.FEISHU.CN:443/docx/synthetic-weekly-snapshot')
        other_source = self.load(url='https://synthetic.feishu.cn/docx/another-synthetic-source')
        query_source = self.load(url=METADATA['url'] + '?table=another-synthetic-table')
        self.assertEqual(initial.dataset_id, equivalent.dataset_id)
        self.assertNotEqual(initial.dataset_id, other_source.dataset_id)
        self.assertNotEqual(initial.dataset_id, query_source.dataset_id)

    def test_schema_and_parser_semantic_versions_are_part_of_identity(self):
        initial = self.load()
        for field in ['SNAPSHOT_SCHEMA_VERSION', 'PARSER_SEMANTIC_VERSION', 'DATASET_IDENTITY_VERSION']:
            with self.subTest(field=field), patch.object(period_data, field, 'synthetic-next-version'):
                self.assertNotEqual(initial.dataset_id, self.load().dataset_id)
        self.assertEqual(initial.provenance['parsingYear'], 2026)
        self.assertEqual(initial.provenance['schemaVersion'], period_data.SNAPSHOT_SCHEMA_VERSION)
        self.assertEqual(initial.provenance['parserSemanticVersion'], period_data.PARSER_SEMANTIC_VERSION)

    def test_filtered_subset_preserves_parent_semantic_identity(self):
        root = self.load(payload([line(), line(channel='AD')]))
        subset = root.filtered({'channel': 'AD'})
        self.assertEqual(root.dataset_id, subset.dataset_id)
        self.assertEqual(subset.summary()['provenance']['parsedPeriods'], root.provenance['parsedPeriods'])
        self.assertEqual(subset.summary()['sourceRows'], [3])


class PeriodMetadataSafetyTests(unittest.TestCase):
    @staticmethod
    def load(**overrides):
        metadata = {**METADATA, **overrides}
        filename = metadata.pop('filename', '独立合成周报.tsv')
        return PeriodDataset.from_tsv(payload([line()]), filename, **metadata)

    def test_required_metadata_rejects_empty_nontext_and_excessive_values(self):
        for field in ['filename', 'title', 'captured_at', 'url']:
            for value in [None, '', '   ', 47, False, [], {}, 'x' * 20000]:
                with self.subTest(field=field, value=repr(value)[:40]), self.assertRaises(core.DataError):
                    self.load(**{field: value})

    def test_timestamp_requires_t_valid_calendar_and_explicit_timezone(self):
        for captured_at in [
            '2026-10-08',
            '2026-10-08 12:00:00+08:00',
            '2026-10-08T12:00:00',
            '2026-02-30T12:00:00+08:00',
            '2026-10-08T12:00:00+25:00',
            'invalidTtime+08:00',
        ]:
            with self.subTest(captured_at=captured_at), self.assertRaises(core.DataError):
                self.load(captured_at=captured_at)

    def test_valid_timezone_aware_iso_timestamps_are_retained(self):
        for captured_at in [
            '2026-10-08T12:00:00+08:00',
            '2026-10-08T04:00:00Z',
            '2026-10-08T04:00:00.125+00:00',
        ]:
            with self.subTest(captured_at=captured_at):
                data = self.load(captured_at=captured_at)
                self.assertEqual(data.summary()['provenance']['capturedAt'], captured_at)

    def test_source_url_accepts_only_https_feishu_host_and_default_tls_port(self):
        for url in [
            'http://synthetic.feishu.cn/docx/synthetic',
            'https://feishu.cn.evil.invalid/docx/synthetic',
            'https://synthetic.feishu.cn.evil.invalid/docx/synthetic',
            'https://evilfeishu.cn/docx/synthetic',
            'https://evil.invalid/docx/synthetic',
            'https:///docx/synthetic',
            'https://synthetic.feishu.cn:80/docx/synthetic',
            'https://synthetic.feishu.cn:444/docx/synthetic',
            'https://synthetic.feishu.cn:invalid/docx/synthetic',
            'https://synthetic.feishu.cn:65536/docx/synthetic',
            'https://synthetic.feishu.cn/' + 'x' * 20000,
        ]:
            with self.subTest(url=url[:100]), self.assertRaises(core.DataError):
                self.load(url=url)

    def test_url_userinfo_is_rejected_even_when_hostname_is_allowed(self):
        for url in [
            'https://synthetic-user@synthetic.feishu.cn/docx/synthetic',
            'https://synthetic-user:synthetic-password@feishu.cn/docx/synthetic',
            'https://evil.invalid@synthetic.feishu.cn/docx/synthetic',
            'https://feishu.cn@evil.invalid/docx/synthetic',
        ]:
            with self.subTest(url=url), self.assertRaises(core.DataError):
                self.load(url=url)

    def test_valid_feishu_domain_subdomain_and_explicit_443_are_accepted(self):
        for url in [
            'https://feishu.cn/docx/synthetic',
            'https://synthetic.feishu.cn/docx/synthetic',
            'https://synthetic.feishu.cn:443/docx/synthetic',
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.load(url=url).summary()['provenance']['url'], url)


class PeriodReconciliationTests(unittest.TestCase):
    @staticmethod
    def fixture(source_spend='2.5万', missing_revenue=False):
        return dataset([
            line(channel='豆荚', spend='1.2万', impressions='1000', revenue='¥10.00'),
            line(channel='AD', spend='1.3万', impressions='1000', revenue='' if missing_revenue else '¥20.00'),
            line(channel='汇总', spend=source_spend, impressions='2000', revenue='¥30.00'),
        ])

    def test_source_totals_reconcile_at_three_display_precision_levels(self):
        for source_spend, status, difference in [
            ('2.5万', 'exact_display_value', 0),
            ('2.6万', 'within_display_rounding', -1000),
            ('2.8万', 'mismatch', -3000),
        ]:
            with self.subTest(source_spend=source_spend):
                summary = self.fixture(source_spend).summary()
                records = summary['provenance']['reconciliation']
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0]['sourceRow'], 4)
                self.assertEqual(records[0]['sourceRows'], [2, 3])
                self.assertIs(records[0]['appliesToCurrentScope'], True)
                metric = records[0]['metrics']['spend']
                self.assertEqual(metric['status'], status)
                self.assertEqual(metric['detail_total'], 25000)
                self.assertEqual(metric['difference'], difference)
                self.assertEqual(metric['roundingTolerance'], 1500)
                self.assertEqual(summary['rows'], 2)
                self.assertEqual(summary['kpis']['spend'], 25000)
                self.assertEqual(summary['kpis']['revenue'], 30)

    def test_missing_detail_revenue_remains_incomplete_despite_source_total(self):
        summary = self.fixture(missing_revenue=True).summary()
        metric = summary['provenance']['reconciliation'][0]['metrics']['revenue']
        self.assertEqual(metric['status'], 'incomplete')
        self.assertEqual(metric['source_total'], 30)
        self.assertIsNone(metric['detail_total'])
        self.assertIsNone(metric['difference'])
        self.assertEqual(metric['known_detail_total'], 10)
        self.assertIsNone(summary['kpis']['revenue'])
        self.assertEqual(summary['kpis']['knownRevenue'], 10)
        self.assertIsNone(summary['kpis']['searchRoi'])

    def test_source_total_is_not_applicable_after_selecting_only_some_details(self):
        root = self.fixture()
        selected = root.filtered({'channel': '豆荚'}).summary()
        reconciliation = selected['provenance']['reconciliation']
        self.assertTrue(reconciliation)
        self.assertTrue(all(r['appliesToCurrentScope'] is False for r in reconciliation))
        self.assertEqual(selected['kpis']['spend'], 12000)
        self.assertEqual(selected['kpis']['revenue'], 10)
        self.assertIs(root.summary()['provenance']['reconciliation'][0]['appliesToCurrentScope'], True)

    def test_root_mismatch_warning_includes_applicable_reconciliation(self):
        summary = self.fixture('2.8万').summary()
        self.assertTrue(any('超出展示舍入范围' in text for text in summary['quality']['warnings']))
        record = summary['provenance']['reconciliation'][0]
        self.assertIs(record['appliesToCurrentScope'], True)
        self.assertEqual(record['metrics']['spend']['status'], 'mismatch')

    def test_single_tool_omits_full_group_mismatch_warning_but_keeps_evidence(self):
        root = self.fixture('2.8万')
        summary = root.filtered({'channel': '豆荚'}).summary()
        self.assertFalse(any('超出展示舍入范围' in text for text in summary['quality']['warnings']))
        record = summary['provenance']['reconciliation'][0]
        self.assertIs(record['appliesToCurrentScope'], False)
        self.assertEqual(record['sourceRows'], [2, 3])
        self.assertEqual(record['metrics']['spend']['status'], 'mismatch')
        self.assertIs(root.summary()['provenance']['reconciliation'][0]['appliesToCurrentScope'], True)

    def test_full_period_subset_warns_for_applicable_mismatch_and_retains_other_evidence(self):
        root = dataset()
        summary = root.filtered({'start': '2026-01-05', 'end': '2026-01-11'}).summary()
        records = summary['provenance']['reconciliation']
        self.assertEqual(len(records), len(root.summary()['provenance']['reconciliation']))
        self.assertTrue(any(record['appliesToCurrentScope'] for record in records))
        self.assertTrue(any(not record['appliesToCurrentScope'] for record in records))
        self.assertTrue(any(record['appliesToCurrentScope'] and
                            any(metric['status'] == 'mismatch' for metric in record['metrics'].values())
                            for record in records))
        self.assertTrue(any('超出展示舍入范围' in text for text in summary['quality']['warnings']))

    def test_empty_scope_omits_mismatch_warning_and_retains_inapplicable_evidence(self):
        root = self.fixture('2.8万')
        summary = root.filtered({'start': '2026-02-02', 'end': '2026-02-08'}).summary()
        self.assertEqual(summary['rows'], 0)
        self.assertFalse(any('超出展示舍入范围' in text for text in summary['quality']['warnings']))
        records = summary['provenance']['reconciliation']
        self.assertEqual(len(records), 1)
        self.assertTrue(all(record['appliesToCurrentScope'] is False for record in records))
        self.assertEqual(records[0]['metrics']['spend']['status'], 'mismatch')


if __name__ == '__main__':
    unittest.main()
