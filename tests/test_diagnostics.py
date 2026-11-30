"""Synthetic behavioral checks; never open enterprise data or network services."""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core import DataError, Dataset
from diagnostics import diagnostics
from test_period_data import METADATA, PeriodDataset, dataset, line, payload


def weekly():
    # Deliberately unequal spend and disclosure: a row count must not stand in
    # for the portion of spend that is covered by the revenue field.
    return dataset([
        line(channel='豆荚', spend='10', impressions='1000', revenue='20', cpm='10', search_roi='2'),
        line(channel='AD', spend='90', impressions='3000', revenue='', cpm='29', search_roi=''),
    ])


def tool(result, name):
    return next(row for row in result['tools'] if row['channel'] == name)


def daily(source='imported', rows=None):
    return Dataset(rows if rows is not None else [
        dict(date='2026-01-05', channel='A', product='synthetic', spend=10,
             revenue=20, orders=0, clicks=None, impressions=1000),
    ], source, 'synthetic.csv')


class DisclosureTests(unittest.TestCase):
    def test_revenue_disclosure_is_spend_weighted_not_row_weighted(self):
        result = diagnostics(weekly())
        coverage = result['coverage']['revenue']
        self.assertEqual(coverage['knownRows'], 1)
        self.assertEqual(coverage['missingRows'], 1)
        self.assertEqual(coverage['rowRatio'], .5)
        self.assertEqual(coverage['spendWeightedRatio'], .1)
        self.assertEqual(coverage['missingSpendRatio'], .9)
        self.assertEqual(coverage['spendWithValue'], 10)
        self.assertEqual(coverage['missingSpend'], 90)
        self.assertEqual(coverage['knownSubtotal'], 20)
        self.assertFalse(coverage['complete'])
        self.assertIsNone(result['totals']['revenue'])
        self.assertIn('不代表归因质量', coverage['weightingMeaning'])

    def test_explicit_revenue_zero_is_known_not_missing(self):
        data = dataset([line(revenue='0')])
        result = diagnostics(data)
        self.assertEqual(result['totals']['revenue'], 0)
        self.assertEqual(result['coverage']['revenue']['knownRows'], 1)
        self.assertEqual(result['coverage']['revenue']['spendWeightedRatio'], 1)
        self.assertEqual(result['coverage']['revenue']['missingSpend'], 0)
        self.assertEqual(tool(result, '豆荚')['recomputedRevenueSpendRatio'], 0)

    def test_all_revenue_missing_has_no_known_subtotal_but_known_zero_coverage(self):
        result = diagnostics(dataset([line(revenue='')]))
        coverage = result['coverage']['revenue']
        self.assertIsNone(coverage['knownSubtotal'])
        self.assertEqual(coverage['spendWithValue'], 0)
        self.assertEqual(coverage['spendWeightedRatio'], 0)
        self.assertEqual(coverage['missingSpendRatio'], 1)
        self.assertIsNone(tool(result, '豆荚')['recomputedRevenueSpendRatio'])

    def test_zero_spend_keeps_disclosure_ratio_unknown(self):
        result = diagnostics(dataset([line(spend='0', revenue='0', impressions='0')]))
        coverage = result['coverage']['revenue']
        self.assertEqual(coverage['rowRatio'], 1)
        self.assertIsNone(coverage['spendWeightedRatio'])
        self.assertIsNone(coverage['missingSpendRatio'])
        self.assertFalse(coverage['weightingAvailable'])
        self.assertIsNone(tool(result, '豆荚')['spendShare'])
        self.assertIsNone(tool(result, '豆荚')['recomputedCpm'])

    def test_incomplete_exposure_never_yields_complete_exposure_shares(self):
        data = dataset([line(channel='豆荚', impressions='1000'),
                        line(channel='AD', impressions='')])
        result = diagnostics(data)
        self.assertIsNone(result['totals']['impressions'])
        self.assertTrue(all(t['impressionShare'] is None for t in result['tools']))
        self.assertEqual(tool(result, '豆荚')['knownImpressionShare'], 1)
        self.assertIsNone(tool(result, 'AD')['knownImpressionShare'])
        self.assertEqual(tool(result, '豆荚')['knownImpressionShareBasis'], 'current_scope_known_impressions_only')
        self.assertTrue(any(f['id'] == 'exposure_disclosure' for f in result['findings']))

    def test_partial_channel_exposure_is_known_subset_not_group_total(self):
        data = dataset([line('1.5-1.11', impressions='1000'),
                        line('1.12-1.18', impressions='')])
        result = diagnostics(data)
        row = tool(result, '豆荚')
        self.assertIsNone(row['impressions'])
        self.assertIsNone(row['recomputedCpm'])
        self.assertIsNone(row['impressionShare'])
        self.assertEqual(row['knownImpressionShare'], 1)
        self.assertFalse(row['coverage']['impressions']['complete'])

    def test_complete_shares_conserve_scope_and_cpm_uses_sums(self):
        result = diagnostics(weekly())
        self.assertAlmostEqual(sum(t['spendShare'] for t in result['tools']), 1)
        self.assertAlmostEqual(sum(t['impressionShare'] for t in result['tools']), 1)
        self.assertEqual(tool(result, '豆荚')['spendShare'], .1)
        self.assertEqual(tool(result, 'AD')['impressionShare'], .75)
        self.assertEqual(tool(result, 'AD')['recomputedCpm'], 30)

    def test_missing_lineage_is_not_fabricated_for_daily_imports(self):
        result = diagnostics(daily())
        self.assertEqual(result['evidence']['sourceRows'], [])
        self.assertFalse(result['evidence']['rowLineageAvailable'])
        self.assertEqual(result['coverage']['clicks']['missingRows'], 1)
        self.assertEqual(result['coverage']['clicks']['missingSourceRows'], [])


