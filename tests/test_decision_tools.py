"""Independent synthetic checks for runtime graph and human budget drafts.

No real snapshot, private application state, service, or model is opened.
"""
from __future__ import annotations

import copy
import json
import random
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core import DataError, Dataset
from decision_tools import budget_draft, knowledge_graph
from test_period_data import METADATA, PeriodDataset, dataset, line, payload


def source_rows(spends=('10.01', '20.02', '30.03', '40.04')):
    return [line('1.5-1.11', channel, '¥' + amount, '1万',
                 '' if channel == '粉条' else '¥25.00', month='1月')
            for channel, amount in zip(('豆荚', 'AD', '合约', '粉条'), spends)]


def one_week(spends=('10.01', '20.02', '30.03', '40.04')):
    return dataset(source_rows(spends))


def body(data, **changes):
    result = dict(datasetId=data.dataset_id, totalBudget='100.10', mode='custom',
                  allocations=[dict(channel=c, amount=a) for c, a in
                               zip(('豆荚', 'AD', '合约', '粉条'), ('10.01', '20.02', '30.03', '40.04'))])
    result.update(changes)
    return result


class KnowledgeGraphTests(unittest.TestCase):
    def setUp(self):
        self.data = one_week()
        self.graph = knowledge_graph(self.data)

    def test_typed_runtime_structure_and_source_rows(self):
        graph = self.graph
        kinds = {n['type'] for n in graph['nodes']}
        self.assertTrue({'source_document', 'report_table', 'period', 'product', 'platform',
                         'tool', 'metric', 'missing_metric', 'missing_dimension',
                         'document_index', 'business_need'} <= kinds)
        self.assertEqual(graph['coverage']['sourceRows'], [2, 3, 4, 5])
        self.assertEqual(graph['coverage']['rows'], 4)
        self.assertEqual(graph['coverage']['periods'], 1)
        source = next(n for n in graph['nodes'] if n['type'] == 'source_document')
        self.assertEqual(source['evidence']['url'], 'https://synthetic.feishu.cn/docx/synthetic-weekly-snapshot')
        self.assertEqual(source['evidence']['sourceRows'], [2, 3, 4, 5])
        self.assertFalse(graph['coverage']['fullDocumentUnderstanding'])
        self.assertFalse(graph['coverage']['causalInference'])

    def test_all_edges_are_noncausal_and_have_existing_endpoints(self):
        identifiers = {n['id'] for n in self.graph['nodes']}
        self.assertEqual(len(identifiers), len(self.graph['nodes']))
        self.assertEqual(len({e['id'] for e in self.graph['edges']}), len(self.graph['edges']))
        for edge in self.graph['edges']:
            self.assertIn(edge['source'], identifiers)
            self.assertIn(edge['target'], identifiers)
            self.assertIs(edge['causal'], False)
            self.assertIn('sourceRows', edge['evidence'])

    def test_entity_nodes_only_describe_current_source_dimensions(self):
        for kind, expected in [('product', {'酸酶水'}), ('platform', {'抖音', '快手'}),
                               ('tool', {'豆荚', 'AD', '合约', '粉条'})]:
            self.assertEqual({n['label'] for n in self.graph['nodes'] if n['type'] == kind}, expected)

    def test_missing_revenue_has_coverage_node_and_no_aggregate(self):
        missing = next(n for n in self.graph['nodes'] if n['id'] == 'missing:revenue')
        self.assertEqual(missing['metrics']['missingRows'], 1)
        self.assertEqual(missing['evidence']['sourceRows'], [5])
        revenue = next(n for n in self.graph['nodes'] if n['id'] == 'metric:revenue')
        self.assertIsNone(revenue['metrics']['aggregateValue'])
        self.assertEqual(revenue['evidence']['sourceRows'], [2, 3, 4])
        derived = next(n for n in self.graph['nodes'] if n['id'] == 'metric:searchRoi')
        self.assertIsNone(derived['metrics']['aggregateValue'])
        self.assertEqual(self.graph['coverage']['availableMetricRows']['revenue'], 3)

    def test_manual_index_is_explicit_and_separate_from_runtime_lineage(self):
        manual = [n for n in self.graph['nodes'] if n['type'] in ('document_index', 'business_need')]
        self.assertGreaterEqual(len(manual), 2)
        for node in manual:
            self.assertEqual(node['status'], 'manual_index')
            self.assertIn(node['evidence']['origin'], ('manual_local_index', 'manual_need_index'))
            self.assertEqual(node['evidence']['sourceRows'], [])
            self.assertIsNone(node['evidence']['url'])
            self.assertIsNone(node['evidence']['datasetId'])
            self.assertEqual(node['evidence']['scope'], {})
        for edge in self.graph['edges']:
            if edge['type'] == 'manually_indexes_topic':
                self.assertEqual(edge['status'], 'manual_index')
                self.assertTrue(edge['source'].startswith('index:'))
                self.assertTrue(edge['target'].startswith('need:'))
                self.assertIsNone(edge['evidence']['datasetId'])
                self.assertEqual(edge['evidence']['scope'], {})

    def test_channel_filter_changes_evidence_without_changing_root_id(self):
        filtered = knowledge_graph(self.data.filtered({'channel': 'AD'}))
        self.assertEqual(filtered['datasetId'], self.data.dataset_id)
        self.assertEqual(filtered['scope'], {'channel': 'AD'})
        self.assertEqual(filtered['coverage']['sourceRows'], [3])
        self.assertEqual({n['label'] for n in filtered['nodes'] if n['type'] == 'tool'}, {'AD'})
        for node in filtered['nodes']:
            if node.get('status') != 'manual_index':
                self.assertLessEqual(set(node['evidence']['sourceRows']), {3})

    def test_unknown_currency_is_not_labeled_as_cny(self):
        daily = Dataset([dict(date='2026-01-05', channel='x', product='y', spend=10,
                              revenue=20, orders=1, clicks=2, impressions=100)], 'imported', 'synthetic.csv')
        graph = knowledge_graph(daily)
        money_nodes = [n for n in graph['nodes'] if n['id'] in ('metric:spend', 'metric:revenue')]
        self.assertEqual({n['metrics']['unit'] for n in money_nodes}, {'金额单位未确认'})
        self.assertEqual({n['type'] for n in graph['nodes'] if n['label'] == 'x'}, {'channel'})
        self.assertTrue(all(not n['evidence']['rowLineageAvailable'] for n in graph['nodes']))

    def test_node_limit_never_produces_dangling_edges(self):
        daily = Dataset([dict(date='2026-01-05', channel=f'c{i}', product=f'p{i}', spend=1,
                              revenue=2, orders=1, clicks=2, impressions=100) for i in range(350)])
        graph = knowledge_graph(daily)
        identifiers = {n['id'] for n in graph['nodes']}
        self.assertLessEqual(len(graph['nodes']), 300)
        self.assertLessEqual(len(graph['edges']), 900)
        self.assertTrue(graph['coverage']['graphTruncated'])
        self.assertTrue(all(e['source'] in identifiers and e['target'] in identifiers for e in graph['edges']))
        self.assertEqual(graph['coverage']['manualIndexCount'],
                         sum(n['type'] == 'document_index' for n in graph['nodes']))

    def test_graph_is_json_serializable_and_does_not_mutate_source(self):
        before = copy.deepcopy(self.data.__dict__)
        json.dumps(knowledge_graph(self.data), ensure_ascii=False, allow_nan=False)
        self.assertEqual(self.data.__dict__, before)


