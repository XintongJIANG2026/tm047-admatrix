"""Synthetic, independently checked budget comparison invariants only."""
from __future__ import annotations

import copy
import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core import DataError
from decision_tools import budget_draft
from budget_scenarios import MAX_SAFE_CENTS, compare_budget_scenarios
from test_decision_tools import body, one_week


def scenario(result, identifier):
    return next(item for item in result['scenarios'] if item['id'] == identifier)


def amounts(plan):
    return {row['channel']: row['amountCents'] for row in plan['allocations']}


class BudgetScenarioTests(unittest.TestCase):
    def setUp(self):
        self.data = one_week()

    def draft(self, **changes):
        return budget_draft(self.data, body(self.data, **changes))

    def test_actual_draft_output_is_immutable_serializable_and_certified(self):
        draft = self.draft()
        before = copy.deepcopy(draft)
        result = compare_budget_scenarios(draft)
        self.assertEqual(draft, before)
        json.dumps(result, ensure_ascii=False, allow_nan=False)
        self.assertEqual(result['status'], 'available')
        self.assertFalse(result['predictsRevenue'])
        self.assertFalse(result['executed'])
        self.assertEqual(result['datasetId'], draft['datasetId'])
        self.assertEqual(result['evidence'], draft['evidence'])
        self.assertEqual(len(result['scenarios']), 3)
        for plan in result['scenarios']:
            self.assertEqual(plan['status'], 'available')
            cert = plan['certificate']
            self.assertEqual(cert['sumCents'], result['totalBudgetCents'])
            self.assertEqual(cert['balanceCents'], 0)
            self.assertTrue(cert['sameTotal'] and cert['sameConstraints'] and cert['boundsSatisfied'])
            self.assertEqual(cert['constraintSetId'], result['constraintSetId'])
        self.assertEqual(scenario(result, 'current')['comparisonWithCurrent']['turnoverCents'], 0)
        self.assertEqual(scenario(result, 'historical_share')['comparisonWithCurrent']['turnoverCents'], 0)

    def test_fixed_minimum_cap_and_zero_cap_apply_to_every_reference(self):
        draft = self.draft(allocations=[dict(channel='豆荚', amount='10'), dict(channel='AD', amount='0'),
                                       dict(channel='合约', amount='60.10'), dict(channel='粉条', amount='30')],
                           limits=[dict(channel='豆荚', fixedAmount='10', minAmount='10', maxAmount='10'),
                                   dict(channel='AD', maxAmount='0'), dict(channel='合约', minAmount='60'),
                                   dict(channel='粉条', maxAmount='30')])
        result = compare_budget_scenarios(draft)
        for plan in result['scenarios']:
            by_tool = {row['channel']: row for row in plan['allocations']}
            self.assertEqual(by_tool['豆荚']['amountCents'], 1000)
            self.assertEqual(by_tool['豆荚']['activeConstraints'], ['fixed', 'lower', 'upper'])
            self.assertEqual(by_tool['豆荚']['lowerHeadroomCents'], 0)
            self.assertEqual(by_tool['豆荚']['upperHeadroomCents'], 0)
            self.assertEqual(by_tool['AD']['amountCents'], 0)
            self.assertIn('upper', by_tool['AD']['activeConstraints'])
            self.assertGreaterEqual(by_tool['合约']['amountCents'], 6000)
            self.assertLessEqual(by_tool['粉条']['amountCents'], 3000)

    def test_equal_reference_reserves_minimums_before_equal_remainder(self):
        draft = self.draft(totalBudget='100',
                           allocations=[dict(channel='AD', amount='80'), dict(channel='合约', amount='10'),
                                        dict(channel='粉条', amount='5'), dict(channel='豆荚', amount='5')],
                           limits=[dict(channel='AD', minAmount='80')])
        result = compare_budget_scenarios(draft)
        self.assertEqual(amounts(scenario(result, 'equal_share')),
                         {'AD': 8500, '合约': 500, '粉条': 500, '豆荚': 500})

    def test_three_cents_and_deterministic_ties(self):
        data = one_week(('1', '1', '1', '1'))
        draft = budget_draft(data, dict(datasetId=data.dataset_id, totalBudget='0.03', mode='historical_share'))
        result = compare_budget_scenarios(draft)
        for plan in result['scenarios']:
            self.assertEqual([row['amountCents'] for row in plan['allocations']], [1, 1, 1, 0])
        reordered = copy.deepcopy(draft)
        reordered['allocations'].reverse()
        self.assertEqual(compare_budget_scenarios(reordered), result)

    def test_turnover_uses_half_l1_and_hhi_has_exact_fraction(self):
        result = compare_budget_scenarios(self.draft())
        equal = scenario(result, 'equal_share')
        current = amounts(scenario(result, 'current'))
        proposed = amounts(equal)
        expected_turnover = sum(max(proposed[c] - current[c], 0) for c in current)
        self.assertEqual(equal['comparisonWithCurrent']['turnoverCents'], expected_turnover)
        self.assertAlmostEqual(equal['comparisonWithCurrent']['turnoverShare'], expected_turnover / 10010)
        for delta in equal['comparisonWithCurrent']['deltas']:
            self.assertEqual(delta['deltaCents'], proposed[delta['channel']] - current[delta['channel']])
            self.assertAlmostEqual(delta['shareDelta'], delta['deltaCents'] / 10010)
        self.assertEqual(int(equal['hhiFraction']['numerator']), sum(a * a for a in proposed.values()))
        self.assertEqual(int(equal['hhiFraction']['denominator']), 10010 * 10010)
        self.assertAlmostEqual(equal['hhi'], sum((a / 10010) ** 2 for a in proposed.values()))

    def test_zero_or_missing_history_is_unavailable_without_inventing_weights(self):
        for value, code in [(0, 'zero_historical_weights'), (None, 'historical_weights_unavailable'),
                            (True, 'historical_weights_unavailable'), ('100', 'historical_weights_unavailable')]:
            draft = self.draft()
            for row in draft['allocations']:
                row['currentSpendCents'] = value
            result = compare_budget_scenarios(draft)
            self.assertEqual(result['status'], 'available')
            history = scenario(result, 'historical_share')
            self.assertEqual(history['status'], 'unavailable')
            self.assertEqual(history['reasonCodes'], [code])
            self.assertIsNone(history['allocations'])
            self.assertIsNone(history['hhi'])
            self.assertEqual(scenario(result, 'equal_share')['status'], 'available')

    def test_exhausted_positive_history_does_not_fill_zero_weight_tools(self):
        draft = self.draft(limits=[dict(channel='AD', maxAmount='20.02')])
        for row in draft['allocations']:
            row['currentSpendCents'] = 1 if row['channel'] == 'AD' else 0
        result = compare_budget_scenarios(draft)
        history = scenario(result, 'historical_share')
        self.assertEqual(history['status'], 'unavailable')
        self.assertEqual(history['reasonCodes'], ['historical_reference_unallocatable'])
        self.assertEqual(scenario(result, 'equal_share')['status'], 'available')

    def test_fully_locked_zero_history_remains_an_unavailable_history_reference(self):
        draft = self.draft(limits=[dict(channel=c, fixedAmount=a) for c, a in
                                  [('豆荚', '10.01'), ('AD', '20.02'), ('合约', '30.03'), ('粉条', '40.04')]])
        for row in draft['allocations']:
            row['currentSpendCents'] = 0
        result = compare_budget_scenarios(draft)
        self.assertEqual(scenario(result, 'historical_share')['status'], 'unavailable')
        self.assertEqual(amounts(scenario(result, 'equal_share')), amounts(scenario(result, 'current')))

    def test_unready_draft_never_gets_repaired(self):
        for draft in [self.draft(allocations=[]), self.draft(totalBudget='1'),
                      self.draft(limits=[dict(channel='AD', maxAmount='1')])]:
            result = compare_budget_scenarios(draft)
            self.assertEqual(result['status'], 'unavailable')
            self.assertTrue(result['message'])
            for plan in result['scenarios']:
                self.assertEqual(plan['status'], 'unavailable')
                self.assertIsNone(plan['allocations'])

    def test_independent_check_rejects_tampered_ready_flag_or_unknown_amount(self):
        for kind in ('sum', 'bounds', 'missing', 'float'):
            draft = self.draft()
            if kind == 'sum':
                draft['allocations'][0]['amountCents'] += 1
            elif kind == 'bounds':
                draft['allocations'][0]['upperLimitCents'] = 0
            else:
                draft['allocations'][0]['amountCents'] = None if kind == 'missing' else 2.0
            result = compare_budget_scenarios(draft)
            self.assertEqual(result['status'], 'unavailable')
            self.assertEqual(result['scenarios'][0]['reasonCodes'], ['draft_certificate_failed'])

    def test_malformed_or_unsafe_inputs_raise_data_error(self):
        for value in [None, True, -1, 0, 1.0, float('inf'), MAX_SAFE_CENTS + 1, '100']:
            draft = self.draft()
            draft['totalBudgetCents'] = value
            with self.subTest(value=value), self.assertRaises(DataError):
                compare_budget_scenarios(draft)
        for value in [True, -1, 1.0, MAX_SAFE_CENTS + 1]:
            draft = self.draft()
            draft['allocations'][0]['upperLimitCents'] = value
            with self.subTest(limit=value), self.assertRaises(DataError):
                compare_budget_scenarios(draft)
        draft = self.draft()
        draft['allocations'].append(copy.deepcopy(draft['allocations'][0]))
        with self.assertRaises(DataError):
            compare_budget_scenarios(draft)

    def test_near_browser_safe_limit_keeps_cent_and_fraction_integers_exact(self):
        draft = self.draft()
        draft['totalBudgetCents'] = MAX_SAFE_CENTS
        for index, row in enumerate(draft['allocations']):
            row['amountCents'] = MAX_SAFE_CENTS if index == 0 else 0
        result = compare_budget_scenarios(draft)
        for plan in result['scenarios']:
            self.assertEqual(sum(amounts(plan).values()), MAX_SAFE_CENTS)
            self.assertLessEqual(plan['comparisonWithCurrent']['turnoverCents'], MAX_SAFE_CENTS)
            self.assertGreaterEqual(plan['hhi'], 0)
            self.assertLessEqual(plan['hhi'], 1)
        self.assertEqual(scenario(result, 'current')['hhi'], 1)
        json.dumps(result, allow_nan=False)

    def test_random_feasible_inputs_keep_all_reference_constraints(self):
        rng = random.Random(20261102)
        template = self.draft()
        for _ in range(120):
            draft = copy.deepcopy(template)
            for row in draft['allocations']:
                amount = rng.randrange(0, 10000)
                row.update(amountCents=amount, currentSpendCents=rng.randrange(0, 10000),
                           lowerLimitCents=rng.randrange(amount + 1),
                           upperLimitCents=amount + rng.randrange(0, 10000),
                           fixedAmountCents=amount if rng.randrange(4) == 0 else None)
            draft['totalBudgetCents'] = sum(row['amountCents'] for row in draft['allocations'])
            result = compare_budget_scenarios(draft)
            self.assertEqual(result['status'], 'available')
            limits = {row['channel']: row for row in draft['allocations']}
            for plan in result['scenarios']:
                if plan['status'] == 'unavailable':
                    self.assertEqual(plan['id'], 'historical_share')
                    continue
                self.assertEqual(sum(amounts(plan).values()), draft['totalBudgetCents'])
                for channel, amount in amounts(plan).items():
                    self.assertGreaterEqual(amount, limits[channel]['lowerLimitCents'])
                    self.assertLessEqual(amount, limits[channel]['upperLimitCents'])
                    if limits[channel]['fixedAmountCents'] is not None:
                        self.assertEqual(amount, limits[channel]['fixedAmountCents'])


if __name__ == '__main__':
    unittest.main()
