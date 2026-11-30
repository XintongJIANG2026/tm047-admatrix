"""Run bounded synthetic experiments. No network, private files or live state."""
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'server'))
from research_lab import run_suite

if __name__=='__main__':
    out=ROOT/'experiments/research_lab_20261103';out.mkdir(parents=True,exist_ok=True)
    result, checkpoint, events=run_suite()
    (out/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    (out/'policy_checkpoint.json').write_text(json.dumps(checkpoint,sort_keys=True))
    (out/'events.jsonl').write_text(''.join(json.dumps(e,ensure_ascii=False)+'\n' for e in events))
    print(json.dumps(dict(incrementality=result['incrementality'],
                         policies=result['reinforcementLearning']['baselines'],
                         gate=result['harness']['gate']),ensure_ascii=False,indent=2))
