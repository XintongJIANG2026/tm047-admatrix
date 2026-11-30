import copy
import json
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))

from policy_evolution import (ACTIONS, ALLOCATIONS, INITIAL, MASK, EnsembleModel, Planner, SandboxArchive,
                              Static, batch_features, environment_step, evaluate, gate, initial_state,
                              paired, true_transition)


class PolicyEvolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _,cls.batch=evaluate(None,range(911000,911008),collect=True)
        cls.model=EnsembleModel.fit(cls.batch,7,'unit-test')

    def test_history_changes_reward_and_future_state(self):
        cold=initial_state(0);warm=cold.copy();warm[0]=2.
        action=ALLOCATIONS[INITIAL:INITIAL+1]
        a=true_transition(cold[None,:],action)[0];b=true_transition(warm[None,:],action)[0]
        self.assertGreater(b[4],a[4]);self.assertGreater(b[0],a[0])

    def test_learning_and_prediction_cannot_read_true_environment(self):
        with patch('policy_evolution.true_transition',side_effect=AssertionError('learner accessed simulator')):
            model=EnsembleModel.fit(self.batch,7,'unit-test')
            mean,spread=model.predict(self.batch['states'][:5],ALLOCATIONS[self.batch['actions'][:5]])
        self.assertEqual(mean.shape,(5,5));self.assertTrue(np.isfinite(spread).all())

    def test_fit_and_checkpoint_reload_are_reproducible(self):
        fitted=EnsembleModel.fit(self.batch,7,'unit-test')
        self.assertTrue(np.array_equal(self.model.weights,fitted.weights))
        restored=EnsembleModel(json.loads(json.dumps(self.model.checkpoint()))['weights'],'restored')
        expected=self.model.predict(self.batch['states'][:5],ALLOCATIONS[self.batch['actions'][:5]])
        actual=restored.predict(self.batch['states'][:5],ALLOCATIONS[self.batch['actions'][:5]])
        np.testing.assert_array_equal(expected[0],actual[0])

    def test_budget_mask_is_closed_under_all_planning_sequences(self):
        planner=Planner(self.model,horizon=4,population=12)
        for prev in range(len(ACTIONS)):
            plans=planner._sample(np.ones((4,len(ACTIONS))),prev,np.random.default_rng(prev))
            previous=np.full(len(plans),prev)
            for t in range(4):
                self.assertTrue(MASK[previous,plans[:,t]].all());previous=plans[:,t]
        for t in (0,5,11):
            action=planner.act(initial_state(0),t,123+t)
            self.assertTrue(MASK[INITIAL,action])

    def test_invalid_features_actions_and_terminal_step_are_rejected(self):
        for state,actions in [(np.ones((2,6)),np.ones((2,3))),
                              (np.full((1,7),np.nan),np.ones((1,3)))]:
            with self.assertRaises(ValueError):batch_features(state,actions)
        with self.assertRaises(ValueError):Planner(self.model).act(initial_state(0),12,1)
        bad=initial_state(0);bad[4]=9
        with self.assertRaises(ValueError):environment_step(bad,INITIAL,0,0.)

    def test_paired_evaluation_never_changes_environment_with_logging_actions(self):
        a=evaluate(Static(INITIAL),range(912000,912004))
        b,batch=evaluate(Static(INITIAL),range(912000,912004),collect=True,epsilon=0)
        self.assertEqual(a,b);self.assertTrue((batch['propensities']==1).all())
        self.assertTrue(all(r['violations']==0 for r in a))

    def test_gate_compares_strong_reference_and_incumbent(self):
        base=[dict(seed=i,utility=float(i),violations=0) for i in range(10)]
        improved=copy.deepcopy(base)
        for r in improved:r['utility']+=2
        passed=gate(improved,base,base)
        self.assertTrue(passed['accepted']);self.assertFalse(passed['productionChanged'])
        stronger=copy.deepcopy(improved)
        for r in stronger:r['utility']+=1
        self.assertFalse(gate(improved,base,stronger)['accepted'])
        improved[0]['violations']=1
        self.assertFalse(gate(improved,base,base)['accepted'])
        improved[0]['seed']=999
        with self.assertRaises(ValueError):paired(improved,base)

    def test_archive_promotion_rejection_checksum_and_actual_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=SandboxArchive(tmp)
            p=Planner(self.model,horizon=2,population=12)
            a=archive.save(p,None)
            with self.assertRaises(ValueError):archive.activate(a,dict(accepted=False,scope='synthetic_sandbox_only'))
            self.assertFalse(archive.pointer.exists())
            approved=dict(accepted=True,scope='synthetic_sandbox_only')
            archive.activate(a,approved)
            b=archive.save(Planner(self.model,horizon=3,population=12),a);archive.activate(b,approved)
            self.assertEqual(archive.rollback(),a)
            self.assertEqual(json.loads(archive.pointer.read_text())['checkpoint'],a)
            same=archive.load(a);self.assertEqual(same.act(initial_state(0),0,4),p.act(initial_state(0),0,4))
            (archive.checkpoints/(b+'.json')).write_text('{}')
            with self.assertRaises(ValueError):archive.load(b)
            with self.assertRaises(ValueError):archive.load('../source')

    def test_frozen_protocol_keeps_selection_and_final_namespaces_separate(self):
        protocol=json.loads((Path(__file__).resolve().parents[1]/'experiments/evolution_v2_20261104/protocol.json').read_text())
        final=set(range(protocol['finalSeedStart'],protocol['finalSeedStart']+protocol['finalEpisodes']))
        for start in protocol['generationGateSeedStarts']:
            self.assertFalse(final&set(range(start,start+protocol['generationGateEpisodes'])))
        self.assertFalse(final&set(range(protocol['developmentSeedStart'],protocol['developmentSeedStart']+protocol['developmentEpisodes'])))


if __name__=='__main__':unittest.main()
