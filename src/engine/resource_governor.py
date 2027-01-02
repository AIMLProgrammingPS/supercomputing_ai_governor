"""Alpha.1 controller: condition measured state, allocate divisible service.

The optimizer returns a resource-feasible *plan*, not an OS-enforced allocation.
A closed-loop scheduler, calibration, benchmarking and actuation are later milestones.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
import math
import time

from src.engine.robust_lp import AllocationResult, Workload, solve_allocation
from src.governor.agent import ControllerConfig, GovernorAgent, PressureState, finite_number


@dataclass(frozen=True)
class ControllerDecision:
    pressure: PressureState
    allocation: AllocationResult
    policy_latency_ms: float


class ResourceGovernor:
    """CPU pressure limits a supplied CPU-work budget; queue pressure boosts
    demand-weighted class priority without shrinking service capacity.

    'cpu' is the named CPU-work resource. All other budgets are passed through.
    Per-epoch budgets are caller-supplied (e.g. core-seconds and GB transferred),
    not automatic conversions from psutil, physical cores or memory bandwidth.
    """

    def __init__(self, gamma: float = 0.0, config: ControllerConfig | None = None):
        self.gamma = finite_number("gamma", gamma)
        if self.gamma < 0:
            raise ValueError("gamma must be nonnegative")
        self.agent = GovernorAgent(config)

    def reset(self) -> None:
        self.agent.reset_filter()

    def decide(self, cpu_percent: float, workloads: Sequence[Workload],
               capacities: Mapping[str, float], *, whole_jobs: bool = False,
               repair: bool = False) -> ControllerDecision:
        start = time.perf_counter_ns()
        if "cpu" not in capacities:
            raise ValueError("The controller requires a resource budget named 'cpu'")
        if not workloads:
            raise ValueError("At least one workload required")
        inputs = [finite_number("backlog", w.backlog) for w in workloads]
        if any(q < 0 for q in inputs):
            raise ValueError("Backlogs must be nonnegative")
        total = math.fsum(inputs)
        # Restore state if a malformed input or optimizer failure prevents a decision.
        saved_state = (self.agent.smoothed_cpu, self.agent.smoothed_queue, self.agent.mitigation)
        try:
            pressure = self.agent.observe(cpu_percent, total)
            cfg = self.agent.config
            effective = {name: finite_number(f"{name} budget", val)
                         for name, val in capacities.items()}
            if any(val < 0 for val in effective.values()):
                raise ValueError("Resource budgets must be nonnegative")
            effective["cpu"] *= (
                1 - cfg.max_cpu_derating * pressure.cpu_pressure
            )
            weighted = [
                replace(w, priority=finite_number("priority", w.priority) * (
                    1 + cfg.queue_priority_gain * pressure.queue_pressure * (q / total if total else 0)
                ))
                for w, q in zip(workloads, inputs)
            ]
            allocation = solve_allocation(weighted, effective, self.gamma, whole_jobs=whole_jobs, repair=repair)
        except Exception:
            self.agent.smoothed_cpu, self.agent.smoothed_queue, self.agent.mitigation = saved_state
            raise
        return ControllerDecision(pressure, allocation, (time.perf_counter_ns() - start) / 1e6)
