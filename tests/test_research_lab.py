import copy
import math
import unittest
from research_lab import ACTIONS, INITIAL, StaticPolicy, available, evaluate, feasible, interval, promotion_gate, randomized_change_effect, synthetic_trial, train


class ResearchLabTests(unittest.TestCase):
    def test_randomized_declared_design_is_required(self):
        with self.assertRaises(ValueError):randomized_change_effect(synthetic_trial(1))
    def test_missing_duplicate_and_nonfinite_inputs_fail_closed(self):
        for mutation in ('missing','duplicate','nan','small'):
            rows=synthetic_trial(1)
            if mutation=='missing':rows[0]['post']=None
            if mutation=='duplicate':rows[1]['unit']=rows[0]['unit']
            if mutation=='nan':rows[0]['post']=math.nan
            if mutation=='small':rows=rows[:10]
            with self.assertRaises(ValueError):randomized_change_effect(rows,randomized=True)
    def test_planted_constant_change_has_exact_effect(self):
        rows=[dict(unit=str(i),assignment=i%2,pre=100+i,post=100+i+3+8*(i%2)) for i in range(60)]
        result=randomized_change_effect(rows,randomized=True)
        self.assertEqual(result['estimate'],8)
        self.assertEqual(result['low'],8)
        self.assertEqual(result['high'],8)
    def test_action_mask_enforces_budget_cap_minimum_and_turnover(self):
        for i in range(len(ACTIONS)):
            allowed=available(i)
            self.assertIn(i,allowed)
            self.assertTrue(all(feasible(ACTIONS[i],ACTIONS[j]) for j in allowed))
        self.assertFalse(feasible((4,3,3),(10,0,0)))
    def test_training_and_evaluation_are_reproducible(self):
        a,ca=train(11,.18,episodes=50);b,cb=train(11,.18,episodes=50)
        self.assertEqual(a.q,b.q);self.assertEqual(ca,cb)
        x=evaluate(a,[30000,30001,30002]);self.assertEqual(x,evaluate(b,[30000,30001,30002]))
        self.assertEqual(sum(r['violations'] for r in x),0)
    def test_gate_requires_paired_seeds_and_never_promotes_automatically(self):
        baseline=evaluate(StaticPolicy(INITIAL),[30000,30001,30002])
        candidate=copy.deepcopy(baseline)
        for r in candidate:r['utility']+=2
        self.assertFalse(promotion_gate(candidate,baseline)['eligibleForHumanReview'])
        gate=promotion_gate(candidate,baseline,semantic_regressions=0)
        self.assertTrue(gate['eligibleForHumanReview']);self.assertFalse(gate['productionChanged'])
        self.assertTrue(gate['humanApprovalRequired'])
        self.assertFalse(promotion_gate(candidate,baseline,semantic_regressions=1)['eligibleForHumanReview'])
        candidate[0]['violations']=1
        self.assertFalse(promotion_gate(candidate,baseline)['eligibleForHumanReview'])
        candidate[0]['seed']=9
        with self.assertRaises(ValueError):promotion_gate(candidate,baseline)
    def test_negative_delta_keeps_baseline(self):
        rows=evaluate(StaticPolicy(INITIAL),[30000,30001,30002])
        self.assertEqual(promotion_gate(rows,rows)['status'],'rejected_keep_baseline')


if __name__=='__main__':unittest.main()
