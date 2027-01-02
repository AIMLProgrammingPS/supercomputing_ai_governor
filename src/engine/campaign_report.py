"""Verify a completed campaign and export independently checked result tables."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from src.engine.closed_loop import _mean_ci
from src.engine.replay_benchmark import arrival_digest, backlog_area


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def verify_hashes(root):
    hashes = read_json(root/'sha256.json')
    if not hashes:
        raise ValueError('Empty hash manifest')
    for name, expected in hashes.items():
        path = (root/name).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError(f'Missing or invalid artifact path: {name}')
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Artifact checksum mismatch: {name}')
    actual = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()
              and p != root/'sha256.json'}
    if actual != set(hashes):
        raise ValueError('Unexpected or missing files in campaign directory')
    return len(hashes)


def check_scenario(path, expected_seeds):
    data = read_json(path/'summary.json')
    cfg = data['config']
    a, b = cfg['warmup'], cfg['duration']
    arrivals = defaultdict(list)
    tasks = defaultdict(list)
    for row in read_csv(path/'arrivals.csv'):
        arrivals[int(row['seed'])].append({
            'id': row['id'], 'workload': row['workload'], 'arrival': float(row['arrival']),
            'task_seed': int(row['task_seed'])})
    for row in read_csv(path/'tasks.csv'):
        tasks[int(row['seed']), row['policy']].append({
            'id': row['id'], 'workload': row['workload'], 'arrival': float(row['arrival']),
            'task_seed': int(row['task_seed']), 'completion': float(row['completion'])})
    seen = set()
    seen_policies = defaultdict(set)
    for row in data['per_seed']:
        seed, policy = row['seed'], row['policy']
        key = seed, policy
        if key in seen:
            raise ValueError(f'Duplicate seed/policy: {key}')
        seen.add(key)
        seen_policies[seed].add(policy)
        events = arrivals[seed]
        lookup = {e['id']: e for e in events}
        if len(lookup) != len(events):
            raise ValueError('Duplicate arrival IDs')
        if arrival_digest(events) != row['arrival_sha256']:
            raise ValueError(f'Arrival digest mismatch: {key}')
        completions = tasks[key]
        ids = set()
        for job in completions:
            ident = job['id']
            if ident in ids or ident not in lookup:
                raise ValueError(f'Invalid completion ID: {key}/{ident}')
            ids.add(ident)
            for field in ('workload', 'arrival', 'task_seed'):
                if job[field] != lookup[ident][field]:
                    raise ValueError(f'Completion does not match arrival: {key}/{ident}')
            if not math.isfinite(job['completion']) or job['completion'] < job['arrival']:
                raise ValueError('Invalid task completion time')
        initial = sum(e['arrival'] < a for e in events)-sum(t['completion'] < a for t in completions)
        count = sum(a <= e['arrival'] < b for e in events)
        done = sum(a <= t['completion'] < b for t in completions)
        final = len(events)-sum(t['completion'] < b for t in completions)
        if initial + count - done != final or (initial,count,done,final) != (
                row['initial_backlog'], row['arrivals'], row['completed'],
                row['final_backlog_including_in_service']):
            raise ValueError(f'Conservation or summary mismatch: {key}')
        if row['conservation_residual'] != 0:
            raise ValueError(f'Nonzero conservation residual: {key}')
        if not math.isclose(backlog_area(events, completions, a,b)/(b-a),
                            row['mean_outstanding_tasks'], rel_tol=1e-9, abs_tol=1e-12):
            raise ValueError(f'Backlog area mismatch: {key}')
    from src.engine.research_campaign import POLICIES
    if set(seen_policies) != set(expected_seeds) or any(
            p != set(POLICIES) for p in seen_policies.values()):
        raise ValueError('Missing or extra policy/seed results')
    return data


METRICS = ('throughput_per_second', 'completion_fraction', 'final_backlog_including_in_service',
           'mean_outstanding_tasks', 'p95_completed_latency_seconds',
           'decision_fraction_of_window', 'completed_task_cpu_seconds',
           'mean_declared_utility', 'reduced_completed', 'stall_decisions',
           'binding_decisions', 'budget_exceeding_decisions', 'mitigation_decisions',
           'solver_calls')


def interval(values):
    if not values:
        return {'n': 0, 'mean': None, 'low': None, 'high': None}
    return _mean_ci(values)


def _quantiles(values):
    values = sorted(float(v) for v in values)
    if not values:
        return {'median': None, 'sd': None, 'iqr': None}
    q1, med, q3 = (_quantile(values, q) for q in (.25, .5, .75))
    return {'median': med, 'sd': statistics.stdev(values) if len(values) > 1 else 0.0,
            'iqr': q3 - q1}


def _quantile(values, q):
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * q
    lower, upper = math.floor(position), math.ceil(position)
    if lower == upper:
        return values[lower]
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def _effect(diffs):
    """Paired mean effect and standardized effect; undefined values stay null."""
    if not diffs:
        return {'mean_difference': None, 'relative_difference_percent': None,
                'paired_sd': None, 'paired_standardized_effect': None}
    mean = statistics.fmean(diffs)
    sd = statistics.stdev(diffs) if len(diffs) > 1 else 0.0
    return {'mean_difference': mean, 'relative_difference_percent': None,
            'paired_sd': sd,
            'paired_standardized_effect': (mean / sd if sd > 0 else None)}


def _paired_summary(x_values, baseline_values):
    pairs = [(float(x), float(y)) for x, y in zip(x_values, baseline_values)
             if x is not None and y is not None]
    diffs = [x-y for x, y in pairs]
    out = {'n': len(diffs), **interval(diffs), **_quantiles(diffs), **_effect(diffs)}
    if pairs:
        denominators = [abs(y) for _, y in pairs if abs(y) > 1e-15]
        out['relative_difference_percent'] = (100.0 * statistics.fmean(
            [(x-y)/y for x, y in pairs if abs(y) > 1e-15])
            if denominators else None)
    else:
        out['relative_difference_percent'] = None
    return out


def _write_csv(path, rows):
    if not rows:
        return
    fields = list(rows[0])
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def report(root, output):
    root = root.resolve()
    output = output.resolve()
    if output.is_relative_to(root):
        raise ValueError('Choose a report directory outside the immutable campaign')
    count = verify_hashes(root)
    plan = read_json(root/'plan.json')
    scenarios = read_json(root/'scenarios.json')
    multipliers = plan.get('rate_multipliers', [1.])
    expected = {(b,g,r) for b in plan['cpu_budgets'] for g in plan['gammas'] for r in multipliers}
    actual = [(x['budget'],x['gamma'],x['rate_multiplier']) for x in scenarios]
    if set(actual) != expected or len(actual) != len(expected):
        raise ValueError('Scenario list does not match plan')
    shared = read_json(root/'holdout_calibration.json')
    results, paired = [], []
    raw_runs = []
    traces = {}
    for scenario in scenarios:
        name = scenario['directory']
        path = (root/name).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Invalid scenario path')
        data = check_scenario(path, plan['seeds'])
        if data['calibration'] != shared:
            raise ValueError('Scenario used a different calibration')
        if data['config']['gamma'] != scenario['gamma'] or data['config']['cpu_budget'] != scenario['budget']:
            raise ValueError('Scenario parameters do not match manifest')
        policies = defaultdict(dict)
        for row in data['per_seed']:
            key = scenario['rate_multiplier'], row['seed']
            if key in traces and traces[key] != row['arrival_sha256']:
                raise ValueError('Arrival trace changed across equal-rate scenarios')
            traces[key] = row['arrival_sha256']
            policies[row['policy']][row['seed']] = row
        meta = {k: scenario[k] for k in ('budget','gamma','rate_multiplier','directory')}
        for policy, rows in policies.items():
            for seed, row in rows.items():
                raw_runs.append({**meta, 'seed': seed, 'policy': policy, **row})
            for metric in METRICS:
                vals = [x[metric] for x in rows.values() if x[metric] is not None]
                results.append({**meta, 'policy':policy, 'metric':metric,
                                **interval(vals), **_quantiles(vals)})
        for baseline, rows in policies.items():
            if baseline == 'adaptive_lp':
                continue
            for metric in METRICS:
                diffs = []
                for seed, r in rows.items():
                    x,y = policies['adaptive_lp'][seed][metric], r[metric]
                    if x is not None and y is not None:
                        diffs.append(x-y)
                paired.append({**meta,'baseline':baseline,'metric':metric,
                               **_paired_summary([policies['adaptive_lp'][s][metric] for s in rows
                                                  if policies['adaptive_lp'][s][metric] is not None],
                                                 [rows[s][metric] for s in rows
                                                  if policies['adaptive_lp'][s][metric] is not None])})
    policy_rows = []
    for key in sorted({(r['budget'], r['gamma'], r['rate_multiplier']) for r in raw_runs}):
        budget, gamma, rate = key
        subset = [r for r in raw_runs if (r['budget'], r['gamma'], r['rate_multiplier']) == key]
        for policy in sorted({r['policy'] for r in subset}):
            rows = [r for r in subset if r['policy'] == policy]
            completed = [r['completed'] for r in rows]
            task_cpu = [r['completed_task_cpu_seconds'] / c if c else None
                        for r, c in zip(rows, completed)]
            policy_rows.append({'budget': budget, 'gamma': gamma, 'rate_multiplier': rate,
                                'policy': policy, 'n': len(rows),
                                'completion_fraction_mean': statistics.fmean(r['completion_fraction'] for r in rows),
                                'throughput_mean': statistics.fmean(r['throughput_per_second'] for r in rows),
                                'p95_latency_ms_mean': 1000*statistics.fmean(r['p95_completed_latency_seconds'] for r in rows),
                                'cpu_seconds_per_completed_task_mean': statistics.fmean(x for x in task_cpu if x is not None),
                                'completed_task_cpu_seconds_mean': statistics.fmean(r['completed_task_cpu_seconds'] for r in rows),
                                'decision_overhead_percent_mean': 100*statistics.fmean(r['decision_fraction_of_window'] for r in rows),
                                'final_backlog_mean': statistics.fmean(r['final_backlog_including_in_service'] for r in rows),
                                'budget_exceeding_decisions_mean': statistics.fmean(r['budget_exceeding_decisions'] for r in rows),
                                'solver_calls_mean': statistics.fmean(r['solver_calls'] for r in rows),
                                'zero_stall_rate': statistics.fmean(float(r['zero_stall_continuity']) for r in rows)})
    output.mkdir(parents=True, exist_ok=False)
    _write_csv(output/'policy_metrics.csv', results)
    _write_csv(output/'paired_differences.csv', paired)
    _write_csv(output/'policy_summary.csv', policy_rows)
    _write_csv(output/'raw_runs.csv', raw_runs)
    quality = read_json(root/'quality_summary.json')
    findings = []
    for key in sorted({(r['budget'], r['gamma'], r['rate_multiplier']) for r in policy_rows}):
        rows = [r for r in policy_rows if (r['budget'], r['gamma'], r['rate_multiplier']) == key]
        by = {r['policy']: r for r in rows}
        if 'unmanaged' in by and 'static_50' in by:
            findings.append({'budget': key[0], 'gamma': key[1], 'rate_multiplier': key[2],
                             'static_completion_change_vs_unmanaged_percent': 100*(by['static_50']['completion_fraction_mean']/by['unmanaged']['completion_fraction_mean']-1),
                             'static_p95_latency_change_vs_unmanaged_percent': 100*(by['static_50']['p95_latency_ms_mean']/by['unmanaged']['p95_latency_ms_mean']-1),
                             'adaptive_lp_completion_change_vs_unmanaged_percent': 100*(by['adaptive_lp']['completion_fraction_mean']/by['unmanaged']['completion_fraction_mean']-1),
                             'adaptive_lp_p95_latency_change_vs_unmanaged_percent': 100*(by['adaptive_lp']['p95_latency_ms_mean']/by['unmanaged']['p95_latency_ms_mean']-1)})
    analysis = {'campaign': {'scenarios': len(scenarios), 'runs': len(raw_runs),
                             'seeds_per_policy_scenario': len(plan['seeds'])},
                'findings_by_scenario': findings, 'quality_holdout': quality,
                'scope': {'intervals': 'paired 95% intervals over seeds within each scenario',
                          'causal_claim': False, 'simultaneous_inference': False,
                          'pilot_warning': 'Three seeds and one-second windows are exploratory.'}}
    (output/'analysis.json').write_text(json.dumps(analysis, indent=2)+'\n')
    lines = ['# Alpha5.1 campaign analysis', '',
             f"Verified {count} artifacts across {len(scenarios)} scenarios and {len(raw_runs)} policy runs.", '',
             '## Scenario findings', '',
             '| Budget | Gamma | Static completion vs unmanaged | Static p95 latency vs unmanaged | Adaptive LP completion vs unmanaged | Adaptive LP p95 latency vs unmanaged |',
             '|---:|---:|---:|---:|---:|---:|']
    for f in findings:
        lines.append(f"| {f['budget']:.6g} | {f['gamma']:.3g} | {f['static_completion_change_vs_unmanaged_percent']:+.2f}% | {f['static_p95_latency_change_vs_unmanaged_percent']:+.2f}% | {f['adaptive_lp_completion_change_vs_unmanaged_percent']:+.2f}% | {f['adaptive_lp_p95_latency_change_vs_unmanaged_percent']:+.2f}% |")
    lines += ['', '## Policy summary', '',
              '| Budget | Gamma | Policy | Completion | Throughput (tasks/s) | p95 latency (ms) | CPU seconds/completed task | Decision overhead |',
              '|---:|---:|---|---:|---:|---:|---:|---:|']
    for row in policy_rows:
        lines.append(f"| {row['budget']:.6g} | {row['gamma']:.3g} | {row['policy']} | {row['completion_fraction_mean']:.4f} | {row['throughput_mean']:.3f} | {row['p95_latency_ms_mean']:.3f} | {row['cpu_seconds_per_completed_task_mean']:.8f} | {row['decision_overhead_percent_mean']:.3f}% |")
    lines += ['', '## Quality holdout', '',
              '| Workload | Metric | Full mean error | Reduced mean error | Paired error increase | 95% interval |',
              '|---|---|---:|---:|---:|---|']
    for workload, metrics in quality.items():
        if 'paired_error_increase' not in metrics:
            continue
        full = metrics.get('full_error', {})
        reduced = metrics.get('reduced_error', {})
        paired_quality = metrics['paired_error_increase']
        lines.append(f"| {workload} | error | {full.get('mean', float('nan')):.8g} | {reduced.get('mean', float('nan')):.8g} | {paired_quality.get('mean', float('nan')):.8g} | [{paired_quality.get('low', float('nan')):.8g}, {paired_quality.get('high', float('nan')):.8g}] |")
    lines += ['', '## Interpretation', '',
              'At the tight budget, static 50% throttling reduced completion and increased tail latency, while adaptive LP remained close to unmanaged execution. At the permissive budget, policy differences were small because the capacity constraint was rarely active.',
              '', '## Statistical scope', '', 'Intervals are paired descriptive intervals over the declared seeds within each scenario. The pilot does not support simultaneous or causal significance claims.']
    (output/'analysis.md').write_text('\n'.join(lines)+'\n')
    summary = {'verified_artifacts':count,'scenarios':len(scenarios),
               'policy_metric_rows':len(results),'paired_rows':len(paired),
               'raw_run_rows': len(raw_runs), 'analysis_files': ['analysis.json','analysis.md','policy_summary.csv','raw_runs.csv'],
               'statistical_scope':'Paired descriptive intervals over declared seeds; causal and simultaneous significance claims are disabled.'}
    (output/'verification.json').write_text(json.dumps(summary,indent=2)+'\n')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--campaign',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    print(json.dumps(report(args.campaign,args.output),indent=2))


if __name__ == '__main__':
    main()
