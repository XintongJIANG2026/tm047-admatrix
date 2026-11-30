"""Feedback-driven, model-based RL in a separately versioned simulator.

Learners see transition batches, never the simulator's parameter object.
Policies may be promoted only in an experiment-local registry. No business
data, model API, source-code mutation or advertising execution is involved.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import mean, variance
import numpy as np

from research_lab import ACTIONS, INITIAL, feasible

ALLOCATIONS = np.asarray(ACTIONS, dtype=np.float64)
MASK = np.asarray([[feasible(p,a) for a in ACTIONS] for p in ACTIONS])
HORIZON = 12
DISCOUNT = .99


@dataclass(frozen=True)
class Scenario:
    name: str = 'primary'
    decay: tuple = (.84,.56,.22)
    switch_probability: float = .20
    response_scale: tuple = (1.,1.,1.)
    noise: float = .04


PRIMARY = Scenario()
STRESS = [replace(PRIMARY,name='fast_context_switch',switch_probability=.45),
          replace(PRIMARY,name='slower_carryover',decay=(.72,.48,.18)),
          replace(PRIMARY,name='shifted_channel_response',response_scale=(1.1,.8,1.2))]


def batch_features(states, actions):
    states=np.asarray(states,dtype=float);actions=np.asarray(actions,dtype=float)
    if states.ndim!=2 or states.shape[1]!=7 or actions.shape!=(len(states),3):
        raise ValueError('States must have seven observed fields and actions three allocations.')
    if not np.isfinite(states).all() or not np.isfinite(actions).all():raise ValueError('Non-finite model input.')
    s=states[:,:3];c=states[:,3:4];g=1-np.exp(-actions/2.5)
    interactions=(s[:,:,None]*g[:,None,:]).reshape(len(s),9)
    return np.column_stack([np.ones(len(s)),s,c,actions/10,g,c*g,interactions,
                            c*interactions,s*s,c*s])


def true_transition(states, actions, scenario=PRIMARY):
    """Environment-only expected transition; not used by fit or learned policies."""
    states=np.asarray(states,dtype=float);actions=np.asarray(actions,dtype=float)
    s=states[:,:3];c=states[:,3];g=(1-np.exp(-actions/2.5))*np.asarray(scenario.response_scale)
    response=(.30*g[:,0] + (1.25+.5*c)*g[:,1]*(1+.45*s[:,0])
              + (2.2-.6*c)*g[:,2]*(1+.85*s[:,0]+.25*s[:,1]) + .18*s[:,2])
    stock=s*np.asarray(scenario.decay)+actions/10
    next_c=scenario.switch_probability+(1-2*scenario.switch_probability)*c
    return np.column_stack([stock,next_c,response])


def penalty(actions, previous):
    return .05*np.sum((actions/10)**2,axis=1)+.03*np.sum(np.abs(actions-previous),axis=1)/2


def initial_state(context):return np.asarray([0.,0.,0.,float(context),*ACTIONS[INITIAL]])


def previous_index(state):
    values=tuple(int(x) for x in state[4:7])
    if any(float(a)!=float(b) for a,b in zip(values,state[4:7])) or values not in ACTIONS:
        raise ValueError('Previous allocation is not a supported action.')
    return ACTIONS.index(values)


def environment_step(state, action_index, next_context, noise, scenario=PRIMARY):
    if type(action_index) is not int or not 0<=action_index<len(ACTIONS):raise ValueError('Invalid action index.')
    prev=previous_index(state)
    if not MASK[prev,action_index]:raise ValueError('Action violates a budget or turnover constraint.')
    action=ALLOCATIONS[action_index]
    target=true_transition(state[None,:],action[None,:],scenario)[0]
    response=float(target[4]+noise)
    nxt=np.asarray([*target[:3],float(next_context),*action])
    reward=response-float(penalty(action[None,:],state[None,4:7])[0])
    return nxt,reward,response


class EnsembleModel:
    def __init__(self,weights,version):
        self.weights=np.asarray(weights,dtype=float);self.version=version
        if self.weights.ndim!=3 or self.weights.shape[2]!=5 or not np.isfinite(self.weights).all():
            raise ValueError('Invalid ensemble checkpoint.')
        self.merged=np.concatenate(list(self.weights),axis=1)

    @classmethod
    def fit(cls,batch,seed,version,members=3):
        # Bootstrapping complete episodes preserves within-episode dependence.
        x=batch_features(batch['states'],ALLOCATIONS[batch['actions']]);y=batch['targets']
        if y.shape!=(len(x),5) or len(x)<50 or not np.isfinite(y).all():raise ValueError('Invalid transition log.')
        ids=np.unique(batch['episodeIds']);weights=[];rng=np.random.default_rng(seed)
        groups={i:np.flatnonzero(batch['episodeIds']==i) for i in ids}
        for _ in range(members):
            chosen=np.concatenate([groups[i] for i in rng.choice(ids,size=len(ids),replace=True)])
            xx=x[chosen];yy=y[chosen]
            regularizer=np.eye(xx.shape[1])*.015;regularizer[0,0]=1e-8
            weights.append(np.linalg.solve(xx.T@xx+regularizer,xx.T@yy))
        return cls(weights,version)

    def predict(self,states,actions):
        x=batch_features(states,actions)
        values=(x@self.merged).reshape(len(x),len(self.weights),5)
        prediction=values.mean(axis=1);uncertainty=values[:,:,4].std(axis=1)
        prediction[:,:3]=np.clip(prediction[:,:3],0,5)
        prediction[:,3]=np.clip(prediction[:,3],0,1)
        return prediction,uncertainty

    def checkpoint(self):return dict(version=self.version,kind='bootstrap_ridge_world_model',weights=self.weights.tolist())


class KnownModel:
    """Diagnostic reference with true dynamics; not a learned comparator."""
    version='known_model_reference'
    def __init__(self,scenario=PRIMARY):self.scenario=scenario
    def predict(self,states,actions):return true_transition(states,actions,self.scenario),np.zeros(len(states))


class Static:
    def __init__(self,index):self.index=index;self.version=f'static-{index}'
    def act(self,state,t,seed):return int(self.index)


class Greedy:
    def __init__(self,model):self.model=model;self.version='greedy-'+model.version
    def act(self,state,t,seed):
        allowed=np.flatnonzero(MASK[previous_index(state)])
        states=np.repeat(state[None,:],len(allowed),axis=0)
        values,_=self.model.predict(states,ALLOCATIONS[allowed])
        rewards=values[:,4]-penalty(ALLOCATIONS[allowed],states[:,4:7])
        return int(allowed[int(np.argmax(rewards))])


class Planner:
    def __init__(self,model,horizon=4,population=48,iterations=2,risk=.2):
        self.model=model;self.horizon=horizon;self.population=population;self.iterations=iterations;self.risk=risk
        self.version=f'mpc-h{horizon}-'+model.version
        if not 1<=horizon<=HORIZON or population<8 or not 1<=iterations<=5:raise ValueError('Invalid planning budget.')

    def _sample(self,probabilities,prev,rng):
        n=self.population;h=len(probabilities);plans=np.empty((n,h),dtype=np.int64);previous=np.full(n,prev)
        for t in range(h):
            probs=probabilities[t][None,:]*MASK[previous]
            probs=probs/probs.sum(axis=1,keepdims=True)
            cumulative=np.cumsum(probs,axis=1);cumulative[:,-1]=1.
            selected=(rng.random(n)[:,None]>cumulative).sum(axis=1)
            plans[:,t]=selected;previous=selected
        return plans

    def _score(self,state,plans):
        states=np.repeat(state[None,:],len(plans),axis=0);value=np.zeros(len(plans))
        for t in range(plans.shape[1]):
            action=ALLOCATIONS[plans[:,t]];predicted,uncertainty=self.model.predict(states,action)
            reward=predicted[:,4]-penalty(action,states[:,4:7])-self.risk*uncertainty
            value+=DISCOUNT**t*reward
            states=np.column_stack([predicted[:,:4],action])
        return value

    def act(self,state,t,seed):
        if not np.isfinite(state).all():raise ValueError('Non-finite observed state.')
        h=min(self.horizon,HORIZON-t)
        if h<=0:raise ValueError('Terminal state has no action.')
        rng=np.random.default_rng(seed);prev=previous_index(state)
        probabilities=np.ones((h,len(ACTIONS)))/len(ACTIONS)
        best_score=-math.inf;best_action=prev
        for _ in range(self.iterations):
            plans=self._sample(probabilities,prev,rng)
            # Always retain the current allocation as a feasible reference.
            plans[0,:]=prev
            values=self._score(state,plans)
            best=int(np.argmax(values))
            if values[best]>best_score:best_score=float(values[best]);best_action=int(plans[best,0])
            elite=plans[np.argsort(values)[-max(4,self.population//6):]]
            for step in range(h):
                counts=np.bincount(elite[:,step],minlength=len(ACTIONS))+.2
                probabilities[step]=.25*probabilities[step]+.75*counts/counts.sum()
        return best_action


def evaluate(policy,seeds,scenario=PRIMARY,collect=False,epsilon=0.):
    rows=[];states=[];actions=[];targets=[];ids=[];propensities=[];state_errors=[]
    for seed in seeds:
        rng=np.random.default_rng(seed);context=int(rng.integers(2));state=initial_state(context)
        utility=response_total=turnover=0.;violations=0
        for t in range(HORIZON):
            # Draw environmental randomness in a separate stream. Sampling a
            # logging action never changes the contexts/noise of a paired run.
            action_rng=np.random.default_rng(seed*100+t+17)
            available=np.flatnonzero(MASK[previous_index(state)])
            deterministic=policy.act(state,t,seed*100+t) if policy is not None else None
            explore=policy is None or action_rng.random()<epsilon
            a=int(action_rng.choice(available)) if explore else deterministic
            if type(a) is not int or a not in available:
                violations+=1;raise ValueError('Policy attempted an infeasible action; evaluation stopped.')
            probability=1/len(available) if policy is None else epsilon/len(available)+(1-epsilon if a==deterministic else 0)
            if rng.random()<scenario.switch_probability:context=1-context
            noise=float(rng.normal(0,scenario.noise))
            nxt,reward,response=environment_step(state,a,context,noise,scenario)
            if collect:
                states.append(state.copy());actions.append(a);targets.append([*nxt[:4],response]);ids.append(seed);propensities.append(probability)
                if hasattr(policy,'model'):
                    pred,_=policy.model.predict(state[None,:],ALLOCATIONS[a:a+1]);state_errors.append(abs(float(pred[0,4]-response)))
            utility+=DISCOUNT**t*reward;response_total+=response
            turnover+=np.sum(np.abs(ALLOCATIONS[a]-state[4:7]))/2;state=nxt
        rows.append(dict(seed=int(seed),utility=float(utility),response=float(response_total),turnover=float(turnover),violations=violations))
    if collect:
        batch=dict(states=np.asarray(states),actions=np.asarray(actions,dtype=np.int64),targets=np.asarray(targets),
                   episodeIds=np.asarray(ids,dtype=np.int64),propensities=np.asarray(propensities))
        return rows,batch
    return rows


def concatenate(*batches):return {key:np.concatenate([b[key] for b in batches]) for key in batches[0]}


def feedback_acquisition(policy,seeds,seed,hard_states=16,actions_per_state=6):
    rows,feedback=evaluate(policy,seeds,collect=True)
    predicted,uncertainty=policy.model.predict(feedback['states'],ALLOCATIONS[feedback['actions']])
    errors=np.abs(predicted[:,4]-feedback['targets'][:,4])
    # Acquisition is driven by previously observed model failures, not gate or
    # final holdout performance. Arbitrary resets are available only in sandbox.
    ranked=np.argsort(errors+uncertainty)[-hard_states:]
    rng=np.random.default_rng(seed);states=[];actions=[];targets=[];ids=[];props=[]
    for i,idx in enumerate(ranked):
        state=feedback['states'][idx].copy();allowed=np.flatnonzero(MASK[previous_index(state)])
        for a in rng.choice(allowed,size=min(actions_per_state,len(allowed)),replace=False):
            c=int(state[3]);c=1-c if rng.random()<PRIMARY.switch_probability else c
            nxt,_,response=environment_step(state,int(a),c,float(rng.normal(0,PRIMARY.noise)))
            states.append(state.copy());actions.append(a);targets.append([*nxt[:4],response]);ids.append(seed+i);props.append(1/len(allowed))
    resets=dict(states=np.asarray(states),actions=np.asarray(actions,dtype=np.int64),targets=np.asarray(targets),
                episodeIds=np.asarray(ids,dtype=np.int64),propensities=np.asarray(props))
    return concatenate(feedback,resets),dict(meanAbsolutePredictionError=float(errors.mean()),
                p95AbsolutePredictionError=float(np.quantile(errors,.95)),
                hardStates=len(ranked),resetTransitions=len(states),
                acquisition='development_model_error_and_ensemble_disagreement',
                sandboxResetAccessRequired=True,usedGateOrFinalData=False)


def ci(values,z=1.96):
    values=[float(x) for x in values]
    if len(values)<2 or not all(math.isfinite(v) for v in values):raise ValueError('Independent finite episode values required.')
    m=mean(values);half=z*math.sqrt(variance(values)/len(values))
    return dict(mean=m,low=m-half,high=m+half,n=len(values),z=z)


def paired(a,b,z=1.96):
    if [r['seed'] for r in a]!=[r['seed'] for r in b]:raise ValueError('Paired seeds do not match.')
    return ci([x['utility']-y['utility'] for x,y in zip(a,b)],z)


class SandboxArchive:
    """Immutable, content-addressed checkpoints and an atomic sandbox pointer."""
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.checkpoints=self.root/'checkpoints';self.checkpoints.mkdir(exist_ok=True)
        self.pointer=self.root/'sandbox_active.json';self.events=self.root/'events.jsonl'
    def emit(self,event,**fields):
        with self.events.open('a') as f:f.write(json.dumps(dict(event=event,**fields),sort_keys=True)+'\n');f.flush();os.fsync(f.fileno())
    def save(self,policy,parent):
        payload=dict(model=policy.model.checkpoint(),horizon=policy.horizon,population=policy.population,
                     iterations=policy.iterations,risk=policy.risk,parent=parent,scope='synthetic_sandbox_only')
        content=json.dumps(payload,sort_keys=True,separators=(',',':')).encode();digest=hashlib.sha256(content).hexdigest()
        target=self.checkpoints/(digest+'.json')
        if target.exists():
            if target.read_bytes()!=content:raise ValueError('Checkpoint collision.')
        else:
            with target.open('xb') as f:f.write(content);f.flush();os.fsync(f.fileno())
        return digest
    def activate(self,digest,gate):
        if not gate.get('accepted') or gate.get('scope')!='synthetic_sandbox_only':raise ValueError('A passing sandbox gate is required.')
        self.load(digest)
        old=json.loads(self.pointer.read_text()) if self.pointer.exists() else None
        record=dict(checkpoint=digest,previous=old['checkpoint'] if old else None,scope='synthetic_sandbox_only')
        tmp=self.root/'sandbox_active.tmp';tmp.write_text(json.dumps(record));os.replace(tmp,self.pointer)
        self.emit('sandbox_activated',**record)
    def load(self,digest):
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):raise ValueError('Invalid checkpoint hash.')
        path=self.checkpoints/(digest+'.json');content=path.read_bytes()
        if hashlib.sha256(content).hexdigest()!=digest:raise ValueError('Checkpoint hash mismatch.')
        p=json.loads(content);model=EnsembleModel(p['model']['weights'],p['model']['version'])
        return Planner(model,p['horizon'],p['population'],p['iterations'],p['risk'])
    def rollback(self):
        current=json.loads(self.pointer.read_text());previous=current.get('previous')
        if not previous:raise ValueError('No prior sandbox checkpoint exists.')
        self.load(previous)
        tmp=self.root/'sandbox_active.tmp';tmp.write_text(json.dumps(dict(checkpoint=previous,previous=current['checkpoint'],scope='synthetic_sandbox_only')));os.replace(tmp,self.pointer)
        self.emit('sandbox_rollback',fromCheckpoint=current['checkpoint'],toCheckpoint=previous)
        return previous


def gate(candidate,incumbent,reference,z=2.65):
    delta=paired(candidate,incumbent,z);strong=paired(candidate,reference,z)
    violations=sum(r['violations'] for r in candidate)
    accepted=delta['low']>0 and strong['low']>=0 and violations==0
    return dict(accepted=accepted,scope='synthetic_sandbox_only',versusIncumbent=delta,
                versusImmediateReference=strong,constraintViolations=violations,productionChanged=False)


def run_evolution(root,protocol,notify=lambda s:None):
    root=Path(root);archive=SandboxArchive(root/'archive')
    if archive.events.exists():raise ValueError('Use a fresh run directory; existing evidence is immutable.')
    protocol_bytes=json.dumps(protocol,sort_keys=True).encode();protocol_hash=hashlib.sha256(protocol_bytes).hexdigest()
    archive.emit('protocol_frozen',sha256=protocol_hash)
    _,batch=evaluate(None,range(710000,710000+protocol['initialTrainingEpisodes']),collect=True)
    model=EnsembleModel.fit(batch,protocol['trainingSeed'],'world-g0',protocol['ensembleMembers'])
    greedy_initial=Greedy(model)
    dev=range(protocol['developmentSeedStart'],protocol['developmentSeedStart']+protocol['developmentEpisodes'])
    static_options=np.flatnonzero(MASK[INITIAL]);static_index=max(static_options,key=lambda a:mean(r['utility'] for r in evaluate(Static(int(a)),dev)))
    static=Static(int(static_index))
    incumbent=max([static,greedy_initial],key=lambda p:mean(r['utility'] for r in evaluate(p,dev)))
    initial_name=incumbent.version;history=[];previous_hash=None;last_candidate=None
    for generation in range(protocol['maxGenerations']):
        if generation:
            source=incumbent if isinstance(incumbent,Planner) else Planner(model,protocol['planningHorizons'][generation-1],protocol['planningPopulation'],protocol['planningIterations'])
            acquired,diagnostics=feedback_acquisition(source,
                range(803000+generation*1000,803000+generation*1000+protocol['newRolloutEpisodesPerGeneration']),
                705000+generation*1000,protocol['hardStatesPerGeneration'],protocol['resetActionsPerHardState'])
            batch=concatenate(batch,acquired)
            model=EnsembleModel.fit(batch,protocol['trainingSeed']+generation,f'world-g{generation}',protocol['ensembleMembers'])
            archive.emit('feedback_acquired',generation=generation+1,newTransitions=len(acquired['states']),**diagnostics)
        else:diagnostics=dict(acquisition='initial_random_logging',usedGateOrFinalData=False)
        candidate=Planner(model,protocol['planningHorizons'][generation],protocol['planningPopulation'],protocol['planningIterations'],protocol['uncertaintyPenalty'])
        checkpoint=archive.save(candidate,previous_hash)
        seeds=range(protocol['generationGateSeedStarts'][generation],protocol['generationGateSeedStarts'][generation]+protocol['generationGateEpisodes'])
        cand=evaluate(candidate,seeds);inc=evaluate(incumbent,seeds);ref=evaluate(Greedy(model),seeds)
        decision=gate(cand,inc,ref,protocol['gateZ'])
        event=dict(generation=generation+1,version=candidate.version,checkpoint=checkpoint,
                   trainingTransitions=len(batch['states']),diagnostics=diagnostics,decision=decision)
        history.append(event);archive.emit('candidate_evaluated',**event)
        if decision['accepted']:
            archive.activate(checkpoint,decision);incumbent=candidate;previous_hash=checkpoint
        last_candidate=candidate
        notify(json.dumps(dict(generation=generation+1,accepted=decision['accepted'],
                               delta=round(decision['versusIncumbent']['mean'],4),transitions=len(batch['states']))))
    # Selection ends here. The following data never changes the accepted policy.
    selected=incumbent
    seeds=range(protocol['finalSeedStart'],protocol['finalSeedStart']+protocol['finalEpisodes'])
    oracle=Planner(KnownModel(),protocol['planningHorizons'][-1],protocol['planningPopulation'],protocol['planningIterations'],0)
    policies=[('development_selected_static',static),('learned_immediate_greedy',Greedy(model)),
              ('accepted_evolving_policy',selected),('known_model_MPC_reference',oracle)]
    evaluations={name:evaluate(p,seeds) for name,p in policies}
    summaries=[dict(policy=name,utility=ci([r['utility'] for r in rows]),violations=sum(r['violations'] for r in rows),
                    meanTurnover=mean(r['turnover'] for r in rows)) for name,rows in evaluations.items()]
    main={name:paired(evaluations['accepted_evolving_policy'],evaluations[name]) for name in ['development_selected_static','learned_immediate_greedy','known_model_MPC_reference']}
    stress=[]
    for scenario,start in zip(STRESS,protocol['stressSeedStarts']):
        seeds=range(start,start+protocol['stressEpisodes'])
        a=evaluate(selected,seeds,scenario);b=evaluate(Greedy(model),seeds,scenario)
        stress.append(dict(scenario=scenario.name,deltaVersusGreedy=paired(a,b),constraintViolations=sum(r['violations'] for r in a)))
    replication=[]
    for seed in protocol['bootstrapRetrainSeeds']:
        fitted=EnsembleModel.fit(batch,seed,f'world-retrain-{seed}',protocol['ensembleMembers'])
        policy=Planner(fitted,getattr(selected,'horizon',protocol['planningHorizons'][-1]),protocol['planningPopulation'],protocol['planningIterations'],protocol['uncertaintyPenalty'])
        seeds=range(891000,891000+protocol['bootstrapRetrainEpisodes'])
        a=evaluate(policy,seeds);b=evaluate(Greedy(fitted),seeds)
        replication.append(dict(bootstrapRetrainSeed=seed,deltaVersusOwnGreedy=paired(a,b),note='same_acquired_batch_not_full_pipeline_replication'))
    # Hash the exact acquired log arrays, preserving training provenance.
    np.savez_compressed(root/'training_log.npz',**batch)
    data_hash=hashlib.sha256((root/'training_log.npz').read_bytes()).hexdigest()
    result=dict(schemaVersion=2,date='2026-11-04',source='synthetic_only',businessDataUsed=False,
        environment='delayed_adstock_v2',horizon=HORIZON,protocolSha256=protocol_hash,
        initialBaseline=initial_name,algorithm='bootstrap_ensemble_model_based_RL_with_constrained_CEM_MPC',
        evolutionKind='feedback_guided_data_acquisition_model_retraining_and_sandbox_policy_promotion',
        history=history,selectedVersion=selected.version,selectedCheckpoint=previous_hash,
        primaryEpisodes=protocol['finalEpisodes'],primaryPolicies=summaries,primaryComparisons=main,
        stress=stress,bootstrapRetrains=replication,trainingTransitions=len(batch['states']),trainingLogSha256=data_hash,
        finalHoldoutUsedForSelection=False,productionChanged=False,businessUpliftMeasured=False,
        autonomousSourceCodeMutation=False,scope='synthetic_sandbox_only',
        limitations=['New simulator; v1 and v2 numbers are not directly comparable.',
          'Learned model class and planning settings are human-designed; not general recursive self-improvement.',
          'Known-model MPC is a diagnostic reference under finite search, not a mathematical upper bound.',
          'Normal intervals assume independent episodes; promotion uses a conservative approximate family-wise threshold.',
          'Failure-state resets require simulator access; not available on real ad accounts.',
          'No real advertising data, causal uplift measurement, CQL/PETS reproduction or industry SOTA claim.'])
    (root/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    archive.emit('final_evaluated',selectedVersion=selected.version,selectionClosed=True)
    return result
