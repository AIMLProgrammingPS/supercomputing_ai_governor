"""Single-process, scheduled-arrival pilot. See docs/replay_benchmark.md.

This is an application admission experiment, not an operating system quota.
"""
from __future__ import annotations

import argparse
from collections import deque
from dataclasses import asdict, dataclass, replace
import csv
import hashlib
import json
import math
import platform
import random
import statistics
import sys
import time
from pathlib import Path

import numpy
import scipy

from src.engine.closed_loop import _mean_ci
from src.engine.native_benchmark import NativeBenchmarkConfig, _calibrate, _kernel
from src.engine.resource_governor import ResourceGovernor
from src.governor.agent import ControllerConfig


@dataclass(frozen=True)
class ReplayConfig:
    duration: float = 2.0
    warmup: float = 0.4
    interval: float = 0.05
    rates: tuple[float, float] = (20.0, 15.0)
    cpu_budget: float = 0.015
    gamma: float = 0.25
    seeds: tuple[int, ...] = (100, 101, 102)
    calibration_repeats: int = 20
    reduced_utility: float = 0.6
    queue_threshold: float = 5000.0
    queue_release: float = 4000.0
    integer_repair: bool = False

    def __post_init__(self):
        if not all(math.isfinite(x) for x in (self.duration, self.warmup, self.interval, self.cpu_budget, self.gamma, self.reduced_utility, *self.rates)):
            raise ValueError('All numeric parameters must be finite')
        if not 0 <= self.warmup < self.duration or self.interval <= 0 or self.cpu_budget <= 0:
            raise ValueError('Require 0 <= warmup < duration and positive interval/budget')
        if len(self.rates) != 2 or any(x < 0 for x in self.rates):
            raise ValueError('Expected two nonnegative rates per second')
        if not 0 <= self.gamma <= 4 or not 0 < self.reduced_utility <= 1:
            raise ValueError('Invalid gamma or declared utility')
        if len(self.seeds) < 2 or len(set(self.seeds)) != len(self.seeds):
            raise ValueError('At least two distinct seeds are required')
        ControllerConfig(queue_threshold=self.queue_threshold, queue_release=self.queue_release)
        if not isinstance(self.integer_repair, bool):
            raise ValueError('integer_repair must be boolean')
        if self.calibration_repeats < 2:
            raise ValueError('At least two calibration repetitions are required')


def make_arrivals(seed: int, config: ReplayConfig) -> list[dict]:
    """Poisson arrivals in seconds relative to start, independent of policy."""
    events = []
    for index, (name, rate) in enumerate(zip(('monte_carlo', 'pagerank'), config.rates)):
        rng = random.Random(seed * 1009 + index)
        t = 0.0
        n = 0
        while rate > 0:
            t += rng.expovariate(rate)
            if t >= config.duration:
                break
            events.append({'id': f'{index}-{n}', 'workload': name, 'arrival': t,
                           'task_seed': seed * 1000003 + index * 100000 + n})
            n += 1
    return sorted(events, key=lambda e: (e['arrival'], e['id']))


