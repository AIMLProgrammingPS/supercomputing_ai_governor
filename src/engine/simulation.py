"""
The Journal of Supercomputing (Springer Nature)
Track: Simulation-Powered Innovation: Driving the Future of Digital Ecosystems
Description: Structural digital ecosystem simulation generating production-grade host 
             computational workloads and gathering hardware diagnostics using psutil.
"""

from __future__ import annotations

import time
import math
import random
import csv
import os
from concurrent.futures import ThreadPoolExecutor
from src.engine.resource_governor import SimulationWorkloadGovernor
from src.utils.logger import log_event

try:
    import psutil
except ModuleNotFoundError:
    psutil = None

BASE_MONTE_CARLO_ITERATIONS = 8_000
BASE_PAGERANK_NODES = 200
SAMPLING_INTERVAL_SECONDS = 0.10
_LAST_PSUTIL_CPU_LOAD = None

def execute_monte_carlo_pricing(iterations: int = BASE_MONTE_CARLO_ITERATIONS, workers: int = 1):
    """Runs a Monte Carlo European call option kernel."""
    workers = max(1, workers)

    def price_slice(slice_iterations: int):
        spot_price = 100.0
        strike_price = 101.0
        risk_free_rate = 0.03
        volatility = 0.20
        maturity_years = 1.0
        payoff_total = 0.0
        drift = (risk_free_rate - 0.5 * volatility * volatility) * maturity_years
        diffusion = volatility * math.sqrt(maturity_years)
        for _ in range(slice_iterations):
            terminal_price = spot_price * math.exp(drift + diffusion * random.gauss(0.0, 1.0))
            payoff_total += max(terminal_price - strike_price, 0.0)
        return math.exp(-risk_free_rate * maturity_years) * payoff_total

    base, remainder = divmod(max(1, iterations), workers)
    slices = [base + (1 if worker < remainder else 0) for worker in range(workers)]
    with ThreadPoolExecutor(max_workers=workers) as executor:
        total_payoff = sum(executor.map(price_slice, slices))
    return total_payoff / max(1, iterations)

def execute_pagerank_graph(nodes: int = BASE_PAGERANK_NODES, iterations: int = 3):
    """Runs dense PageRank-style power iteration over a stochastic graph."""
    nodes = max(2, nodes)
    damping = 0.85
    teleport = (1.0 - damping) / nodes
    matrix = []
    for _ in range(nodes):
        row = [random.random() for _ in range(nodes)]
        row_sum = sum(row) + 1e-9
        matrix.append([value / row_sum for value in row])

    vector = [1.0 / nodes] * nodes
    for _ in range(max(1, iterations)):
        new_vector = [teleport] * nodes
        for i in range(nodes):
            for j in range(nodes):
                new_vector[i] += damping * matrix[j][i] * vector[j]
        norm = sum(new_vector) + 1e-9
        vector = [value / norm for value in new_vector]
    return vector

def apply_policy_to_workload(policy: dict) -> dict:
    scale = float(policy.get("approximation_scale", 1.0))
    return {
        "iterations": max(1_000, int(BASE_MONTE_CARLO_ITERATIONS * scale)),
        "nodes": max(40, int(BASE_PAGERANK_NODES * scale)),
        "workers": max(1, int(policy.get("allocated_cores", 1))),
    }

def estimate_pending_tasks(cpu_load: float, workload: dict, stress_multiplier: float = 1.0) -> int:
    load_pressure = max(0.0, cpu_load / 100.0)
    work_units = workload["iterations"] / BASE_MONTE_CARLO_ITERATIONS
    graph_units = (workload["nodes"] / BASE_PAGERANK_NODES) ** 2
    queue_pressure = 500 + (4500 * load_pressure) + (3000 * max(work_units, graph_units))
    return int(queue_pressure * max(1.0, stress_multiplier))

def cpu_sampler_name() -> str:
    return "psutil" if psutil is not None else "loadavg_fallback"

