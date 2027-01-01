"""Seeded queueing experiment with shared arrivals and policy-specific state.

All resource coefficients, arrival rates, epoch duration, and capacities are
explicit synthetic model inputs. Results are simulated quantities, not measured
hardware performance or claims about a real endpoint.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import csv
import json
import math
from pathlib import Path
import random
import statistics

from scipy.stats import t as student_t
from typing import Callable

from src.engine.resource_governor import ResourceGovernor
from src.engine.robust_lp import Fidelity, Workload


@dataclass(frozen=True)
class BenchmarkConfig:
    epochs: int = 500
    warmup_epochs: int = 50
    seeds: tuple[int, ...] = tuple(range(100, 130))
    arrival_rates: tuple[float, float] = (1.5, 1.0)
    cpu_capacity: float = 6.0
    transfer_capacity: float = 6.0
    gamma: float = 0.25
    # Per-job service resource costs for two fidelity tiers.
    fidelity_quality: tuple[float, float] = (1.0, 0.65)
    cpu_cost: tuple[float, float] = (2.0, 1.0)
    transfer_cost: tuple[float, float] = (1.0, 0.6)
    cpu_deviation: tuple[float, float] = (0.4, 0.2)
    transfer_deviation: tuple[float, float] = (0.3, 0.1)
    cpu_threshold: float = 85.0
    queue_threshold: float = 30.0
    static_cap: float = 0.5


def _workloads(backlogs, cfg):
    result = []
    for i, name in enumerate(("monte_carlo", "pagerank")):
        result.append(Workload(name, float(backlogs[i]), 1.0, (
            Fidelity("full", cfg.fidelity_quality[0],
                     {"cpu": cfg.cpu_cost[0], "transfer": cfg.transfer_cost[0]},
                     {"cpu": cfg.cpu_deviation[0], "transfer": cfg.transfer_deviation[0]}),
            Fidelity("reduced", cfg.fidelity_quality[1],
                     {"cpu": cfg.cpu_cost[1], "transfer": cfg.transfer_cost[1]},
                     {"cpu": cfg.cpu_deviation[1], "transfer": cfg.transfer_deviation[1]}),
        )))
    return tuple(result)


def _serve(backlogs, plan, config):
    served = [0.0, 0.0]
    quality = [0.0, 0.0]
    for i, name in enumerate(("monte_carlo", "pagerank")):
        for f, q in (("full", config.fidelity_quality[0]), ("reduced", config.fidelity_quality[1])):
            amount = min(backlogs[i] - served[i], max(0.0, plan.get((name, f), 0.0)))
            served[i] += amount
            quality[i] += amount * q
    cpu_use = sum(plan.get((name, f), 0) * cost
                  for name, costs in zip(("monte_carlo","pagerank"), [config.cpu_cost]*2)
                  for f, cost in zip(("full","reduced"), costs))
    transfer_use = sum(plan.get((name, f), 0) * cost
                       for name in ("monte_carlo","pagerank")
                       for f, cost in zip(("full","reduced"), config.transfer_cost))
    return served, quality, cpu_use, transfer_use


def _metrics(rows):
    if not rows:
        raise ValueError("No steady-state observations")
    initial_backlog = sum(rows[0]["queue_before"])
    final_backlog = sum(rows[-1]["queue_after"])
    done = [sum(r["completed"]) for r in rows]
    latency = [sum(r["queue_before"]) / max(sum(r["served"]), 1e-12) for r in rows]
    unfinished = sum(sum(r["queue_after"]) for r in rows)
    arrivals = sum(sum(r["arrivals"]) for r in rows)
    completed = sum(done)
    served_epochs = sum(1 for r in rows if sum(r["served"]) > 1e-12)
    # Simulated work is continuously served when any backlog exists and
    # the policy supplies positive service in that epoch.
    stall = sum(1 for r in rows if sum(r["queue_before"]) > 0 and sum(r["served"]) <= 1e-12)
    return {
        "epochs": len(rows), "arrivals": arrivals,
        "initial_backlog": initial_backlog, "final_backlog": final_backlog,
        "completed": completed,
        "conservation_residual": initial_backlog + arrivals - completed - final_backlog,
        "throughput_jobs_per_epoch": completed / len(rows),
        "unfinished_backlog_area_jobs": unfinished,
        "p95_approx_queue_delay_epochs": sorted(latency)[math.ceil(.95*len(latency))-1],
        "stall_epochs": stall, "zero_stall_continuity": stall == 0,
        "service_epochs": served_epochs,
        "mean_cpu_resource_use": sum(r["cpu_use"] for r in rows)/len(rows),
        "mean_transfer_use": sum(r["transfer_use"] for r in rows)/len(rows),
        "mean_fidelity": sum(sum(r["quality"]) for r in rows)/max(completed,1e-12),
    }


def run_closed_loop(config: BenchmarkConfig = BenchmarkConfig(), output_dir="logs/alpha2") -> dict:
    if config.epochs <= config.warmup_epochs or not config.seeds:
        raise ValueError("Require epochs > warmup and at least one seed")
    if not 0 < config.static_cap <= 1:
        raise ValueError("static_cap must be in (0,1]")
    policies = ("unmanaged", "static_50", "adaptive_lp")
    per_seed = {p: [] for p in policies}
    trace_path = Path(output_dir)
    trace_path.mkdir(parents=True, exist_ok=True)
    trace_file = trace_path / "closed_loop_trace.csv"
    summary_file = trace_path / "closed_loop_summary.json"
    traces = []
    for seed in config.seeds:
        rng = random.Random(seed)
        # Common exogenous arrival sequence: policy actions affect only endogenous
        # service and backlog, never the arrival stream.
        arrivals = [(rng.poisson(lam) if hasattr(rng, "poisson") else
                     _poisson(rng, lam)) for _ in range(config.epochs)
                    for lam in config.arrival_rates]
        arrivals = [tuple(arrivals[i:i+2]) for i in range(0,len(arrivals),2)]
        for policy in policies:
            queue = [0.0, 0.0]
            governor = ResourceGovernor(config.gamma)
            samples = []
            for k, incoming in enumerate(arrivals):
                before = queue.copy()
                queue = [queue[i] + incoming[i] for i in range(2)]
                workloads = _workloads(queue, config)
                if policy == "unmanaged":
                    # Full fidelity, no resource cap: this baseline may overload.
                    plan = {(w.name, f.name): w.backlog if f.name == "full" else 0.0
                            for w in workloads for f in w.fidelities}
                elif policy == "static_50":
                    from src.engine.robust_lp import solve_allocation
                    plan = solve_allocation(workloads, {"cpu": config.cpu_capacity*config.static_cap,
                        "transfer": config.transfer_capacity*config.static_cap}, 0).planned
                else:
                    decision = governor.decide(50.0, workloads,
                        {"cpu": config.cpu_capacity, "transfer": config.transfer_capacity})
                    plan = decision.allocation.planned
                served, quality, cpu, transfer = _serve(queue, plan, config)
                queue = [max(0.0, queue[i] - served[i]) for i in range(2)]
                rec = {"seed":seed,"policy":policy,"epoch":k,"arrivals":incoming,
                       "queue_before":before,"queue_after":queue.copy(),"served":served,
                       "completed":served,"quality":quality,"cpu_use":cpu,
                       "transfer_use":transfer}
                traces.append(rec)
                if k >= config.warmup_epochs:
                    samples.append(rec)
            per_seed[policy].append(_metrics(samples))
    with trace_file.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("seed","policy","epoch","arrival_a","arrival_b","queue_a","queue_b",
                         "served_a","served_b","next_queue_a","next_queue_b","cpu_use","transfer_use"))
        for r in traces:
            writer.writerow((r["seed"],r["policy"],r["epoch"],*r["arrivals"],
                *r["queue_before"],*r["served"],*r["queue_after"],r["cpu_use"],r["transfer_use"]))
    aggregate = {p: _aggregate(per_seed[p]) for p in policies}
    confidence = {p: _confidence_by_metric(per_seed[p]) for p in policies}
    paired = {
        f"{candidate}_minus_{baseline}": _paired_differences(
            per_seed[candidate], per_seed[baseline]
        )
        for candidate, baseline in (("static_50", "unmanaged"),
                                    ("adaptive_lp", "unmanaged"),
                                    ("adaptive_lp", "static_50"))
    }
    summary = {"model":"synthetic discrete-time queueing simulation",
        "empirical_hardware_measurements":False,"config":asdict(config),"policies":aggregate,
        "confidence_intervals_95_t_by_seed": confidence,
        "paired_differences_95_t_by_seed": paired,
        "per_seed":per_seed,"files":{"trace":str(trace_file)}}
    summary_file.write_text(json.dumps(summary,indent=2))
    return summary


def _poisson(rng, lam):
    limit, k, product = math.exp(-lam), 0, 1.0
    while product > limit:
        k += 1
        product *= rng.random()
    return k-1


def _aggregate(samples):
    keys = samples[0].keys()
    out = {}
    for k in keys:
        vals = [x[k] for x in samples]
        if isinstance(vals[0], bool):
            out[k] = all(vals)
        else:
            out[k] = sum(vals)/len(vals)
    return out


def _mean_ci(values):
    """Two-sided 95% Student-t interval across independent seeds."""
    values = [float(v) for v in values]
    n = len(values)
    mean = statistics.fmean(values)
    if n < 2:
        return {"n": n, "mean": mean, "low": None, "high": None}
    sem = statistics.stdev(values) / math.sqrt(n)
    margin = float(student_t.ppf(0.975, n-1)) * sem
    return {"n": n, "mean": mean, "low": mean-margin, "high": mean+margin}


def _confidence_by_metric(seed_metrics):
    result = {}
    for metric in seed_metrics[0]:
        values = [row[metric] for row in seed_metrics]
        if isinstance(values[0], bool):
            continue
        result[metric] = _mean_ci(values)
    return result


def _paired_differences(candidate, baseline):
    """Paired per-seed candidate-minus-baseline intervals, preserving seed match."""
    if len(candidate) != len(baseline):
        raise ValueError("Paired policy summaries must have equal seed counts")
    result = {}
    for metric in candidate[0]:
        if isinstance(candidate[0][metric], bool) or isinstance(baseline[0][metric], bool):
            continue
        result[metric] = _mean_ci([
            x[metric]-y[metric] for x, y in zip(candidate, baseline)
        ])
    return result