class SourceRatioTests(unittest.TestCase):
    def test_original_cpm_and_recomputed_cpm_are_kept_distinct(self):
        result = diagnostics(weekly())
        row = tool(result, 'AD')
        self.assertEqual(row['reportedCpm'], 29)
        self.assertEqual(row['recomputedCpm'], 30)
        check = next(c for c in result['ratioChecks'] if c['channel'] == 'AD')
        self.assertEqual(check['difference'], 1)
        self.assertEqual(check['status'], 'definition_or_precision_review')
        self.assertEqual(check['sourceRow'], 3)
        self.assertIn('不判定源表错误', check['interpretation'])

    def test_same_source_ratio_is_marked_same_display_value(self):
        result = diagnostics(dataset([line(spend='10', impressions='1000', cpm='10', revenue='20', search_roi='2')]))
        self.assertEqual({c['status'] for c in result['ratioChecks']}, {'same_display_value'})

    def test_division_by_zero_does_not_overwrite_source_ratio(self):
        result = diagnostics(dataset([line(spend='0', revenue='0', impressions='0', cpm='7', search_roi='0')]))
        self.assertEqual(tool(result, '豆荚')['reportedCpm'], 7)
        self.assertEqual({c['status'] for c in result['ratioChecks']}, {'unavailable'})
        self.assertTrue(all(c['recomputed'] is None for c in result['ratioChecks']))
        self.assertTrue(all(c['difference'] is None for c in result['ratioChecks']))

    def test_zero_source_ratio_does_not_create_infinite_relative_difference(self):
        result = diagnostics(dataset([line(spend='10', revenue='20', search_roi='0')]))
        check = next(c for c in result['ratioChecks'] if c['metric'] == 'revenueSpendRatio')
        self.assertEqual(check['recomputed'], 2)
        self.assertIsNone(check['relativeDifference'])

    def test_multiple_source_ratios_are_not_summed_or_averaged(self):
        data = dataset([line('1.5-1.11', cpm='3', search_roi='4'),
                        line('1.12-1.18', cpm='8', search_roi='9')])
        result = diagnostics(data)
        row = tool(result, '豆荚')
        self.assertIsNone(row['reportedCpm'])
        self.assertIsNone(row['reportedSearchRoi'])
        self.assertIsNone(result['coverage']['reportedCpm']['knownSubtotal'])
        self.assertIsNone(result['coverage']['reportedSearchRoi']['knownSubtotal'])
        self.assertEqual(result['coverage']['reportedCpm']['aggregation'], 'single_source_observation_only')
        self.assertEqual(len(result['ratioChecks']), 4)
        self.assertEqual({c['sourceRow'] for c in result['ratioChecks']}, {2, 3})

    def test_recomputed_ratio_retains_source_display_decimal_arithmetic(self):
        result = diagnostics(dataset([line(spend='0.03', revenue='0.09', impressions='1', cpm='30', search_roi='3')]))
        check = next(c for c in result['ratioChecks'] if c['metric'] == 'revenueSpendRatio')
        self.assertEqual(check['recomputedDecimal'], '3')
        self.assertEqual(check['reportedDecimal'], '3')
        self.assertEqual(check['difference'], 0)