def sample_cpu_percent() -> tuple[float, str]:
    global _LAST_PSUTIL_CPU_LOAD

    if psutil is not None:
        for _ in range(3):
            cpu_times = psutil.cpu_times_percent(interval=SAMPLING_INTERVAL_SECONDS)
            total = sum(cpu_times)
            if total > 0.0:
                _LAST_PSUTIL_CPU_LOAD = max(0.0, min(100.0, 100.0 - cpu_times.idle))
                return _LAST_PSUTIL_CPU_LOAD, "psutil"
        if _LAST_PSUTIL_CPU_LOAD is not None:
            return _LAST_PSUTIL_CPU_LOAD, "psutil_cached"

    try:
        one_minute_load, _, _ = os.getloadavg()
        cores = os.cpu_count() or 1
        return min(100.0, (one_minute_load / cores) * 100.0), "loadavg_fallback"
    except OSError:
        return random.uniform(25.0, 50.0), "random_fallback"

def execute_governed_workload(policy: dict):
    workload = apply_policy_to_workload(policy)
    start_time = time.perf_counter()
    execute_monte_carlo_pricing(workload["iterations"], workload["workers"])
    execute_pagerank_graph(workload["nodes"])
    workload["duration_ms"] = (time.perf_counter() - start_time) * 1000.0
    return workload

def calculate_policy_savings(policy: dict) -> float:
    if policy["execution_mode"] == "APPROXIMATED_ROBUST_LP":
        return (1.0 - policy["approximation_scale"]) * policy["optimized_efficiency"]
    return 0.0

def execute_monte_carlo_stress(iterations: int = BASE_MONTE_CARLO_ITERATIONS):
    """Backward-compatible alias for older callers."""
    sum_val = 0.0
    for _ in range(iterations):
        x = random.random()
        sum_val += math.exp(-x * x)
    return sum_val

def run_resource_constrained_simulation(stress_demo: bool = False, output_csv: str | None = None):
    governor = SimulationWorkloadGovernor(available_cores=os.cpu_count() or 4, memory_bandwidth_gbps=32.0, gamma=0.00)
    log_event("info", "Starting ecosystem verification trajectory powered by real hardware diagnostics...")
    log_event("info", f"CPU sampler selected: {cpu_sampler_name()}")
    if stress_demo:
        log_event("info", "Stress demo enabled: synthetic queue pressure will be amplified to exercise mitigation.")
    
    log_dir = "logs"
    os.makedirs(log_dir, exist_ok=True)
    csv_path = output_csv or os.path.join(log_dir, "stress_telemetry.csv" if stress_demo else "telemetry.csv")
    
    with open(csv_path, mode="w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "Cycle", "CPULoad", "CPUSampler", "PendingTasks", "StressDemo", "Mode",
            "Cores", "Scale", "Efficiency", "EfficiencySaved", "WorkloadIterations",
            "GraphNodes", "PolicyLatencyMs", "WorkloadDurationMs", "OverheadPercent"
        ])
        base_workload = {
            "iterations": BASE_MONTE_CARLO_ITERATIONS,
            "nodes": BASE_PAGERANK_NODES,
            "workers": governor.max_cores,
        }
        
        for cycle in range(1, 101):
            cycle_start = time.perf_counter()
            live_cpu_load, cpu_sampler = sample_cpu_percent()

            stress_multiplier = 1.65 if stress_demo else 1.0
            measured_pending_tasks = estimate_pending_tasks(live_cpu_load, base_workload, stress_multiplier)
            
            current_policy = governor.determine_execution_policy(
                current_cpu_load=live_cpu_load, 
                total_pending_tasks=measured_pending_tasks
            )
            workload = execute_governed_workload(current_policy)
            saved = calculate_policy_savings(current_policy)
            overhead_percent = 0.0
            if workload["duration_ms"] > 0.0:
                overhead_percent = (current_policy["policy_latency_ms"] / workload["duration_ms"]) * 100.0
            
            writer.writerow([
                cycle, round(live_cpu_load, 2), cpu_sampler, measured_pending_tasks, stress_demo,
                current_policy['execution_mode'], current_policy['allocated_cores'], 
                current_policy['approximation_scale'], current_policy['optimized_efficiency'],
                round(saved, 4), workload["iterations"], workload["nodes"],
                current_policy["policy_latency_ms"], round(workload["duration_ms"], 4),
                round(overhead_percent, 4)
            ])
            
            log_event("info", f"Cycle {cycle} -> Mode: {current_policy['execution_mode']} | Real CPU: {live_cpu_load}%")
            elapsed = time.perf_counter() - cycle_start
            time.sleep(max(0.0, SAMPLING_INTERVAL_SECONDS - elapsed))

if __name__ == "__main__":
    run_resource_constrained_simulation()