class BudgetDraftTests(unittest.TestCase):
    def setUp(self):
        self.data = one_week()

    def test_custom_amounts_conserve_exact_cents(self):
        draft = budget_draft(self.data, body(self.data))
        self.assertEqual(draft['totalBudgetCents'], 10010)
        self.assertEqual(draft['allocatedCents'], 10010)
        self.assertEqual(draft['currentBudgetCents'], 10010)
        self.assertEqual(draft['unallocatedCents'], 0)
        self.assertEqual(draft['overAllocatedCents'], 0)
        self.assertTrue(draft['checks']['arithmeticReady'])
        by_tool = {a['channel']: a for a in draft['allocations']}
        self.assertEqual(by_tool['AD']['amountCents'], 2002)
        self.assertEqual(by_tool['合约']['changeCents'], 0)
        self.assertAlmostEqual(sum(a['share'] for a in draft['allocations']), 1)

    def test_missing_allocation_is_unknown_and_explicit_zero_is_retained(self):
        draft = budget_draft(self.data, body(self.data, allocations=[dict(channel='AD', amount='0')]))
        by_tool = {a['channel']: a for a in draft['allocations']}
        self.assertTrue(by_tool['AD']['assigned'])
        self.assertEqual(by_tool['AD']['amountCents'], 0)
        self.assertFalse(by_tool['豆荚']['assigned'])
        self.assertIsNone(by_tool['豆荚']['amount'])
        self.assertIsNone(by_tool['豆荚']['amountCents'])
        self.assertIsNone(by_tool['豆荚']['changeRate'])
        self.assertEqual(draft['unallocatedCents'], 10010)
        self.assertFalse(draft['checks']['fullyAllocated'])

    def test_empty_custom_draft_never_fills_missing_tools(self):
        draft = budget_draft(self.data, body(self.data, allocations=[]))
        self.assertEqual(draft['allocatedCents'], 0)
        self.assertEqual(len(draft['checks']['unassignedChannels']), 4)
        self.assertTrue(all(a['amount'] is None for a in draft['allocations']))

    def test_overallocation_is_flagged_without_execution(self):
        draft = budget_draft(self.data, body(self.data, totalBudget='1.00'))
        self.assertEqual(draft['overAllocatedCents'], 9910)
        self.assertEqual(draft['balanceCents'], -9910)
        self.assertEqual(draft['unallocatedCents'], 0)
        self.assertFalse(draft['checks']['budgetWithinTotal'])
        self.assertFalse(draft['checks']['arithmeticReady'])
        self.assertFalse(draft['executed'])

    def test_limits_and_change_threshold_are_independent_flags(self):
        request = body(self.data, totalBudget='105.08', maxChange='0.1',
                       allocations=[dict(channel='豆荚', amount='15.00'), dict(channel='AD', amount='20.01'),
                                    dict(channel='合约', amount='30.03'), dict(channel='粉条', amount='40.04')],
                       limits=[dict(channel='豆荚', maxAmount='14.99')])
        draft = budget_draft(self.data, request)
        tool = next(a for a in draft['allocations'] if a['channel'] == '豆荚')
        self.assertEqual(tool['changeCents'], 499)
        self.assertEqual(tool['upperLimitCents'], 1499)
        self.assertTrue(tool['overLimit'])
        self.assertTrue(tool['maxChangeExceeded'])
        self.assertEqual({v['type'] for v in draft['checks']['violations']},
                         {'absolute_limit_exceeded'})
        self.assertEqual({v['type'] for v in draft['checks']['reviewFlags']},
                         {'historical_change_threshold_exceeded'})
        self.assertFalse(draft['checks']['declaredLimitsSatisfied'])

    def test_change_threshold_compares_actual_source_not_scaled_reference(self):
        request = dict(datasetId=self.data.dataset_id, totalBudget='200.20',
                       mode='historical_share', maxChange='0.1')
        draft = budget_draft(self.data, request)
        self.assertTrue(all(a['maxChangeExceeded'] for a in draft['allocations']))
        self.assertTrue(all(a['changeRate'] == 1 for a in draft['allocations']))

    def test_historical_share_uses_integer_remainders_and_deterministic_ties(self):
        data = one_week(('1', '1', '1', '1'))
        request = dict(datasetId=data.dataset_id, totalBudget='0.03', mode='historical_share')
        draft = budget_draft(data, request)
        self.assertEqual(draft['allocatedCents'], 3)
        self.assertEqual([a['amountCents'] for a in draft['allocations']], [1, 1, 1, 0])
        self.assertEqual(draft['unallocatedCents'], 0)
        self.assertTrue(draft['checks']['fullyAllocated'])

    def test_historical_share_uses_spend_not_reported_roi(self):
        data = dataset([line(channel='豆荚', spend='¥1', revenue='¥999', search_roi='999'),
                        line(channel='AD', spend='¥3', revenue='¥0', search_roi='0')])
        draft = budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='4.00', mode='historical_share'))
        self.assertEqual({a['channel']: a['amountCents'] for a in draft['allocations']}, {'豆荚': 100, 'AD': 300})

    def test_zero_source_spend_allows_custom_but_not_historical_share(self):
        data = one_week(('0', '0', '0', '0'))
        request = body(data)
        draft = budget_draft(data, request)
        self.assertTrue(all(a['currentShare'] is None and a['changeRate'] is None for a in draft['allocations']))
        with self.assertRaises(DataError):
            budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='100', mode='historical_share'))

    def test_stale_version_and_unknown_top_level_fields_are_rejected(self):
        for changes in [dict(datasetId='stale'), dict(locked=True), dict(objective='roi'), dict(predictRevenue=True)]:
            with self.subTest(changes=changes), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, **changes))

    def test_same_bytes_reparsed_in_another_year_reject_old_id_even_without_period(self):
        raw = payload(source_rows())
        older = PeriodDataset.from_tsv(raw, 'synthetic-version.tsv', **{**METADATA, 'year': 2025})
        current = PeriodDataset.from_tsv(raw, 'synthetic-version.tsv', **METADATA)
        request = body(older)
        self.assertNotIn('period', request)
        with self.assertRaises(DataError):
            budget_draft(current, request)
        valid = budget_draft(current, body(current))
        self.assertEqual(valid['sourcePeriod'], {'start': '2026-01-05', 'end': '2026-01-11'})
        self.assertTrue(valid['checks']['arithmeticReady'])

    def test_unknown_duplicate_and_extra_allocation_fields_are_rejected(self):
        for allocations in [[dict(channel='missing', amount='1')],
                            [dict(channel='AD', amount='1'), dict(channel='AD', amount='2')],
                            [dict(channel='AD', amount='1', locked=True)],
                            [dict(channel='AD')], [], 'invalid']:
            if allocations == []:
                continue
            with self.subTest(allocations=allocations), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, allocations=allocations))

    def test_invalid_amount_types_precision_and_nonfinite_values_are_rejected(self):
        for value in [None, True, [], {}, '-1', '1.001', '1e2', 'NaN', float('nan'), 'Infinity',
                      float('inf'), '1000000000.01', '9' * 21, '0']:
            with self.subTest(value=value), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, totalBudget=value))
        for value in [None, True, '-0.01', '0.001', float('inf')]:
            with self.subTest(allocation=value), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, allocations=[dict(channel='AD', amount=value)]))

    def test_mode_must_be_explicit_and_historical_cannot_mix_custom_allocations(self):
        for mode in [None, 'optimized', '']:
            with self.subTest(mode=mode), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, mode=mode))
        with self.assertRaises(DataError):
            budget_draft(self.data, body(self.data, mode='historical_share'))

    def test_limit_and_change_input_validation(self):
        for limits in [[dict(channel='unknown', maxAmount='1')],
                       [dict(channel='AD', maxAmount='1'), dict(channel='AD', maxAmount='2')],
                       [dict(channel='AD', maxAmount='-1')], [dict(channel='AD', maxAmount='1', extra=1)], {}]:
            with self.subTest(limits=limits), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, limits=limits))
        for value in [True, -0.01, 1.01, 'NaN', 'Infinity', {}, []]:
            with self.subTest(maxChange=value), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, maxChange=value))

    def test_only_single_complete_source_period_can_be_drafted(self):
        multi = dataset()
        with self.assertRaises(DataError):
            budget_draft(multi, body(multi))
        for changes in [dict(period=dict(start='2026-01-06', end='2026-01-11')),
                        dict(period=dict(start='2026-01-05', end='2026-01-11', future=True)),
                        dict(filters=dict(start='2026-01-06', end='2026-01-11')),
                        dict(filters=dict(start='2026-02-02', end='2026-02-08'))]:
            with self.subTest(changes=changes), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, **changes))
        draft = budget_draft(self.data, body(self.data, period=dict(start='2026-01-05', end='2026-01-11')))
        self.assertEqual(draft['period'], ['2026-01-05', '2026-01-11'])

    def test_filtered_scope_only_accepts_selected_tool_allocations(self):
        draft = budget_draft(self.data, body(self.data, filters=dict(channel='AD'),
                                            totalBudget='20.02', allocations=[dict(channel='AD', amount='20.02')]))
        self.assertEqual(draft['scope'], {'channel': 'AD'})
        self.assertEqual(len(draft['allocations']), 1)
        self.assertEqual(draft['evidence']['provenance']['sourceRows'], [3])
        with self.assertRaises(DataError):
            budget_draft(self.data, body(self.data, filters=dict(channel='AD')))

    def test_generic_and_unknown_currency_cannot_be_promoted(self):
        generic = Dataset()
        with self.assertRaises(DataError):
            budget_draft(generic, body(generic))
        data = one_week()
        data.contract = dict(data.contract, currency='UNKNOWN')
        with self.assertRaises(DataError):
            budget_draft(data, body(data))

    def test_missing_attribution_caveats_and_execution_locks_remain(self):
        draft = budget_draft(self.data, body(self.data))
        self.assertTrue(draft['requiresHumanReview'])
        self.assertFalse(draft['executed'])
        self.assertFalse(draft['predictsRevenue'])
        self.assertFalse(draft['optimizeUnlocked'])
        self.assertEqual(draft['status'], 'draft')
        self.assertTrue(any('覆盖不完整' in warning for warning in draft['warnings']))
        self.assertTrue(any('归因窗口' in warning for warning in draft['warnings']))
        self.assertNotIn('estimatedRevenue', draft)
        self.assertNotIn('expectedLift', draft)
        with self.assertRaises(DataError):
            self.data.optimize(100, 'balanced', .2)

    def test_budget_and_request_remain_unchanged_and_json_is_finite(self):
        request = body(self.data)
        before_data = copy.deepcopy(self.data.__dict__)
        before_request = copy.deepcopy(request)
        draft = budget_draft(self.data, request)
        json.dumps(draft, ensure_ascii=False, allow_nan=False)
        self.assertEqual(self.data.__dict__, before_data)
        self.assertEqual(request, before_request)


