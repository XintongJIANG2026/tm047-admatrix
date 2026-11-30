"""Run once into a fresh evidence directory. No network or business state."""
from pathlib import Path
import argparse
import hashlib
import json
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'server'))
from policy_evolution import run_evolution

if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Run an isolated synthetic policy-evolution experiment.')
    parser.add_argument('--out',default='experiments/evolution_v2_20261104/run_01',help='Fresh run directory inside experiments/evolution_v2_20261104')
    args=parser.parse_args()
    protocol=json.loads((ROOT/'experiments/evolution_v2_20261104/protocol.json').read_text())
    path=(ROOT/args.out).resolve()
    allowed=(ROOT/'experiments/evolution_v2_20261104').resolve()
    if not path.is_relative_to(allowed) or path==allowed:
        parser.error('Output must be a fresh child directory in experiments/evolution_v2_20261104.')
    if path.exists() and any(path.iterdir()):
        parser.error('Run directory already contains evidence; choose a new --out directory.')
    path.mkdir(parents=True,exist_ok=True)
    implementation=(ROOT/'server/policy_evolution.py').read_bytes()
    (path/'implementation.py').write_bytes(implementation)
    (path/'implementation_sha256.json').write_text(json.dumps(dict(sha256=hashlib.sha256(implementation).hexdigest(),source='server/policy_evolution.py')))
    (path/'frozen_protocol.json').write_text(json.dumps(protocol,sort_keys=True,indent=2))
    result=run_evolution(path,protocol,lambda s:print(s,flush=True))
    print(json.dumps(dict(selectedVersion=result['selectedVersion'],policies=result['primaryPolicies'],
                         comparisons=result['primaryComparisons'],stress=result['stress']),ensure_ascii=False,indent=2))
