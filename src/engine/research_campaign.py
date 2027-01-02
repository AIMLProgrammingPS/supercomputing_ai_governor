"""Run predeclared replay scenarios and retain calibration and quality checks."""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, replace
import hashlib
import json
import math
import platform
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy
import scipy

from src.engine.native_benchmark import NativeBenchmarkConfig, _kernel, _calibrate, _pagerank_vector as pagerank_vector
from src.engine.replay_benchmark import ReplayConfig, run
from src.engine.closed_loop import _mean_ci


def quality_rows(seeds, config):
    rows = []
    for seed in seeds:
        full = _kernel('monte_carlo', 'full', seed, config)
        small = _kernel('monte_carlo', 'reduced', seed, config)
        rows.append({'seed': seed, 'workload': 'monte_carlo',
                     'metric': 'absolute_error_against_pi',
                     'full_error': abs(full - math.pi), 'reduced_error': abs(small - math.pi)})
        full_vec = pagerank_vector(seed, config.pagerank_nodes, config.pagerank_full_iterations)
        red_iter = max(1, int(config.pagerank_full_iterations * config.reduced_work_fraction))
        red_vec = pagerank_vector(seed, config.pagerank_nodes, red_iter)
        ref_vec = pagerank_vector(seed, config.pagerank_nodes, 500)
        rows.append({'seed': seed, 'workload': 'pagerank', 'metric': 'L1_distance_to_500_iterations',
                     'full_error': math.fsum(abs(a-b) for a,b in zip(full_vec,ref_vec)),
                     'reduced_error': math.fsum(abs(a-b) for a,b in zip(red_vec,ref_vec))})
    return rows


def calibration_holdout(config, repeats):
    calibration, model = _calibrate(config)
    rows = []
    for w in model:
        for f in w.fidelities:
            for i in range(repeats):
                seed = 42000000 + i
                start = time.process_time_ns()
                _kernel(w.name, f.name, seed, config)
                measured = (time.process_time_ns()-start) / 1e9
                median, sd = f.nominal['cpu'], f.deviation['cpu']
                rows.append({'workload': w.name, 'fidelity': f.name, 'seed': seed,
                             'cpu_seconds': measured, 'calibration_median': median,
                             'calibration_sd': sd, 'exceeds_median_plus_sd': measured > median+sd})
    return calibration, model, rows


def git_info():
    result = {}
    for key, cmd in [('commit', ['git','rev-parse','HEAD']),
                     ('status_porcelain', ['git','status','--porcelain'])]:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        result[key] = proc.stdout.strip() if proc.returncode == 0 else None
    return result


