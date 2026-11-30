"""Bounded synthetic benchmark; never calls an external service.

This is an engineering timing probe, not an advertising effectiveness result.
"""
import argparse
import json
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import core


def fixture(n):
    return [dict(date=f'2026-09-{i % 28 + 1:02d}', channel=f'渠道{i % 4}', product=f'SKU{i}',
                 spend=100.0 + i % 20, revenue=(100.0 + i % 20) * (1 + i % 7),
                 orders=4.0, clicks=100.0, impressions=1000.0) for i in range(n)]


def timeout(signum, frame):
    raise TimeoutError('time budget exceeded')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--sizes', nargs='+', type=int, default=[128, 1024, 8192])
    p.add_argument('--timeout', type=int, default=8)
    args = p.parse_args()
    signal.signal(signal.SIGALRM, timeout)
    results = []
    for n in args.sizes:
        ds = core.Dataset(fixture(n), source='benchmark', filename='synthetic').with_contract({
            'currency': 'CNY', 'amountUnit': 'yuan', 'attributionWindow': '性能探针合成同口径',
            'revenueBasis': 'platform_attributed', 'confirmed': True, 'comparable': True,
        })
        for operation in ['summary', 'ask', 'optimize']:
            started = time.perf_counter()
            signal.alarm(args.timeout)
            try:
                if operation == 'summary': ds.summary()
                elif operation == 'ask': ds.ask('各渠道 ROAS 排名')
                else: ds.optimize(10000)
                result = dict(rows=n, operation=operation, seconds=round(time.perf_counter() - started, 6), status='ok')
            except TimeoutError:
                result = dict(rows=n, operation=operation, seconds=round(time.perf_counter() - started, 6), status='timeout')
            finally:
                signal.alarm(0)
            results.append(result)
            print(json.dumps(result), flush=True)
            if result['status'] == 'timeout':
                print(json.dumps(dict(results=results)), flush=True)
                return
    print(json.dumps(dict(results=results)), flush=True)


if __name__ == '__main__':
    main()
