"""Reproducible synthetic experiments. Never consumes or changes business data.

This is a bounded policy-iteration harness, not autonomous recursive code/model
rewriting, a causal estimator for observational reports, or a production bidder.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
import random
from statistics import mean, variance


def interval(values):
    if len(values) < 2 or any(not math.isfinite(x) for x in values):
        raise ValueError('At least two finite independent units are required.')
    m = mean(values)
    half = 1.96 * math.sqrt(variance(values) / len(values))
    return dict(mean=m, low=m-half, high=m+half, n=len(values), method='normal_approximation_95')


def randomized_change_effect(rows, *, randomized=False):
    """Unit-level difference in changes for declared randomized assignments.

    One independent unit per row; uncertainty uses across-unit variation.
    Assignment and independence must be established by the study design, not
    inferred from these columns. This function cannot validate that declaration.
    """
    if randomized is not True:
        raise ValueError('A documented randomized design is required; reports alone cannot identify lift.')
    seen = set(); arms = {0: [], 1: []}
    for r in rows:
        if set(r) != {'unit', 'assignment', 'pre', 'post'} or r['unit'] in seen:
            raise ValueError('Each independent unit must appear once with the four defined fields.')
        seen.add(r['unit'])
        if type(r['assignment']) is not int or r['assignment'] not in arms:
            raise ValueError('Assignment must be 0 or 1.')
        for key in ('pre', 'post'):
            if isinstance(r[key], bool) or not isinstance(r[key], (int, float)) or not math.isfinite(r[key]):
                raise ValueError('Pre/post outcomes must be observed finite numbers; missing is not zero.')
        arms[r['assignment']].append(r['post'] - r['pre'])
    if min(map(len, arms.values())) < 20:
        raise ValueError('This normal-approximation prototype requires at least 20 independent units per arm.')
    a, b = arms[1], arms[0]
    effect = mean(a) - mean(b)
    se = math.sqrt(variance(a)/len(a) + variance(b)/len(b))
    return dict(estimate=effect, low=effect-1.96*se, high=effect+1.96*se,
                treatmentUnits=len(a), controlUnits=len(b),
                estimator='randomized_difference_in_changes', uncertainty='approximate_95_percent_interval',
                assumptions=['documented_random_assignment', 'independent_units', 'no_cross_unit_interference'])


def synthetic_trial(seed, tau=8., n=160):
    rng = random.Random(seed)
    assignments = [0]*(n//2) + [1]*(n-n//2); rng.shuffle(assignments)
    rows = []
    for i, assignment in enumerate(assignments):
        pre = 100 + rng.gauss(0, 20)
        post = pre*1.07 + 3 + tau*assignment + rng.gauss(0, 12)
        rows.append(dict(unit=f'unit-{i:03}', assignment=assignment, pre=pre, post=post))
    return rows


# All actions have ten budget units, minimum one per channel and cap six.
# Bounds hold by construction. A separate validator catches policy regressions.
ACTIONS = tuple((a, b, 10-a-b) for a in range(1, 7) for b in range(1, 7)
                if 1 <= 10-a-b <= 6)
INITIAL = ACTIONS.index((4, 3, 3))
HORIZON = 6


def feasible(previous, action):
    return (len(action) == 3 and all(type(v) is int and 1 <= v <= 6 for v in action)
            and sum(action) == 10 and sum(abs(x-y) for x, y in zip(previous, action)) <= 4)


def available(previous_index):
    return [i for i, action in enumerate(ACTIONS) if feasible(ACTIONS[previous_index], action)]


def trace(seed):
    # Exogenous contexts/noise are shared across paired policy comparisons.
    rng = random.Random(seed); context = rng.randrange(2); result = []
    for _ in range(HORIZON):
        if rng.random() < .25:context = 1-context
        result.append((context, tuple(rng.gauss(0, .2) for _ in range(3))))
    return result


def outcome(context, action, previous, noise):
    # Saturation + one-step carryover + context shifts, entirely designed here.
    coefficients = (5.8, 2.5, 3.8) if context == 0 else (2.5, 5.8, 3.8)
    response = sum(c*(1-math.exp(-v/3)) + .06*old + e
                   for c, v, old, e in zip(coefficients, action, previous, noise))
    concentration = sum((v/10)**2 for v in action)
    turnover = sum(abs(a-b) for a, b in zip(action, previous))/2
    # Scalarized multi-objective utility, not revenue/profit in real currency.
    utility = response - .30*concentration - .035*turnover
    return utility, response, turnover


@dataclass
class Policy:
    version: str
    q: dict

    def choose(self, t, context, previous):
        allowed = available(previous)
        values = self.q.get((t, context, previous), {})
        return max(allowed, key=lambda a: (values.get(a, 0.), -a))


def train(seed, alpha, episodes=4000):
    rng = random.Random(seed); q = {}; evaluations = []
    for episode in range(episodes):
        seq = trace(seed*100000+episode); previous = INITIAL; total = 0.
        epsilon = max(.05, .40*(1-episode/episodes))
        for t, (context, noise) in enumerate(seq):
            state = (t, context, previous); values = q.setdefault(state, {})
            allowed = available(previous)
            action_index = rng.choice(allowed) if rng.random() < epsilon else max(allowed, key=lambda a: (values.get(a, 0.), -a))
            reward, _, _ = outcome(context, ACTIONS[action_index], ACTIONS[previous], noise)
            target = reward
            if t+1 < HORIZON:
                next_context = seq[t+1][0]
                future = q.get((t+1, next_context, action_index), {})
                target += .95*max(future.get(a, 0.) for a in available(action_index))
            values[action_index] = values.get(action_index, 0.) + alpha*(target-values.get(action_index, 0.))
            previous = action_index; total += reward
        if episode % 100 == 99:evaluations.append(dict(episode=episode+1, exploratoryReturn=total))
    return Policy(f'q-seed{seed}-alpha{alpha}', q), evaluations


def evaluate(policy, seeds):
    rows = []
    for seed in seeds:
        previous = INITIAL; utility = response = turnover = 0.; violations = 0
        for t, (context, noise) in enumerate(trace(seed)):
            selected = policy.choose(t, context, previous)
            action = ACTIONS[selected]
            if not feasible(ACTIONS[previous], action):violations += 1
            u, r, change = outcome(context, action, ACTIONS[previous], noise)
            utility += u; response += r; turnover += change; previous = selected
        rows.append(dict(seed=seed, utility=utility, response=response, turnover=turnover, violations=violations))
    return rows


class StaticPolicy:
    def __init__(self, index):self.index = index
    def choose(self, t, context, previous):return self.index


def promotion_gate(candidate, baseline, *, semantic_regressions=None):
    if [r['seed'] for r in candidate] != [r['seed'] for r in baseline]:
        raise ValueError('Paired evaluation seeds must match.')
    delta = interval([a['utility']-b['utility'] for a,b in zip(candidate,baseline)])
    violations = sum(r['violations'] for r in candidate)
    eligible = delta['low'] > 0 and violations == 0 and semantic_regressions == 0
    return dict(eligibleForHumanReview=eligible, pairedUtilityDelta=delta,
                constraintViolations=violations, semanticRegressions=semantic_regressions,
                semanticRegressionCheck='not_run' if semantic_regressions is None else 'provided_by_evaluator',
                productionChanged=False, humanApprovalRequired=True,
                status='awaiting_human_review' if eligible else 'rejected_keep_baseline')


def run_suite():
    # Frozen split namespaces; a single bounded search, no test-set tuning.
    validation_seeds = list(range(20000, 20080))
    holdout_seeds = list(range(30000, 30200))
    # Stronger static comparator is selected on validation, not on holdout.
    static_options = [i for i in range(len(ACTIONS)) if feasible(ACTIONS[INITIAL], ACTIONS[i])]
    static = max(static_options, key=lambda i: mean(r['utility'] for r in evaluate(StaticPolicy(i), validation_seeds)))
    baselines = {'fixed_equalish': evaluate(StaticPolicy(INITIAL), holdout_seeds),
                 'validation_selected_static': evaluate(StaticPolicy(static), holdout_seeds)}
    candidates = []; curves = []; policies = []
    for seed in (11, 23, 37):
        for alpha in (.08, .18, .32):
            p, curve = train(seed, alpha)
            val = evaluate(p, validation_seeds)
            candidates.append(dict(version=p.version, trainingSeed=seed, learningRate=alpha,
                                   validationUtility=mean(r['utility'] for r in val)))
            policies.append(p); curves.append(curve)
    best = max(range(len(candidates)), key=lambda i: candidates[i]['validationUtility'])
    selected = policies[best]; test = evaluate(selected, holdout_seeds)
    gate = promotion_gate(test, baselines['validation_selected_static'])
    per_seed = []
    for seed in (11, 23, 37):
        options = [i for i,c in enumerate(candidates) if c['trainingSeed']==seed]
        idx = max(options, key=lambda i:candidates[i]['validationUtility'])
        rows = evaluate(policies[idx], holdout_seeds)
        per_seed.append(dict(trainingSeed=seed, version=policies[idx].version,
                             holdoutUtility=interval([r['utility'] for r in rows])))
    primary = randomized_change_effect(synthetic_trial(20261103), randomized=True)
    recovery = []; null = []
    for seed in range(41000, 41200):
        e = randomized_change_effect(synthetic_trial(seed), randomized=True)
        recovery.append(e['low'] <= 8 <= e['high'])
        e0 = randomized_change_effect(synthetic_trial(seed, tau=0), randomized=True)
        null.append(not (e0['low'] <= 0 <= e0['high']))
    summaries = []
    for name, rows in [*baselines.items(), ('trained_q_policy', test)]:
        summaries.append(dict(policy=name, utility=interval([r['utility'] for r in rows]),
                              meanResponse=mean(r['response'] for r in rows),
                              meanTurnover=mean(r['turnover'] for r in rows),
                              violations=sum(r['violations'] for r in rows)))
    checkpoint = dict(version=selected.version,
                      entries=[dict(state=list(state), values=values) for state,values in sorted(selected.q.items())])
    checksum = sha256(json.dumps(checkpoint,sort_keys=True).encode()).hexdigest()
    result = dict(schemaVersion=1, date='2026-11-03', source='synthetic_only',
                  businessDataUsed=False, businessUpliftMeasured=False,
                  incrementality=dict(**primary, plantedEffect=8., independentUnits=160,
                                      recoveryRuns=200, intervalCoverage=mean(recovery), nullFalsePositiveRate=mean(null),
                                      businessStatus='blocked_no_randomized_business_design'),
                  reinforcementLearning=dict(algorithm='finite_horizon_tabular_Q_learning_in_simulator',
                      objectives=['saturating_response', 'concentration_penalty', 'turnover_penalty'],
                      reward='response - 0.30 * HHI - 0.035 * turnover', discount=.95,
                      episodesPerCandidate=4000, trainingSeeds=[11,23,37], candidateCount=9,
                      validationEpisodes=80, holdoutEpisodes=200, horizon=6,
                      constraints=dict(totalUnits=10, channelMin=1, channelCap=6, maxL1Change=4),
                      baselines=summaries, selectedVersion=selected.version, perTrainingSeed=per_seed,
                      curve=curves[best], candidates=candidates, checkpointSha256=checksum,
                      offlineBusinessRLTrained=False),
                  harness=dict(rounds=1, generator='predefined_learning_rate_candidates',
                      steps=['freeze_inputs','generate_candidates','train_in_sandbox','validate_and_select',
                             'sealed_holdout_evaluation','human_approval','versioned_rollback'],
                      gate=gate, rollbackVersion='validation_selected_static',
                      automaticDeployment=False, autonomousCodeRewrite=False),
                  limitations=['Designed simulator, not real advertising response or a reproduction of ABPlanner.',
                               'Approximate confidence intervals assume independent units/episodes.',
                               'One bounded parameter search does not establish recursive self-improvement.',
                               'Business APIs, randomized lift evidence and logged-policy offline RL remain unavailable.'])
    events = [dict(event='candidate_evaluated',**c) for c in candidates]
    events += [dict(event='holdout_gate',version=selected.version,**gate)]
    return result, checkpoint, events