def write_rows(path, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        if not rows:
            return
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def validate_plan(plan):
    required = {'duration', 'warmup', 'interval', 'rates', 'cpu_budgets', 'gammas',
                'seeds', 'calibration_repeats', 'quality_seeds', 'holdout_repeats'}
    optional = {'kernel', 'queue_threshold', 'queue_release', 'order_seed', 'integer_repair',
                'rate_multipliers'}
    if not required <= set(plan) or set(plan) - required - optional:
        raise ValueError(f'Plan must contain {sorted(required)}; optional {sorted(optional)}')
    kernel_config(plan)
    multipliers = plan.get('rate_multipliers', [1.0])
    if not isinstance(multipliers, list) or not multipliers or len(set(multipliers)) != len(multipliers) or any(
            not math.isfinite(x) or x <= 0 for x in multipliers):
        raise ValueError('Invalid rate multipliers')
    for key in ('cpu_budgets', 'gammas', 'seeds', 'quality_seeds'):
        if not isinstance(plan[key], list) or not plan[key] or len(plan[key]) != len(set(plan[key])):
            raise ValueError(f'{key} must be a nonempty list without duplicates')
    if any(type(x) is not int or x < 0 for x in plan['seeds'] + plan['quality_seeds']):
        raise ValueError('Seeds must be nonnegative integers')
    if type(plan['holdout_repeats']) is not int or plan['holdout_repeats'] < 2:
        raise ValueError('holdout_repeats must be an integer >= 2')
    for budget in plan['cpu_budgets']:
        for gamma in plan['gammas']:
            ReplayConfig(duration=plan['duration'], warmup=plan['warmup'], interval=plan['interval'],
                         rates=tuple(plan['rates']), cpu_budget=budget, gamma=gamma,
                         seeds=tuple(plan['seeds']), calibration_repeats=plan['calibration_repeats'],
                         queue_threshold=plan.get('queue_threshold', 12),
                         queue_release=plan.get('queue_release', 8),
                         integer_repair=plan.get('integer_repair', True))


def kernel_config(plan):
    options = plan.get('kernel', {})
    allowed = {'monte_carlo_samples', 'pagerank_nodes', 'pagerank_full_iterations',
               'reduced_work_fraction', 'reduced_utility'}
    if not isinstance(options, dict) or set(options)-allowed:
        raise ValueError('Unknown kernel settings')
    return NativeBenchmarkConfig(calibration_repeats=plan['calibration_repeats'], **options)


POLICIES = ('unmanaged', 'static_50', 'greedy_nominal', 'adaptive_nominal', 'adaptive_lp')


def campaign(plan, out):
    validate_plan(plan)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    (out/'plan.json').write_text(json.dumps(plan, indent=2, allow_nan=False)+'\n')
    manifest = {'git': git_info(), 'python': sys.version, 'platform': platform.platform(),
                'machine': platform.machine(), 'processor': platform.processor(),
                'numpy': numpy.__version__, 'scipy': scipy.__version__,
                'packages': subprocess.run([sys.executable,'-m','pip','freeze'],capture_output=True,text=True).stdout.splitlines(),
                'note': 'Shared calibration; serial task admission, not an OS quota study.'}
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    kernel = kernel_config(plan)
    calibration, model, holdout = calibration_holdout(kernel, plan['holdout_repeats'])
    (out/'holdout_calibration.json').write_text(json.dumps(calibration, indent=2)+'\n')
    write_rows(out/'holdout.csv', holdout)
    quality = quality_rows(plan['quality_seeds'], kernel)
    write_rows(out/'quality.csv', quality)
    diagnostic = {}
    for name in ('monte_carlo', 'pagerank'):
        values = [r for r in quality if r['workload'] == name]
        diagnostic[name] = {'full_error': _mean_ci([x['full_error'] for x in values]),
                            'reduced_error': _mean_ci([x['reduced_error'] for x in values]),
                            'paired_error_increase': _mean_ci([x['reduced_error']-x['full_error'] for x in values])}
    (out/'quality_summary.json').write_text(json.dumps(diagnostic, indent=2, allow_nan=False)+'\n')
    paths = []
    combinations = [(i,j,k,budget,gamma,rate) for i,budget in enumerate(plan['cpu_budgets'])
                    for j,gamma in enumerate(plan['gammas'])
                    for k,rate in enumerate(plan.get('rate_multipliers',[1.]))]
    order_seed = plan.get('order_seed', 74021)
    random.Random(order_seed).shuffle(combinations)
    for i,j,k,budget,gamma,rate in combinations:
        cfg = ReplayConfig(duration=plan['duration'], warmup=plan['warmup'],
                           interval=plan['interval'], rates=tuple(x*rate for x in plan['rates']),
                           cpu_budget=budget, gamma=gamma, seeds=tuple(plan['seeds']),
                           calibration_repeats=plan['calibration_repeats'],
                           reduced_utility=kernel.reduced_utility,
                           queue_threshold=plan.get('queue_threshold', 12),
                           queue_release=plan.get('queue_release', 8),
                           integer_repair=plan.get('integer_repair', True))
        name = f'budget_{i:02d}_gamma_{j:02d}'
        if len(plan.get('rate_multipliers',[1.])) > 1:
            name += f'_rate_{k:02d}'
        target = out/name
        result = run(cfg, target, shared_calibration=(calibration, model),
                     kernel_config=kernel, policies=POLICIES, order_seed=order_seed+len(paths))
        if any(row['conservation_residual'] != 0 for row in result['per_seed']):
            raise RuntimeError(f'Conservation failure in {name}')
        paths.append({'budget': budget, 'gamma': gamma, 'rate_multiplier': rate,
                      'directory': name, 'scenario_order': len(paths)})
        print(f'Completed scenario {len(paths)}/{len(combinations)}: {name}', file=sys.stderr, flush=True)
    (out/'scenarios.json').write_text(json.dumps(paths, indent=2)+'\n')
    files = sorted(p for p in out.rglob('*') if p.is_file())
    hashes = {str(p.relative_to(out)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    (out/'sha256.json').write_text(json.dumps(hashes, indent=2)+'\n')
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    paths = campaign(plan, args.output)
    print(json.dumps({'output': str(args.output), 'scenarios': paths}, indent=2))


if __name__ == '__main__':
    main()