def complete_planning(start='2030-02-04', end='2030-02-10'):
    return dict(targetPeriod=dict(start=start, end=end), objective='合成测试：核对目标期金额',
                basisNote='独立合成源期间；按人工确认的工具费用起草。', reviewOwner='合成复核角色')


class BudgetPlanningTests(unittest.TestCase):
    def setUp(self):
        self.data = one_week()

    def test_future_target_period_is_separate_from_source_and_evidence(self):
        request = body(self.data, period=dict(start='2026-01-05', end='2026-01-11'),
                       planning=complete_planning())
        draft = budget_draft(self.data, request)
        self.assertEqual(draft['period'], ['2026-01-05', '2026-01-11'])
        self.assertEqual(draft['sourcePeriod'], {'start': '2026-01-05', 'end': '2026-01-11'})
        self.assertEqual(draft['targetPeriod'], request['planning']['targetPeriod'])
        self.assertEqual(draft['planning'], request['planning'])
        self.assertEqual(draft['evidence']['provenance']['sourceRows'], [2, 3, 4, 5])
        self.assertTrue(draft['planningReadiness']['readyForReview'])
        self.assertEqual(draft['planningReadiness']['missing'], [])
        self.assertEqual(draft['periodComparison']['status'], 'same_duration')
        self.assertEqual(draft['status'], 'draft')
        self.assertTrue(draft['requiresHumanReview'])
        self.assertFalse(draft['executed'])
        self.assertFalse(draft['optimizeUnlocked'])
        self.assertFalse(draft['predictsRevenue'])
        self.assertTrue(any('复核人文字不是审批' in warning for warning in draft['warnings']))

    def test_omitted_target_is_unknown_never_implicitly_source_period(self):
        draft = budget_draft(self.data, body(self.data))
        self.assertIsNone(draft['targetPeriod'])
        self.assertIsNone(draft['planning']['targetPeriod'])
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertFalse(draft['planningReadiness']['readyForReview'])
        self.assertEqual(set(draft['planningReadiness']['missing']),
                         {'targetPeriod.start', 'targetPeriod.end', 'objective', 'basisNote', 'reviewOwner'})
        self.assertEqual(draft['periodComparison']['status'], 'source_reference')
        self.assertIsNone(draft['periodComparison']['targetDays'])
        self.assertIsNone(draft['periodComparison']['sameDuration'])
        self.assertTrue(all(row['changeComparisonStatus'] == 'source_reference' for row in draft['allocations']))

    def test_empty_and_partial_metadata_remain_pending_and_preserve_partial_dates(self):
        for target in [None, {}, {'start': '', 'end': ''}]:
            draft = budget_draft(self.data, body(self.data, planning=dict(targetPeriod=target)))
            self.assertIsNone(draft['targetPeriod'])
            self.assertFalse(draft['planningReadiness']['readyForReview'])
        planning = complete_planning()
        planning['targetPeriod'] = {'start': '2030-02-04'}
        draft = budget_draft(self.data, body(self.data, planning=planning))
        self.assertEqual(draft['targetPeriod'], {'start': '2030-02-04', 'end': ''})
        self.assertEqual(draft['planningReadiness']['missing'], ['targetPeriod.end'])
        self.assertEqual(draft['periodComparison']['status'], 'source_reference')

    def test_metadata_whitespace_is_empty_and_multiline_basis_is_preserved(self):
        planning = dict(objective='   ', basisNote=' \n ', reviewOwner='', targetPeriod={})
        draft = budget_draft(self.data, body(self.data, planning=planning))
        self.assertEqual(draft['planning']['objective'], '')
        self.assertEqual(draft['planning']['basisNote'], '')
        planning = complete_planning()
        planning['basisNote'] = ' 第一段\n第二段 '
        draft = budget_draft(self.data, body(self.data, planning=planning))
        self.assertEqual(draft['planning']['basisNote'], '第一段\n第二段')

    def test_planning_unknown_fields_and_wrong_container_types_are_rejected(self):
        for planning in [None, True, 'text', [], dict(approved=True), dict(targetPeriod=dict(extra=True)),
                         dict(targetPeriod=[]), dict(targetPeriod='2030-02-04')]:
            with self.subTest(planning=planning), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, planning=planning))

    def test_planning_text_fields_enforce_type_length_and_control_characters(self):
        for field, maximum in [('objective', 180), ('basisNote', 1000), ('reviewOwner', 120)]:
            for value in [None, True, 1, [], {}, '字' * (maximum + 1), '坏\x00字']:
                with self.subTest(field=field, value=value), self.assertRaises(DataError):
                    budget_draft(self.data, body(self.data, planning={field: value}))
            draft = budget_draft(self.data, body(self.data, planning={field: '字' * maximum}))
            self.assertEqual(draft['planning'][field], '字' * maximum)
        with self.assertRaises(DataError):
            budget_draft(self.data, body(self.data, planning=dict(reviewOwner='第一行\n第二行')))

    def test_target_dates_are_explicit_valid_calendar_dates_and_ordered(self):
        for target in [dict(start='2030-02-30', end='2030-03-03'),
                       dict(start='2030-2-04', end='2030-02-10'),
                       dict(start='2030/02/04', end='2030-02-10'),
                       dict(start='2030-02-11', end='2030-02-10'),
                       dict(start=True, end='2030-02-10'),
                       dict(start=None), dict(end=[]), dict(start='2030-02-04TYPO')]:
            with self.subTest(target=target), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, planning=dict(targetPeriod=target)))
        draft = budget_draft(self.data, body(self.data, planning=complete_planning('2028-02-29', '2028-02-29')))
        self.assertEqual(draft['periodComparison']['targetDays'], 1)

    def test_different_duration_keeps_nominal_delta_but_suppresses_ratio_thresholds(self):
        request = dict(datasetId=self.data.dataset_id, totalBudget='200.20', mode='historical_share',
                       maxChange='0.1', planning=complete_planning('2030-02-04', '2030-02-17'))
        draft = budget_draft(self.data, request)
        self.assertEqual(draft['periodComparison']['sourceDays'], 7)
        self.assertEqual(draft['periodComparison']['targetDays'], 14)
        self.assertFalse(draft['periodComparison']['sameDuration'])
        self.assertEqual(draft['periodComparison']['status'], 'different_duration')
        self.assertTrue(all(a['changeRate'] is None and not a['maxChangeExceeded'] for a in draft['allocations']))
        self.assertTrue(all(a['changeComparisonStatus'] == 'different_duration' for a in draft['allocations']))
        self.assertTrue(all(a['changeCents'] == a['currentSpendCents'] for a in draft['allocations']))
        self.assertEqual(draft['checks']['violations'], [])
        self.assertEqual(draft['checks']['reviewFlags'], [])
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertFalse(draft['planningReadiness']['readyForReview'])  # reason still needed
        self.assertTrue(any('天数不同' in warning for warning in draft['warnings']))

    def test_same_duration_and_source_reference_retain_explicit_threshold_hint(self):
        for planning in [{}, complete_planning()]:
            draft = budget_draft(self.data, dict(datasetId=self.data.dataset_id, totalBudget='200.20',
                                                mode='historical_share', maxChange='.1', planning=planning))
            self.assertTrue(all(a['changeRate'] == 1 and a['maxChangeExceeded'] for a in draft['allocations']))
            self.assertTrue(draft['checks']['arithmeticReady'])
            self.assertTrue(draft['checks']['declaredLimitsSatisfied'])
            self.assertEqual(draft['checks']['violations'], [])
            self.assertEqual({v['type'] for v in draft['checks']['reviewFlags']}, {'historical_change_threshold_exceeded'})

    def test_same_duration_soft_threshold_can_be_review_ready_with_complete_reasons(self):
        allocations = [dict(channel=a['channel'], amount=str(Decimal(a['amount']) * 2),
                            reason='合成计划：已说明翻倍金额，待人工复核提示。')
                       for a in body(self.data)['allocations']]
        draft = budget_draft(self.data, body(self.data, totalBudget='200.20', allocations=allocations,
                                            maxChange='0.1', planning=complete_planning()))
        self.assertEqual(draft['periodComparison']['status'], 'same_duration')
        self.assertTrue(all(a['maxChangeExceeded'] for a in draft['allocations']))
        self.assertEqual(draft['checks']['violations'], [])
        self.assertEqual(len(draft['checks']['reviewFlags']), 4)
        self.assertTrue(draft['checks']['declaredLimitsSatisfied'])
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertTrue(draft['planningReadiness']['readyForReview'])
        self.assertEqual(draft['planningReadiness']['missing'], [])
        self.assertTrue(any('软提示' in warning for warning in draft['warnings']))
        self.assertTrue(draft['requiresHumanReview'])
        self.assertEqual(draft['status'], 'draft')
        self.assertFalse(draft['executed'])

    def test_changed_amounts_need_reasons_for_review_but_not_arithmetic(self):
        allocations = [dict(channel=a['channel'], amount=str(Decimal(a['amount']) * 2))
                       for a in body(self.data)['allocations']]
        request = body(self.data, totalBudget='200.20', allocations=allocations, planning=complete_planning())
        pending = budget_draft(self.data, request)
        self.assertTrue(pending['checks']['arithmeticReady'])
        self.assertFalse(pending['planningReadiness']['readyForReview'])
        self.assertEqual(set(pending['planningReadiness']['missing']),
                         {f'allocations.{a["channel"]}.reason' for a in allocations})
        self.assertTrue(all(a['requiresReason'] and a['reasonMissing'] for a in pending['allocations']))
        for allocation in allocations:
            allocation['reason'] = '合成目标期人工确认的金额；并非收益预测。'
        ready = budget_draft(self.data, request)
        self.assertTrue(ready['planningReadiness']['readyForReview'])
        self.assertEqual({a['reason'] for a in ready['allocations']}, {'合成目标期人工确认的金额；并非收益预测。'})

    def test_declared_constraint_needs_reason_even_when_amount_is_unchanged(self):
        request = body(self.data, planning=complete_planning(), limits=[dict(channel='AD', minAmount='0')])
        draft = budget_draft(self.data, request)
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertEqual(draft['planningReadiness']['missing'], ['allocations.AD.reason'])
        request['allocations'][1]['reason'] = '保留人工声明的最低费用范围。'
        draft = budget_draft(self.data, request)
        self.assertTrue(draft['planningReadiness']['readyForReview'])

    def test_reason_is_optional_for_unchanged_unconstrained_amount_and_preserves_text(self):
        request = body(self.data, planning=complete_planning())
        request['allocations'][0]['reason'] = ' 第一段依据\n第二段核对 '
        draft = budget_draft(self.data, request)
        item = next(a for a in draft['allocations'] if a['channel'] == '豆荚')
        self.assertEqual(item['reason'], '第一段依据\n第二段核对')
        self.assertFalse(item['requiresReason'])
        self.assertTrue(draft['planningReadiness']['readyForReview'])
        for value in [None, True, 2, [], {}, '字' * 501, '坏\x00理由']:
            request['allocations'][0]['reason'] = value
            with self.subTest(reason=value), self.assertRaises(DataError):
                budget_draft(self.data, request)

    def test_constraint_absence_never_claims_verified_business_clearance(self):
        draft = budget_draft(self.data, body(self.data, planning=complete_planning()))
        self.assertTrue(draft['planningReadiness']['readyForReview'])
        self.assertTrue(any('未声明金额约束不等于实际没有约束' in warning for warning in draft['warnings']))
        self.assertTrue(any('库存' in warning and '授权' in warning and '审批' in warning for warning in draft['warnings']))

    def test_extended_request_and_data_are_not_mutated(self):
        request = body(self.data, planning=complete_planning(),
                       limits=[dict(channel='AD', minAmount='10', maxAmount='30', fixedAmount='20.02')])
        request['allocations'][1]['reason'] = '合成人工固定费。'
        before_request = copy.deepcopy(request)
        before_data = copy.deepcopy(self.data.__dict__)
        draft = budget_draft(self.data, request)
        self.assertEqual(request, before_request)
        self.assertEqual(self.data.__dict__, before_data)
        json.dumps(draft, ensure_ascii=False, allow_nan=False)


