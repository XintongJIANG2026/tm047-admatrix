"""Post-primary diagnostic ablations on a separately declared seed namespace.
No candidate selection or changes to the accepted policy follow these results.
"""
from pathlib import Path
import argparse
import json
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'server'))
from policy_evolution import SandboxArchive,Planner,evaluate,paired,ci

if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Write diagnostic ablations once for an existing sandbox run.')
    parser.add_argument('--run-dir',default='experiments/evolution_v2_20261104/run_01')
    args=parser.parse_args();out=(ROOT/args.run_dir).resolve()
    allowed=(ROOT/'experiments/evolution_v2_20261104').resolve()
    if not out.is_relative_to(allowed) or out==allowed:parser.error('Run directory must be inside the policy experiment root.')
    if any((out/name).exists() for name in ('ablation_protocol.json','ablations.json')):
        parser.error('Diagnostic evidence already exists; it will not be overwritten.')
    results=json.loads((out/'results.json').read_text());archive=SandboxArchive(out/'archive')
    initial=archive.load(results['history'][0]['checkpoint'])
    updated=archive.load(results['history'][1]['checkpoint'])
    protocol=dict(analysis='post_primary_diagnostic_not_preregistered_primary',seedStart=841000,episodes=100,
                  factors=['world_model_data_and_weights','planning_horizon'],selectionChangesAllowed=False)
    (out/'ablation_protocol.json').write_text(json.dumps(protocol,indent=2))
    seeds=range(841000,841100)
    variants={}
    for name,model,horizon in [('initial_model_h4',initial.model,4),('initial_model_h6',initial.model,6),
                               ('updated_model_h4',updated.model,4),('updated_model_h6',updated.model,6)]:
        variants[name]=evaluate(Planner(model,horizon,48,2,.2),seeds)
    data_effect=paired(variants['updated_model_h6'],variants['initial_model_h6'])
    compute_effect=paired(variants['initial_model_h6'],variants['initial_model_h4'])
    both=paired(variants['updated_model_h6'],variants['initial_model_h4'])
    result=dict(protocol=protocol,means={n:ci([r['utility'] for r in rows]) for n,rows in variants.items()},
                updateEffectAtSameHorizon=data_effect,planningEffectAtSameModel=compute_effect,totalEffect=both,
                acceptedPolicyUnchanged=True)
    (out/'ablations.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