def arrival_digest(events: list[dict]) -> str:
    return hashlib.sha256(json.dumps(events, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def fixed_plan(workloads, budget):
    """FIFO by workload order, full fidelity, nominal CPU budget, no solver."""
    plan = {}
    remaining = budget
    for w in workloads:
        full = next(f for f in w.fidelities if f.name == 'full')
        cost = full.nominal['cpu']
        n = min(int(w.backlog), int((remaining + 1e-15) / cost)) if cost > 0 else int(w.backlog)
        plan[(w.name, 'full')] = n
        remaining = max(0.0, remaining - n * cost)
    return plan


def greedy_plan(workloads, budget):
    """Nominal utility per CPU second; same fidelity tiers and total budget."""
    plan = {(w.name,f.name): 0 for w in workloads for f in w.fidelities}
    # If all demand at highest quality fits, do that before ranking options.
    best = [(w,max(w.fidelities,key=lambda f:f.quality)) for w in workloads]
    if math.fsum(w.backlog*f.nominal['cpu'] for w,f in best) <= budget:
        for w,f in best:
            plan[w.name,f.name] = int(w.backlog)
        return plan
    left = {w.name: int(w.backlog) for w in workloads}
    choices = sorted(((w, f) for w in workloads for f in w.fidelities),
                     key=lambda t: (-t[0].priority*t[1].quality/max(t[1].nominal['cpu'], 1e-15),
                                    t[0].name, t[1].name))
    for w, f in choices:
        cost = f.nominal['cpu']
        count = min(left[w.name], int((budget + 1e-15)/cost)) if cost > 0 else left[w.name]
        plan[w.name, f.name] = count
        left[w.name] -= count
        budget = max(0.0, budget-count*cost)
    return plan


def backlog_area(events, completions, start, end):
    """Exact task-seconds outstanding in the window, including in-service work."""
    done_at = {x['id']: x['completion'] for x in completions}
    return math.fsum(max(0., min(end, done_at.get(e['id'], end)) -
                         max(start, e['arrival'])) for e in events)


def summarize(events, completions, start, end, decisions, cpu_seconds, config):
    """Window accounting includes in-service jobs and arrivals during execution."""
    before = {e['id'] for e in events if e['arrival'] < start}
    during = {e['id'] for e in events if start <= e['arrival'] < end}
    done_before = {x['id'] for x in completions if x['completion'] < start}
    done_window = [x for x in completions if start <= x['completion'] < end]
    initial = len(before - done_before)
    done = len(done_window)
    arrivals_to_end = {e['id'] for e in events if e['arrival'] < end}
    done_to_end = {x['id'] for x in completions if x['completion'] < end}
    final = len(arrivals_to_end - done_to_end)
    latencies = sorted(x['completion'] - x['arrival'] for x in done_window)
    n = len(latencies)
    measured = [x for x in decisions if start <= x['time'] < end]
    decision_time = sum(max(0., min(end, x['time']+x['wall_seconds'])-max(start,x['time'])) for x in decisions)
    stalls = sum(x.get('pending', 0) > 0 and x.get('completed_in_cycle', 0) == 0 for x in measured)
    by_class = {}
    for name in ('monte_carlo', 'pagerank'):
        a = sum(e.get('workload') == name and e['id'] in during for e in events)
        d = sum(x.get('workload') == name for x in done_window)
        pending = sum(e.get('workload') == name and e['id'] in arrivals_to_end-done_to_end for e in events)
        by_class[name] = {'arrivals': a, 'completed': d, 'unfinished': pending}
    return {'initial_backlog': initial, 'arrivals': len(during), 'completed': done,
            'final_backlog_including_in_service': final,
            'conservation_residual': initial + len(during) - done - final,
            'completion_fraction': done / (initial + len(during)) if initial + len(during) else None,
            'throughput_per_second': done / (end - start),
            'mean_completed_latency_seconds': statistics.fmean(latencies) if n else None,
            'p95_completed_latency_seconds': latencies[math.ceil(.95*n)-1] if n else None,
            'completed_latency_samples': n,
            'decision_wall_seconds': decision_time,
            'decision_fraction_of_window': decision_time / (end - start),
            'decision_calls': len(measured), 'process_cpu_seconds_total_run': cpu_seconds,
            'window_seconds': end-start,
            'reduced_completed': sum(x['fidelity'] == 'reduced' for x in done_window),
            'mean_outstanding_tasks': backlog_area(events, completions, start, end)/(end-start),
            'stall_decisions': stalls,
            'zero_stall_continuity': stalls == 0,
            'budget_exceeding_decisions': sum(bool(x.get('budget_exceeded')) for x in measured),
            'nonempty_decisions': sum(x.get('pending', 0) > 0 for x in measured),
            'binding_decisions': sum(bool(x.get('binding')) for x in measured),
            'mitigation_decisions': sum(bool(x.get('mitigation')) for x in measured),
            'solver_calls': sum(x.get('solver') == 'highs-ds' for x in measured),
            'completed_task_cpu_seconds': math.fsum(x.get('task_cpu_seconds', 0.0) for x in done_window),
            'mean_declared_utility': (statistics.fmean(1. if x['fidelity']=='full' else config.reduced_utility
                                                       for x in done_window) if done_window else None),
            'by_workload': by_class}


def run_policy(events, policy, config, model, kernel_config):
    if policy not in ('unmanaged', 'static_50', 'greedy_nominal', 'adaptive_nominal', 'adaptive_lp'):
        raise ValueError('Unknown policy')
    queues = {w.name: deque() for w in model}
    governor = ResourceGovernor(0.0 if policy == 'adaptive_nominal' else config.gamma,
                                ControllerConfig(queue_threshold=config.queue_threshold,
                                                 queue_release=config.queue_release))
    completed, decisions = [], []
    cursor = 0
    origin = time.perf_counter()
    cpu_start = time.process_time()
    next_tick = 0.0
    last_cpu_signal = 0.0
    previous_sample_wall = origin
    previous_sample_cpu = cpu_start
    while True:
        now = time.perf_counter() - origin
        if now >= config.duration:
            break
        if now < next_tick:
            time.sleep(next_tick - now)
            now = time.perf_counter() - origin
            if now >= config.duration:
                break
        sample_wall = time.perf_counter()
        sample_cpu = time.process_time()
        gap = sample_wall - previous_sample_wall
        last_cpu_signal = (min(100.0, max(0.0, 100*(sample_cpu-previous_sample_cpu)/gap))
                           if decisions and gap else 0.0)
        previous_sample_wall, previous_sample_cpu = sample_wall, sample_cpu
        while cursor < len(events) and events[cursor]['arrival'] <= now:
            queues[events[cursor]['workload']].append(events[cursor])
            cursor += 1
        current = tuple(replace(w, backlog=float(len(queues[w.name]))) for w in model)
        decision_start = time.perf_counter()
        solver_seconds = 0.0
        solver = "none"
        mitigation = False
        effective_budget = None
        worst_use = None
        if policy == 'unmanaged':
            plan = {(w.name, 'full'): int(w.backlog) for w in current}
        elif policy == 'static_50':
            effective_budget = config.cpu_budget * .5
            plan = fixed_plan(current, effective_budget)
        elif policy == 'greedy_nominal':
            effective_budget = config.cpu_budget
            plan = greedy_plan(current, effective_budget)
        else:
            result = governor.decide(last_cpu_signal, current, {'cpu': config.cpu_budget}, whole_jobs=True, repair=config.integer_repair)
            plan = result.allocation.planned
            solver_seconds = result.allocation.solver_latency_ms / 1000
            solver = result.allocation.solver
            mitigation = result.pressure.mitigation
            effective_budget = result.allocation.capacities['cpu']
            worst_use = result.allocation.worst_case_use['cpu']
        decision_end = time.perf_counter()
        nominal_use = math.fsum(f.nominal['cpu']*plan.get((w.name,f.name),0)
                                for w in current for f in w.fidelities)
        pending = sum(int(w.backlog) for w in current)
        planned = sum(plan.values())
        decision_row = {'time': decision_start-origin, 'wall_seconds': decision_end-decision_start,
                        'solver_seconds': solver_seconds, 'solver': solver, 'pending': pending,
                        'planned': planned, 'cpu_signal_percent': last_cpu_signal,
                        'mitigation': mitigation, 'budget': effective_budget,
                        'nominal_use': nominal_use, 'worst_case_use': worst_use,
                        'binding': effective_budget is not None and planned < pending}
        decisions.append(decision_row)
        before_count = len(completed)
        stop = False
        for w in current:
            for fidelity in ('full', 'reduced'):
                for _ in range(int(plan.get((w.name, fidelity), 0))):
                    if not queues[w.name]:
                        break
                    if time.perf_counter() - origin >= config.duration:
                        stop = True
                        break
                    job = queues[w.name].popleft()
                    task_cpu_start = time.process_time()
                    output = _kernel(w.name, fidelity, job['task_seed'], kernel_config)
                    task_cpu = time.process_time()-task_cpu_start
                    done = time.perf_counter() - origin
                    completed.append({**job, 'fidelity': fidelity, 'completion': done,
                                      'task_cpu_seconds': task_cpu,
                                      'output': output})
                if stop:
                    break
            if stop:
                break
        decision_row['completed_in_cycle'] = len(completed)-before_count
        decision_row['actual_task_cpu_seconds'] = math.fsum(x['task_cpu_seconds'] for x in completed[before_count:])
        decision_row['budget_exceeded'] = (effective_budget is not None and
                                            decision_row['actual_task_cpu_seconds'] > effective_budget)
        # Skip elapsed ticks instead of granting budgets for intervals already missed.
        after = time.perf_counter() - origin
        next_tick = max(next_tick + config.interval, (math.floor(after / config.interval) + 1) * config.interval)
    cpu_seconds = time.process_time() - cpu_start
    return summarize(events, completed, config.warmup, config.duration, decisions, cpu_seconds, config), completed, decisions


def fidelity_check(seeds, kernel_config):
    rows = []
    for seed in seeds:
        for name in ('monte_carlo', 'pagerank'):
            full = _kernel(name, 'full', seed, kernel_config)
            reduced = _kernel(name, 'reduced', seed, kernel_config)
            rows.append({'seed': seed, 'workload': name, 'full_output': full,
                         'reduced_output': reduced, 'absolute_output_difference': abs(full-reduced),
                         'full_pi_absolute_error': abs(full-math.pi) if name == 'monte_carlo' else None,
                         'reduced_pi_absolute_error': abs(reduced-math.pi) if name == 'monte_carlo' else None})
    return rows


def write_csv(path, rows, fields):
    with path.open('w', newline='', encoding='utf8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run(config: ReplayConfig, output_dir: Path, *, shared_calibration=None, kernel_config=None,
        policies=('unmanaged', 'static_50', 'adaptive_lp'), order_seed=0):
    output_dir.mkdir(parents=True, exist_ok=True)
    kc = kernel_config or NativeBenchmarkConfig(calibration_repeats=config.calibration_repeats,
                                                reduced_utility=config.reduced_utility)
    calibration, model = shared_calibration if shared_calibration is not None else _calibrate(kc)
    results, task_rows, decision_rows, arrival_rows = [], [], [], []
    base_order = list(policies)
    random.Random(order_seed).shuffle(base_order)
    for i, seed in enumerate(config.seeds):
        events = make_arrivals(seed, config)
        digest = arrival_digest(events)
        arrival_rows.extend({'seed': seed, **e} for e in events)
        order = base_order[i % len(policies):] + base_order[:i % len(policies)]
        for order_index, policy in enumerate(order):
            summary, completed, decisions = run_policy(events, policy, config, model, kc)
            results.append({'seed': seed, 'policy': policy, 'arrival_sha256': digest, 'order_index': order_index, **summary})
            task_rows.extend({'seed': seed, 'policy': policy, **x} for x in completed)
            decision_rows.extend({'seed': seed, 'policy': policy, **x} for x in decisions)
    diffs = {}
    metrics = ('throughput_per_second', 'final_backlog_including_in_service',
               'p95_completed_latency_seconds', 'decision_fraction_of_window',
               'mean_outstanding_tasks', 'completion_fraction', 'mean_declared_utility',
               'completed_task_cpu_seconds', 'stall_decisions', 'budget_exceeding_decisions')
    for baseline in (p for p in policies if p != 'adaptive_lp'):
        diffs[baseline] = {}
        for metric in metrics:
            pairs = []
            for seed in config.seeds:
                a = next(x for x in results if x['seed'] == seed and x['policy'] == 'adaptive_lp')[metric]
                b = next(x for x in results if x['seed'] == seed and x['policy'] == baseline)[metric]
                if a is not None and b is not None:
                    pairs.append(a-b)
            diffs[baseline][metric] = {'n_pairs': len(pairs), 'interval': _mean_ci(pairs) if pairs else None}
    fidelity = fidelity_check(config.seeds, kc)
    write_csv(output_dir/'arrivals.csv', arrival_rows, ['seed','id','workload','arrival','task_seed'])
    write_csv(output_dir/'tasks.csv', task_rows, ['seed','policy','id','workload','arrival','task_seed','fidelity','completion','task_cpu_seconds','output'])
    write_csv(output_dir/'decisions.csv', decision_rows, ['seed','policy','time','wall_seconds','solver_seconds','solver','pending','planned',
                   'cpu_signal_percent','mitigation','budget','nominal_use','worst_case_use','binding',
                   'completed_in_cycle','actual_task_cpu_seconds','budget_exceeded'])
    write_csv(output_dir/'fidelity.csv', fidelity, ['seed','workload','full_output','reduced_output','absolute_output_difference','full_pi_absolute_error','reduced_pi_absolute_error'])
    summary = {'experiment': 'scheduled-arrival application admission pilot', 'config': asdict(config),
               'environment': {'python': sys.version, 'platform': platform.platform(),
                               'numpy': numpy.__version__, 'scipy': scipy.__version__},
               'calibration': calibration, 'policy_order_seed': order_seed, 'per_seed': results, 'adaptive_minus_baseline': diffs,
               'limitations': ['single process; no OS quota', 'completed-only latency is censored',
                               'declared utility is not validated accuracy', 'experimental pilot']}
    (output_dir/'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False)+'\n', encoding='utf8')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--duration', type=float, default=2.0)
    parser.add_argument('--warmup', type=float, default=.4)
    parser.add_argument('--interval', type=float, default=.05)
    parser.add_argument('--cpu-budget', type=float, default=.015)
    parser.add_argument('--gamma', type=float, default=.25)
    parser.add_argument('--seeds', type=int, default=3)
    parser.add_argument('--output', type=Path, default=Path('logs/replay_pilot'))
    args = parser.parse_args()
    config = ReplayConfig(duration=args.duration, warmup=args.warmup, interval=args.interval,
                          cpu_budget=args.cpu_budget, gamma=args.gamma, seeds=tuple(range(100,100+args.seeds)))
    data = run(config, args.output)
    print(json.dumps({'output': str(args.output), 'per_seed': data['per_seed'],
                      'adaptive_minus_baseline': data['adaptive_minus_baseline']}, indent=2))


if __name__ == '__main__':
    main()