class BudgetAmountConstraintTests(unittest.TestCase):
    def setUp(self):
        self.data = one_week()

    def test_custom_minimum_and_fixed_mismatches_are_explicit_violations(self):
        draft = budget_draft(self.data, body(self.data, limits=[dict(channel='AD', minAmount='21'),
                                                               dict(channel='合约', fixedAmount='31')]))
        tools = {a['channel']: a for a in draft['allocations']}
        self.assertEqual(tools['AD']['lowerLimitCents'], 2100)
        self.assertEqual(tools['AD']['lowerLimit'], 21)
        self.assertTrue(tools['AD']['belowMinimum'])
        self.assertEqual(tools['合约']['fixedAmountCents'], 3100)
        self.assertTrue(tools['合约']['fixedMismatch'])
        self.assertEqual({v['type'] for v in draft['checks']['violations']}, {'minimum_limit_not_met', 'fixed_amount_mismatch'})
        self.assertTrue(all(v['message'] and isinstance(v['limitCents'], int) for v in draft['checks']['violations']))
        self.assertFalse(draft['checks']['arithmeticReady'])
        self.assertIn('amountConstraints', draft['planningReadiness']['missing'])

    def test_unassigned_fixed_zero_stays_unknown_not_automatically_filled(self):
        draft = budget_draft(self.data, body(self.data, allocations=[],
                                            limits=[dict(channel='AD', minAmount='0', fixedAmount='0', maxAmount='0')]))
        item = next(a for a in draft['allocations'] if a['channel'] == 'AD')
        self.assertEqual(item['fixedAmountCents'], 0)
        self.assertEqual(item['lowerLimitCents'], 0)
        self.assertIsNone(item['amountCents'])
        self.assertIsNone(item['belowMinimum'])
        self.assertIsNone(item['fixedMismatch'])
        self.assertFalse(item['assigned'])
        self.assertEqual(draft['checks']['unverifiedConstraintChannels'], ['AD'])
        self.assertFalse(draft['checks']['declaredLimitsSatisfied'])

    def test_assigned_zero_satisfies_fixed_zero_distinct_from_unassigned(self):
        draft = budget_draft(self.data, body(self.data, allocations=[dict(channel='AD', amount='0', reason='人工明确不分配。')],
                                            limits=[dict(channel='AD', minAmount='0', fixedAmount='0', maxAmount='0')]))
        item = next(a for a in draft['allocations'] if a['channel'] == 'AD')
        self.assertEqual(item['amountCents'], 0)
        self.assertTrue(item['assigned'])
        self.assertFalse(item['fixedMismatch'])
        self.assertFalse(item['belowMinimum'])
        self.assertEqual(draft['checks']['unverifiedConstraintChannels'], [])
        self.assertTrue(draft['checks']['declaredLimitsSatisfied'])

    def test_missing_constraints_are_null_and_not_invented_zero_limits(self):
        draft = budget_draft(self.data, body(self.data))
        self.assertTrue(all(a['lowerLimitCents'] is None and a['fixedAmountCents'] is None
                            and a['upperLimitCents'] is None for a in draft['allocations']))

    def test_constraints_enforce_unknown_duplicate_missing_amount_and_range_rules(self):
        invalid = [dict(channel='AD'), dict(channel='AD', minAmount='2', maxAmount='1'),
                   dict(channel='AD', minAmount='2', fixedAmount='1'),
                   dict(channel='AD', fixedAmount='2', maxAmount='1'),
                   dict(channel='AD', minAmount=None), dict(channel='AD', maxAmount=True),
                   dict(channel='AD', fixedAmount='0.001'), dict(channel='AD', minAmount='-1'),
                   dict(channel='AD', fixedAmount='1', approved=True), dict(channel='unknown', minAmount='0')]
        for limit in invalid:
            with self.subTest(limit=limit), self.assertRaises(DataError):
                budget_draft(self.data, body(self.data, limits=[limit]))
        with self.assertRaises(DataError):
            budget_draft(self.data, body(self.data, limits=[dict(channel='AD', minAmount='0'), dict(channel='AD', fixedAmount='1')]))

    def test_all_constraint_amount_fields_share_strict_currency_precision(self):
        for field in ['minAmount', 'maxAmount', 'fixedAmount']:
            for value in [None, True, [], {}, '-1', '1.001', '1e2', 'NaN', float('nan'), float('inf'), '1000000000.01']:
                with self.subTest(field=field, value=value), self.assertRaises(DataError):
                    budget_draft(self.data, body(self.data, limits=[dict(channel='AD', **{field: value})]))

    def test_reserved_minimum_fixed_and_cap_conserve_budget_with_expected_allocation(self):
        data = one_week(('1', '1', '1', '1'))
        draft = budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='100', mode='historical_share',
                                       limits=[dict(channel='AD', minAmount='20'), dict(channel='合约', fixedAmount='30'),
                                               dict(channel='粉条', maxAmount='10')]))
        self.assertEqual({a['channel']: a['amountCents'] for a in draft['allocations']},
                         {'AD': 4000, '合约': 3000, '粉条': 1000, '豆荚': 2000})
        self.assertEqual(draft['allocatedCents'], 10000)
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertTrue(draft['checks']['declaredLimitsSatisfied'])
        self.assertFalse(draft['planningReadiness']['readyForReview'])
        self.assertTrue(all(not a['belowMinimum'] and not a['fixedMismatch'] and not a['overLimit'] for a in draft['allocations']))

    def test_cap_saturation_repeats_without_exceeding_caps(self):
        data = dataset([line(channel='AD', spend='10'), line(channel='豆荚', spend='1'), line(channel='合约', spend='1')])
        draft = budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='100', mode='historical_share',
                                       limits=[dict(channel='AD', maxAmount='3'), dict(channel='豆荚', maxAmount='20')]))
        self.assertEqual({a['channel']: a['amountCents'] for a in draft['allocations']},
                         {'AD': 300, '豆荚': 2000, '合约': 7700})
        self.assertTrue(draft['checks']['arithmeticReady'])

    def test_capped_integer_remainders_are_deterministic_and_exact(self):
        data = one_week(('1', '1', '1', '1'))
        request = dict(datasetId=data.dataset_id, totalBudget='0.05', mode='historical_share',
                       limits=[dict(channel='AD', minAmount='0.01'), dict(channel='合约', fixedAmount='0.01'),
                               dict(channel='粉条', maxAmount='0.01')])
        first = budget_draft(data, request)
        second = budget_draft(data, request)
        self.assertEqual(first, second)
        self.assertEqual({a['channel']: a['amountCents'] for a in first['allocations']},
                         {'AD': 2, '合约': 1, '粉条': 1, '豆荚': 1})
        self.assertEqual(sum(a['amountCents'] for a in first['allocations']), 5)

    def test_cap_only_and_fixed_zero_exclude_tool_from_remainder(self):
        data = one_week(('1', '1', '1', '1'))
        for field in ['maxAmount', 'fixedAmount']:
            draft = budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='4', mode='historical_share',
                                           limits=[dict(channel='AD', **{field: '0'})]))
            self.assertEqual({a['channel']: a['amountCents'] for a in draft['allocations']},
                             {'AD': 0, '合约': 134, '粉条': 133, '豆荚': 133})
            self.assertTrue(draft['checks']['arithmeticReady'])

    def test_infeasible_minimum_fixed_or_cap_sum_is_rejected(self):
        cases = [[dict(channel='AD', fixedAmount='1.01')], [dict(channel='AD', minAmount='1.01')],
                 [dict(channel='AD', minAmount='0.60'), dict(channel='合约', fixedAmount='0.60')],
                 [dict(channel=c, maxAmount='0') for c in ('AD', '合约', '粉条', '豆荚')],
                 [dict(channel=c, fixedAmount='0.20') for c in ('AD', '合约', '粉条', '豆荚')]]
        for limits in cases:
            with self.subTest(limits=limits), self.assertRaises(DataError):
                budget_draft(self.data, dict(datasetId=self.data.dataset_id, totalBudget='1', mode='historical_share', limits=limits))

    def test_zero_weight_remaining_tools_require_custom_not_invented_equal_split(self):
        data = one_week(('0', '1', '0', '0'))
        for limit in [dict(channel='AD', fixedAmount='0.50'), dict(channel='AD', maxAmount='0.50')]:
            with self.subTest(limit=limit), self.assertRaisesRegex(DataError, '历史消耗均为零'):
                budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='1', mode='historical_share', limits=[limit]))

    def test_zero_weight_tool_receives_declared_reserve_only(self):
        data = one_week(('0', '1', '0', '0'))
        draft = budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='1', mode='historical_share',
                                       limits=[dict(channel='豆荚', minAmount='0.25')]))
        self.assertEqual({a['channel']: a['amountCents'] for a in draft['allocations']},
                         {'AD': 75, '豆荚': 25, '合约': 0, '粉条': 0})

    def test_fully_reserved_fixed_amounts_do_not_need_fabricated_history_weights(self):
        data = one_week(('0', '0', '0', '0'))
        draft = budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='4', mode='historical_share',
                                       limits=[dict(channel=c, fixedAmount='1') for c in ('AD', '合约', '粉条', '豆荚')]))
        self.assertTrue(draft['checks']['arithmeticReady'])
        self.assertEqual(sum(a['amountCents'] for a in draft['allocations']), 400)
        self.assertTrue(all(a['currentShare'] is None for a in draft['allocations']))
        self.assertFalse(draft['planningReadiness']['readyForReview'])

    def test_many_feasible_constraint_sets_preserve_cents_bounds_and_fixed_values(self):
        rng = random.Random(47)
        for _ in range(40):
            limits, minimum_total, maximum_total = [], 0, 0
            for channel in ['AD', '合约', '粉条', '豆荚']:
                minimum, maximum = rng.randrange(0, 20), rng.randrange(20, 101)
                limit = dict(channel=channel, minAmount=f'{minimum / 100:.2f}', maxAmount=f'{maximum / 100:.2f}')
                if rng.randrange(3) == 0:
                    fixed = rng.randrange(minimum, maximum + 1)
                    limit['fixedAmount'] = f'{fixed / 100:.2f}'
                    minimum_total += fixed
                    maximum_total += fixed
                else:
                    minimum_total += minimum
                    maximum_total += maximum
                limits.append(limit)
            total = rng.randrange(max(minimum_total, 1), maximum_total + 1)
            draft = budget_draft(self.data, dict(datasetId=self.data.dataset_id, totalBudget=f'{total / 100:.2f}',
                                                mode='historical_share', limits=limits))
            self.assertEqual(sum(a['amountCents'] for a in draft['allocations']), total)
            self.assertTrue(draft['checks']['arithmeticReady'])
            for allocation in draft['allocations']:
                self.assertGreaterEqual(allocation['amountCents'], allocation['lowerLimitCents'])
                self.assertLessEqual(allocation['amountCents'], allocation['upperLimitCents'])
                if allocation['fixedAmountCents'] is not None:
                    self.assertEqual(allocation['amountCents'], allocation['fixedAmountCents'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
