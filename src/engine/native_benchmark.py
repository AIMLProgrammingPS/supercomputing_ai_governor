"""Native single-process workload experiment for measured CPU-budget scheduling.

Unlike ``closed_loop``, this module executes Python workload kernels and measures
their process CPU time and wall-clock latency. The arrival process and the
resource budget are still experimental inputs. The scheduler controls which
jobs are admitted and at which declared fidelity; it does not enforce an OS CPU
quota, pin cores, or claim physical-memory or transfer measurements.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import csv
import json
import math
import platform
import random
import statistics
import sys
import time

import numpy
import scipy
from pathlib import Path

from src.engine.closed_loop import _mean_ci, _paired_differences
from src.engine.robust_lp import Fidelity, Workload, solve_allocation
from src.engine.resource_governor import ResourceGovernor


@dataclass(frozen=True)
class NativeBenchmarkConfig:
    epochs: int = 120
    warmup_epochs: int = 20
    seeds: tuple[int, ...] = tuple(range(100, 110))
    arrival_rates: tuple[float, float] = (1.5, 1.0)
    cpu_budget_seconds_per_epoch: float = 0.006
    static_cap: float = 0.5
    gamma: float = 0.25
    decision_interval_epochs: int = 1
    calibration_repeats: int = 5
    monte_carlo_samples: int = 4_000
    pagerank_nodes: int = 24
    pagerank_full_iterations: int = 8
    reduced_work_fraction: float = 0.5
    reduced_utility: float = 0.6

    def __post_init__(self):
        integer_fields = (self.epochs, self.warmup_epochs, self.calibration_repeats,
                          self.monte_carlo_samples, self.pagerank_nodes,
                          self.pagerank_full_iterations, self.decision_interval_epochs)
        if any(isinstance(value, bool) or not isinstance(value, int)
               for value in integer_fields):
            raise ValueError("Epoch, calibration, and workload-size fields must be integers")
        if any(isinstance(seed, bool) or not isinstance(seed, int) for seed in self.seeds):
            raise ValueError("seeds must contain integers")
        if self.epochs <= self.warmup_epochs or self.warmup_epochs < 0:
            raise ValueError("Require epochs > warmup_epochs >= 0")
        if len(self.seeds) < 2 or len(set(self.seeds)) != len(self.seeds):
            raise ValueError("At least two unique seeds are required for intervals")
        if len(self.arrival_rates) != 2 or any(
                not math.isfinite(x) or x < 0 for x in self.arrival_rates):
            raise ValueError("arrival_rates must contain two finite nonnegative values")
        if not math.isfinite(self.cpu_budget_seconds_per_epoch) or self.cpu_budget_seconds_per_epoch <= 0:
            raise ValueError("CPU budget must be finite and positive")
        if not 0 < self.static_cap <= 1:
            raise ValueError("static_cap must be in (0, 1]")
        if not math.isfinite(self.gamma) or not 0 <= self.gamma <= 4:
            raise ValueError("gamma must be finite and in [0, 4]")
        if self.calibration_repeats < 2:
            raise ValueError("calibration_repeats must be at least two")
        if self.decision_interval_epochs < 1:
            raise ValueError("decision_interval_epochs must be at least one")
        if self.monte_carlo_samples < 10 or self.pagerank_nodes < 2:
            raise ValueError("Workload sizes are too small")
        if self.pagerank_full_iterations < 2:
            raise ValueError("pagerank_full_iterations must be at least two")
        if not 0 < self.reduced_work_fraction < 1:
            raise ValueError("reduced_work_fraction must be in (0, 1)")
        if not 0 < self.reduced_utility <= 1:
            raise ValueError("reduced_utility must be in (0, 1]")


def _poisson(rng: random.Random, lam: float) -> int:
    limit = math.exp(-lam)
    k, product = 0, 1.0
    while product > limit:
        k += 1
        product *= rng.random()
    return k - 1


def _monte_carlo(seed: int, samples: int) -> float:
    rng = random.Random(seed)
    hits = 0
    for _ in range(samples):
        x, y = rng.random(), rng.random()
        hits += x * x + y * y <= 1.0
    return 4.0 * hits / samples


def _pagerank_vector(seed: int, nodes: int, iterations: int) -> list[float]:
    """Compute the rank vector on a reproducible graph."""
    rng = random.Random(seed)
    edges = []
    for source in range(nodes):
        targets = {rng.randrange(nodes) for _ in range(4)}
        edges.append(tuple(targets))
    ranks = [1.0 / nodes] * nodes
    damping = 0.85
    for _ in range(iterations):
        updated = [(1.0 - damping) / nodes] * nodes
        dangling = math.fsum(ranks[i] for i, out in enumerate(edges) if not out)
        if dangling:
            share = damping * dangling / nodes
            updated = [v + share for v in updated]
        for source, out in enumerate(edges):
            if out:
                share = damping * ranks[source] / len(out)
                for target in out:
                    updated[target] += share
        ranks = updated
    return ranks


def _pagerank(seed: int, nodes: int, iterations: int) -> float:
    return math.fsum((i+1)*v for i,v in enumerate(_pagerank_vector(seed,nodes,iterations)))


def _kernel(name: str, fidelity: str, seed: int,
            config: NativeBenchmarkConfig) -> float:
    reduced = fidelity == "reduced"
    if name == "monte_carlo":
        samples = max(10, int(config.monte_carlo_samples * (
            config.reduced_work_fraction if reduced else 1.0)))
        return _monte_carlo(seed, samples)
    if name == "pagerank":
        iterations = max(1, int(config.pagerank_full_iterations * (
            config.reduced_work_fraction if reduced else 1.0)))
        return _pagerank(seed, config.pagerank_nodes, iterations)
    raise ValueError(f"Unknown native workload: {name}")


def _calibrate(config: NativeBenchmarkConfig) -> tuple[dict, tuple[Workload, ...]]:
    """Measure per-job CPU costs; use observed calibration SD as LP deviation."""
    measurements: dict[tuple[str, str], list[float]] = {}
    for workload_index, name in enumerate(("monte_carlo", "pagerank")):
        for fidelity_index, fidelity in enumerate(("full", "reduced")):
            values = []
            for rep in range(config.calibration_repeats):
                seed = 9_100_000 + 1_000_000 * workload_index + 100_000 * fidelity_index + rep
                before = time.process_time_ns()
                _kernel(name, fidelity, seed, config)
                values.append((time.process_time_ns() - before) / 1e9)
            measurements[name, fidelity] = values

    summary = {}
    model = []
    for name in ("monte_carlo", "pagerank"):
        fidelities = []
        for fidelity in ("full", "reduced"):
            values = measurements[name, fidelity]
            cost = statistics.median(values)
            deviation = statistics.stdev(values)
            if cost <= 0 or not math.isfinite(cost):
                raise RuntimeError(f"Could not measure positive CPU cost for {name}/{fidelity}")
            utility = 1.0 if fidelity == "full" else config.reduced_utility
            fidelities.append(Fidelity(fidelity, utility, {"cpu": cost}, {"cpu": deviation}))
            summary[f"{name}/{fidelity}"] = {
                "cpu_seconds_per_job_median": cost,
                "cpu_seconds_per_job_sample_sd": deviation,
                "samples": len(values),
                "raw_cpu_seconds": values,
            }
        model.append(Workload(name, 0, 1.0, tuple(fidelities)))
    return summary, tuple(model)


def _metrics(rows: list[dict], latencies_ms: list[float]) -> dict:
    if not rows:
        raise ValueError("No steady-state epochs were recorded")
    initial = sum(rows[0]["queue_before"])
    final = sum(rows[-1]["queue_after"])
    arrivals = sum(sum(row["arrivals"]) for row in rows)
    completed = sum(sum(row["completed"]) for row in rows)
    available = initial + arrivals
    wall = sum(row["wall_seconds"] for row in rows)
    cpu = sum(row["cpu_seconds"] for row in rows)
    decision = sum(row["decision_seconds"] for row in rows)
    solver = sum(row["solver_seconds"] for row in rows)
    stalls = sum(1 for row in rows
                 if sum(row["queue_before"]) + sum(row["arrivals"]) > 0
                 and sum(row["completed"]) == 0)
    return {
        "epochs": len(rows), "arrivals": arrivals,
        "initial_backlog": initial, "final_backlog": final,
        "pending_jobs_at_window_end": final,
        "completed": completed,
        "conservation_residual": initial + arrivals - completed - final,
        "completion_fraction_of_initial_backlog_plus_arrivals": (
            completed / available if available else None),
        "throughput_tasks_per_second": completed / wall if wall else 0.0,
        "wall_seconds": wall, "process_cpu_seconds": cpu,
        "process_cpu_utilization_percent": 100 * cpu / wall if wall else 0.0,
        "decision_wall_seconds": decision,
        "decision_overhead_percent_of_wall": 100 * decision / wall if wall else 0.0,
        "solver_wall_seconds": solver,
        "solver_share_of_decision_percent": 100 * solver / decision if decision else 0.0,
        "mean_completed_task_latency_ms": (
            statistics.fmean(latencies_ms) if latencies_ms else None),
        "p95_completed_task_latency_ms": _percentile95(latencies_ms),
        "completed_task_latency_samples": len(latencies_ms),
        "latency_sample_scope": "tasks completed during the measurement window only",
        "stall_epochs": stalls, "zero_stall_continuity": stalls == 0,
    }


def _percentile95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def _run_seed_policy(seed: int, policy: str, config: NativeBenchmarkConfig,
                     model: tuple[Workload, ...]) -> tuple[dict, list[dict], tuple, list[tuple]]:
    rng = random.Random(seed)
    queues: dict[str, list[dict]] = {"monte_carlo": [], "pagerank": []}
    governor = ResourceGovernor(config.gamma)
    last_cpu_signal = 0.0
    epoch_rows = []
    steady_rows = []
    steady_latencies = []
    task_events = []
    cached_plan = None
    arrivals_by_epoch = []
    fidelity_utility = {"full": 1.0, "reduced": config.reduced_utility}
    for epoch in range(config.epochs):
        epoch_cpu_start = time.process_time_ns()
        epoch_wall_start = time.perf_counter_ns()
        queue_before = [len(queues["monte_carlo"]), len(queues["pagerank"])]
        arrivals = [_poisson(rng, rate) for rate in config.arrival_rates]
        arrivals_by_epoch.append(tuple(arrivals))
        for workload_index, name in enumerate(("monte_carlo", "pagerank")):
            for job_index in range(arrivals[workload_index]):
                queues[name].append({
                    "seed": seed * 1_000_003 + epoch * 10_007 + workload_index * 997 + job_index,
                    "arrival_ns": time.perf_counter_ns(),
                    "workload": name,
                })

        current_model = tuple(Workload(w.name, float(len(queues[w.name])), w.priority,
                                       w.fidelities) for w in model)
        cpu_signal = last_cpu_signal
        if policy not in ("unmanaged", "static_50", "adaptive_lp"):
            raise ValueError(f"Unknown policy {policy}")
        replan = (policy == "unmanaged" or cached_plan is None
                  or epoch % config.decision_interval_epochs == 0)
        decision_ns = 0
        solver_ms = 0.0
        if replan:
            decision_start = time.perf_counter_ns()
            if policy == "unmanaged":
                plan = {(w.name, f.name): (w.backlog if f.name == "full" else 0.0)
                        for w in current_model for f in w.fidelities}
            elif policy == "static_50":
                allocation = solve_allocation(
                    current_model,
                    {"cpu": config.cpu_budget_seconds_per_epoch * config.static_cap},
                    0.0, whole_jobs=True)
                plan = allocation.planned
                solver_ms = allocation.solver_latency_ms
            else:
                decision = governor.decide(
                    cpu_signal, current_model,
                    {"cpu": config.cpu_budget_seconds_per_epoch}, whole_jobs=True)
                plan = decision.allocation.planned
                solver_ms = decision.allocation.solver_latency_ms
            decision_ns = time.perf_counter_ns() - decision_start
            cached_plan = dict(plan)
        else:
            plan = cached_plan

        completed = [0, 0]
        completed_fidelity_utility = 0.0
        epoch_latencies = []
        for workload_index, name in enumerate(("monte_carlo", "pagerank")):
            for fidelity in ("full", "reduced"):
                count = int(plan.get((name, fidelity), 0))
                for _ in range(count):
                    if not queues[name]:
                        break
                    job = queues[name].pop(0)
                    job_cpu_start = time.process_time_ns()
                    _kernel(name, fidelity, job["seed"], config)
                    job_cpu_seconds = (time.process_time_ns() - job_cpu_start) / 1e9
                    done_ns = time.perf_counter_ns()
                    latency_ms = (done_ns - job["arrival_ns"]) / 1e6
                    completed[workload_index] += 1
                    completed_fidelity_utility += fidelity_utility[fidelity]
                    epoch_latencies.append(latency_ms)
                    task_events.append((seed, policy, epoch, name, fidelity,
                                        job_cpu_seconds, latency_ms))

        queue_after = [len(queues["monte_carlo"]), len(queues["pagerank"])]
        epoch_cpu_seconds = (time.process_time_ns() - epoch_cpu_start) / 1e9
        epoch_wall_seconds = (time.perf_counter_ns() - epoch_wall_start) / 1e9
        row = {
            "seed": seed, "policy": policy, "epoch": epoch,
            "arrivals": arrivals, "queue_before": queue_before,
            "completed": completed, "queue_after": queue_after,
            "cpu_seconds": epoch_cpu_seconds,
            "wall_seconds": epoch_wall_seconds,
            "cpu_signal_percent": cpu_signal,
            "decision_seconds": decision_ns / 1e9,
            "solver_seconds": solver_ms / 1e3,
            "replanned": replan,
            "completed_fidelity_utility": completed_fidelity_utility,
        }
        epoch_rows.append(row)
        if epoch >= config.warmup_epochs:
            steady_rows.append(row)
            steady_latencies.extend(epoch_latencies)
        if epoch_wall_seconds > 0:
            last_cpu_signal = min(100.0, 100.0 * epoch_cpu_seconds / epoch_wall_seconds)

    metrics = _metrics(steady_rows, steady_latencies)
    metrics["mean_completed_fidelity_utility"] = (
        sum(row["completed_fidelity_utility"] for row in steady_rows)
        / max(metrics["completed"], 1))
    metrics["decision_calls"] = sum(row["replanned"] for row in steady_rows)
    metrics["plan_reuses"] = sum(not row["replanned"] for row in steady_rows)
    return metrics, epoch_rows, tuple(arrivals_by_epoch), task_events


def run_native_benchmark(config: NativeBenchmarkConfig = NativeBenchmarkConfig(),
                         output_dir: str | Path = "logs/alpha3_native") -> dict:
    """Execute actual task kernels and export measured CPU/latency telemetry."""
    calibration, model = _calibrate(config)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    epoch_path = output / "native_epoch_trace.csv"
    task_path = output / "native_task_trace.csv"
    summary_path = output / "native_summary.json"
    policies = ("unmanaged", "static_50", "adaptive_lp")
    per_seed = {policy: [] for policy in policies}
    common_arrivals = {}
    with epoch_path.open("w", newline="", encoding="utf-8") as epoch_file, \
            task_path.open("w", newline="", encoding="utf-8") as task_file:
        epoch_writer = csv.writer(epoch_file)
        task_writer = csv.writer(task_file)
        epoch_writer.writerow(("seed", "policy", "epoch", "arrival_monte_carlo",
                               "arrival_pagerank", "queue_before_monte_carlo",
                               "queue_before_pagerank", "completed_monte_carlo",
                               "completed_pagerank", "queue_after_monte_carlo",
                               "queue_after_pagerank", "process_cpu_seconds",
                               "wall_seconds", "cpu_signal_percent",
                               "decision_wall_seconds", "solver_wall_seconds",
                               "replanned", "completed_fidelity_utility"))
        task_writer.writerow(("seed", "policy", "epoch", "workload", "fidelity",
                              "task_process_cpu_seconds", "task_wall_latency_ms"))
        for seed_index, seed in enumerate(config.seeds):
            expected_arrivals = None
            offset = seed_index % len(policies)
            policy_order = policies[offset:] + policies[:offset]
            for policy in policy_order:
                metrics, rows, arrivals, task_events = _run_seed_policy(
                    seed, policy, config, model)
                if expected_arrivals is None:
                    expected_arrivals = arrivals
                elif arrivals != expected_arrivals:
                    raise RuntimeError("Policies received different seeded arrivals")
                per_seed[policy].append(metrics)
                task_writer.writerows(
                    (task_seed, task_policy, epoch, workload, fidelity,
                     f"{cpu_seconds:.9f}", f"{latency_ms:.6f}")
                    for task_seed, task_policy, epoch, workload, fidelity,
                    cpu_seconds, latency_ms in task_events)
                for row in rows:
                    epoch_writer.writerow((row["seed"], row["policy"], row["epoch"],
                                           *row["arrivals"], *row["queue_before"],
                                           *row["completed"], *row["queue_after"],
                                           f"{row['cpu_seconds']:.9f}",
                                           f"{row['wall_seconds']:.9f}",
                                           f"{row['cpu_signal_percent']:.6f}",
                                           f"{row['decision_seconds']:.9f}",
                                           f"{row['solver_seconds']:.9f}",
                                           int(row["replanned"]),
                                           f"{row['completed_fidelity_utility']:.6f}"))
            common_arrivals[str(seed)] = [list(values) for values in expected_arrivals]

    aggregate = {}
    confidence = {}
    for policy, rows in per_seed.items():
        aggregate[policy] = {}
        confidence[policy] = {}
        for metric in rows[0]:
            values = [row[metric] for row in rows]
            if (isinstance(values[0], bool) or values[0] is None
                    or not all(isinstance(value, (int, float))
                               and math.isfinite(float(value)) for value in values)):
                continue
            ci = _mean_ci(values)
            confidence[policy][metric] = ci
            aggregate[policy][metric] = ci["mean"]
        aggregate[policy]["zero_stall_continuity"] = all(
            row["zero_stall_continuity"] for row in rows)
    paired = {}
    for candidate, baseline in (("static_50", "unmanaged"),
                                ("adaptive_lp", "unmanaged"),
                                ("adaptive_lp", "static_50")):
        left, right = per_seed[candidate], per_seed[baseline]
        valid = [key for key in left[0]
                 if all(not isinstance(row[key], bool) and
                        isinstance(row[key], (int, float)) and
                        math.isfinite(float(row[key])) for row in left + right)]
        paired[f"{candidate}_minus_{baseline}"] = _paired_differences(
            [{key: row[key] for key in valid} for row in left],
            [{key: row[key] for key in valid} for row in right])
    summary = {
        "experiment": "native Python workload execution with application-level admission control",
        "native_workload_execution": True,
        "os_resource_enforcement": False,
        "process_model": "one process, sequential task kernels; no core affinity or multiprocessing",
        "measured_resources": ["process CPU seconds", "wall time", "task latency"],
        "not_measured": ["physical RSS", "Python allocation", "I/O transfer", "OS CPU quota", "multicore scaling"],
        "arrival_process": "seeded Poisson scenario input; shared across policies per seed",
        "resource_costs": "calibrated process CPU time from executed pilot kernels",
        "solver_timing_definition": (
            "HiGHS wall time reported by AllocationResult; decision wall time includes "
            "controller and Python scheduling work"),
        "replan_policy": (
            "static_50 and adaptive_lp replan every decision_interval_epochs; cached "
            "job-count allocations are reused between replans; unmanaged plans each epoch"),
        "latency_censoring_note": (
            "completed-task latency summaries exclude jobs still pending at window end; "
            "final_backlog and completion_fraction report the excluded work"),
        "reduced_fidelity_utility": config.reduced_utility,
        "config": asdict(config),
        "environment": {
            "python": sys.version,
            "numpy": numpy.__version__,
            "scipy": scipy.__version__,
            "platform": platform.platform(),
            "machine": platform.machine(),
            "logical_cpu_count": __import__("os").cpu_count(),
            "clock_resolution_seconds": time.get_clock_info("perf_counter").resolution,
        },
        "calibration": calibration,
        "policies": aggregate,
        "confidence_intervals_95_t_by_seed": confidence,
        "paired_differences_95_t_by_seed": paired,
        "per_seed": per_seed,
        "common_arrivals_by_seed": common_arrivals,
        "files": {"epoch_trace": str(epoch_path), "task_trace": str(task_path)},
    }
    summary_path.write_text(json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8")
    return summary