class ScopeAndIntegrityTests(unittest.TestCase):
    def test_channel_scope_recomputes_denominators_and_source_rows(self):
        data = weekly()
        view = data.filtered({'channel': 'AD'})
        result = diagnostics(view, view.summary())
        self.assertEqual(result['datasetId'], data.dataset_id)
        self.assertEqual(result['scope'], {'channel': 'AD'})
        self.assertEqual(result['evidence']['sourceRows'], [3])
        self.assertEqual(len(result['tools']), 1)
        self.assertEqual(result['tools'][0]['spendShare'], 1)
        self.assertEqual(result['coverage']['revenue']['missingSpendRatio'], 1)
        self.assertEqual(result['coverage']['revenue']['totalSpend'], 90)
        self.assertTrue(all(set(f['sourceRows']) <= {3} for f in result['findings']))

    def test_partial_week_filter_is_rejected_by_adapter_not_daily_fabrication(self):
        with self.assertRaises(DataError):
            weekly().filtered({'start': '2026-01-07', 'end': '2026-01-11'})

    def test_weekly_results_never_add_synthetic_daily_rows(self):
        result = diagnostics(weekly())
        self.assertEqual(result['periodCount'], 1)
        self.assertEqual(result['periods'][0]['start'], '2026-01-05')
        self.assertEqual(result['periods'][0]['end'], '2026-01-11')
        self.assertNotIn('daily', result)
        self.assertFalse(result['capabilities']['trend'])
        self.assertFalse(result['capabilities']['dailyObservations'])
        self.assertTrue(any(f['id'] == 'single_period' for f in result['findings']))

    def test_multiple_native_periods_allow_descriptive_series_only(self):
        result = diagnostics(dataset())
        self.assertEqual(result['periodCount'], 2)
        self.assertTrue(result['capabilities']['trend'])
        self.assertFalse(result['capabilities']['trendInterpretation'])
        self.assertFalse(result['capabilities']['causalInference'])
        self.assertFalse(result['capabilities']['efficacyRanking'])
        self.assertFalse(result['capabilities']['budgetRecommendation'])
        self.assertFalse(result['capabilities']['realtime'])

    def test_empty_scope_is_unknown_and_has_no_zero_share(self):
        view = weekly().filtered({'start': '2026-02-01', 'end': '2026-02-07'})
        result = diagnostics(view)
        self.assertEqual(result['rowCount'], 0)
        self.assertEqual(result['tools'], [])
        self.assertTrue(all(value is None for value in result['totals'].values()))
        self.assertIsNone(result['coverage']['revenue']['rowRatio'])
        self.assertIsNone(result['coverage']['revenue']['missingSpend'])
        self.assertEqual(result['findings'][0]['id'], 'empty_scope')

    def test_unconfirmed_currency_is_not_labeled_as_cny(self):
        result = diagnostics(daily())
        self.assertEqual(result['moneyUnit'], '金额单位未确认')
        self.assertEqual(result['tools'][0]['cpmUnit'], '金额单位未确认/千次')
        self.assertIn('口径未确认', result['tools'][0]['ratioLabel'])
        self.assertFalse(result['contract']['confirmed'])
        self.assertTrue(any(f['id'] == 'units_unconfirmed' for f in result['findings']))
        self.assertTrue(any('未经独立来源核验' in text for text in result['limitations']))

    def test_demo_stays_explicitly_synthetic(self):
        result = diagnostics(daily('demo'))
        self.assertEqual(result['source'], 'demo')
        self.assertTrue(any('合成演示数据' in text for text in result['limitations']))
        self.assertEqual(result['moneyUnit'], 'CNY元')

    def test_stale_summary_is_rejected(self):
        data = weekly()
        stale = data.summary()
        stale['datasetId'] = 'unrelated-version'
        with self.assertRaises(DataError):
            diagnostics(data, stale)
        with self.assertRaises(DataError):
            diagnostics(data.filtered({'channel': 'AD'}), data.summary())

    def test_same_source_bytes_with_different_years_or_resources_cannot_supply_summary(self):
        raw = payload([line()])
        current = PeriodDataset.from_tsv(raw, 'synthetic-version.tsv', **METADATA)
        for metadata in [{**METADATA, 'year': 2025},
                         {**METADATA, 'url': 'https://synthetic.feishu.cn/docx/other-source'}]:
            stale = PeriodDataset.from_tsv(raw, 'synthetic-version.tsv', **metadata)
            with self.subTest(metadata=metadata), self.assertRaises(DataError):
                diagnostics(current, stale.summary())
        self.assertEqual(diagnostics(current, current.summary())['periods'][0]['start'], '2026-01-05')

    def test_numeric_summary_is_not_reused_as_business_evidence(self):
        data = weekly()
        summary = data.summary()
        summary['kpis']['spend'] = 999
        result = diagnostics(data, summary)
        self.assertEqual(result['totals']['spend'], 100)
        self.assertEqual(result['coverage']['revenue']['spendWeightedRatio'], .1)

    def test_json_serialization_and_read_only_inputs(self):
        data = weekly()
        summary = data.summary()
        before = copy.deepcopy(data.__dict__)
        before_summary = copy.deepcopy(summary)
        result = diagnostics(data, summary)
        json.dumps(result, ensure_ascii=False, allow_nan=False)
        self.assertEqual(data.__dict__, before)
        self.assertEqual(summary, before_summary)
        result['contract']['currency'] = 'changed-response-only'
        self.assertEqual(data.contract['currency'], 'CNY')

    def test_observations_offer_data_checks_not_execution_or_effect_ranking(self):
        result = diagnostics(weekly())
        self.assertEqual([t['channel'] for t in result['tools']], ['AD', '豆荚'])
        for finding in result['findings']:
            self.assertIn(finding['type'], ('observation', 'data_gap', 'scope'))
            self.assertTrue(finding['title'])
            self.assertIn('evidence', finding)
            self.assertFalse(any(term in finding['text'] for term in ('建议加投', '建议减投', '效果最好', '效果最差', '证明原因')))


if __name__ == '__main__':
    unittest.main()
