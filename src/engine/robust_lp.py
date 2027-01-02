"""Multi-workload, multi-fidelity budgeted robust service allocation.

Each variable is the number of (possibly divisible) jobs of a given workload
served at a given fidelity in one epoch. A job consumes resources in explicit
caller-supplied units. No resource coefficients are inferred or fabricated.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping, Sequence
import math
import time

import numpy as np
from scipy.optimize import linprog

from src.governor.agent import finite_number


@dataclass(frozen=True)
class Fidelity:
    name: str
    quality: float
    nominal: Mapping[str, float]
    deviation: Mapping[str, float]


@dataclass(frozen=True)
class Workload:
    name: str
    backlog: float
    priority: float
    fidelities: Sequence[Fidelity]


@dataclass(frozen=True)
class AllocationResult:
    # All allocations are keyed by (workload, fidelity), in jobs/epoch.
    continuous: dict[tuple[str, str], float]
    planned: dict[tuple[str, str], float]
    continuous_utility: float
    planned_utility: float
    capacities: dict[str, float]
    worst_case_use: dict[str, float]
    nominal_use: dict[str, float]
    # Marginal optimal continuous utility per extra unit of effective capacity.
    shadow_prices: dict[str, float] | None
    solver: str
    solver_latency_ms: float


class AllocationError(RuntimeError):
    """An optimization failure; no unverified fallback plan is returned."""


def _nonnegative(name: str, value: float) -> float:
    value = finite_number(name, value)
    if value < 0:
        raise ValueError(f"{name} must be nonnegative")
    return value


def _valid_name(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")


def robust_usage(nominal: Sequence[float], deviation: Sequence[float],
                 allocation: Sequence[float], gamma: float) -> float:
    """Exact support function for 0<=u_j<=1, sum(u_j)<=Gamma.

    The uncertainty budget is row-specific, over fidelity/workload terms.
    With nonnegative allocations and deviations, the maximum is the sum of
    the largest floor(Gamma) deviations plus the fractional next deviation.
    """
    if not (len(nominal) == len(deviation) == len(allocation)) or not len(allocation):
        raise ValueError("nominal, deviation and allocation require equal nonzero lengths")
    gamma = _nonnegative("gamma", gamma)
    if gamma > len(allocation):
        raise ValueError("gamma cannot exceed the number of allocation variables")
    a = [_nonnegative("nominal", x) for x in nominal]
    d = [_nonnegative("deviation", x) for x in deviation]
    x = [_nonnegative("allocation", y) for y in allocation]
    terms = sorted((di * xi for di, xi in zip(d, x)), reverse=True)
    whole = math.floor(gamma)
    fraction = gamma - whole
    penalty = math.fsum(terms[:whole])
    if whole < len(terms):
        penalty += fraction * terms[whole]
    return math.fsum(ai * xi for ai, xi in zip(a, x)) + penalty


def _prepare(workloads: Sequence[Workload], capacities: Mapping[str, float],
             gamma: float):
    if not workloads or not capacities:
        raise ValueError("At least one workload and resource are required")
    resources = tuple(capacities)
    for r in resources:
        _valid_name("resource name", r)
    budgets = np.array([_nonnegative(r, capacities[r]) for r in resources])
    keys, weights, nominal, deviation, groups, backlogs, best = [], [], [], [], [], [], []
    workload_names = set()
    for w in workloads:
        _valid_name("workload name", w.name)
        if w.name in workload_names:
            raise ValueError(f"Duplicate workload: {w.name}")
        workload_names.add(w.name)
        backlog = _nonnegative(f"{w.name} backlog", w.backlog)
        priority = finite_number(f"{w.name} priority", w.priority)
        if priority <= 0 or not w.fidelities:
            raise ValueError("Each workload requires positive priority and >=1 fidelity")
        backlogs.append(backlog)
        group, quality, seen = [], [], set()
        for f in w.fidelities:
            _valid_name("fidelity name", f.name)
            if f.name in seen:
                raise ValueError(f"Duplicate fidelity in {w.name}: {f.name}")
            seen.add(f.name)
            q = finite_number("quality", f.quality)
            if not 0 < q <= 1:
                raise ValueError("Quality utility must be in (0, 1]")
            if set(f.nominal) != set(resources) or set(f.deviation) != set(resources):
                raise ValueError("Every fidelity requires nominal/deviation coefficients for every resource")
            group.append(len(keys))
            quality.append(q)
            keys.append((w.name, f.name))
            weights.append(priority * q)
            nominal.append([_nonnegative(r + " nominal", f.nominal[r]) for r in resources])
            deviation.append([_nonnegative(r + " deviation", f.deviation[r]) for r in resources])
        groups.append(group)
        best.append(group[int(np.argmax(quality))])
    gamma = _nonnegative("gamma", gamma)
    if gamma > len(keys):
        raise ValueError("gamma cannot exceed the number of allocation variables")
    return (resources, budgets, tuple(keys), np.array(weights),
            np.array(nominal).T, np.array(deviation).T, groups,
            np.array(backlogs), best, gamma)


def solve_allocation(workloads: Sequence[Workload], capacities: Mapping[str, float],
                     gamma: float = 0.0, *, whole_jobs: bool = False,
                     repair: bool = False) -> AllocationResult:
    """Solve a continuous LP and optionally conservatively floor every allocation.

    Flooring preserves feasibility for nonnegative resource demands, but is not
    an integer optimizer and can leave capacity unused. No progress guarantee.
    Uses HiGHS dual simplex; the full-demand fast path is exactly optimal when
    feasible, because all utilities are positive and each class has a demand cap.
    """
    (resources, budgets, keys, weights, a, d, groups, demands, best,
     gamma) = _prepare(workloads, capacities, gamma)
    n, m = len(keys), len(resources)
    if repair and not whole_jobs:
        raise ValueError("Integer repair requires whole_jobs=True")
    if whole_jobs and any(not float(v).is_integer() for v in demands):
        raise ValueError("Whole-job mode requires integer backlogs")

    # Normalize resource units for HiGHS; CPU seconds can be tiny compared
    # to job counts. Convert dual values back to the original units below.
    row_scale = np.maximum(np.maximum(budgets, np.max(a + d, axis=1)), 1e-12)

    def usage(x):
        return np.array([robust_usage(a[r], d[r], x, gamma) for r in range(m)])

    def feasible(x):
        # Scale-aware tolerance for floating point LP arithmetic.
        return (np.all(np.isfinite(x)) and np.all(x >= 0)
                and all(float(sum(x[j] for j in g)) <= bound + 1e-7 * max(1, bound)
                        for g, bound in zip(groups, demands))
                and np.all(usage(x) <= budgets + 1e-7 * row_scale))

    full = np.zeros(n)
    for j, bound in zip(best, demands):
        full[j] = bound
    prices = None
    solver_ms = 0.0
    if feasible(full):
        x = full
        solver = "full_demand_fast_path"
    else:
        # x_j, then for each resource r the auxiliary p_r and q_{r,j}.
        # min -w*x s.t. a_r*x + Gamma*p_r + sum_j q_rj <= b_r,
        # d_rj*x_j - p_r - q_rj <= 0, and per-workload demand caps.
        # At Gamma=0 we omit the unnecessary auxiliary variables entirely.
        size = n if gamma == 0 else n + m * (1 + n)
        rows, rhs = [], []
        for r in range(m):
            row = np.zeros(size)
            row[:n] = a[r] / row_scale[r]
            if gamma > 0:
                offset = n + r * (n + 1)
                row[offset] = gamma
                row[offset + 1:offset + 1 + n] = 1.0
            rows.append(row)
            rhs.append(budgets[r] / row_scale[r])
        if gamma > 0:
            for r in range(m):
                offset = n + r * (n + 1)
                for j in range(n):
                    row = np.zeros(size)
                    row[j] = d[r, j] / row_scale[r]
                    row[offset] = -1.0
                    row[offset + 1 + j] = -1.0
                    rows.append(row)
                    rhs.append(0.0)
        for group, bound in zip(groups, demands):
            row = np.zeros(size)
            row[group] = 1.0
            rows.append(row)
            rhs.append(bound)
        objective = np.zeros(size)
        objective[:n] = -weights
        start = time.perf_counter_ns()
        result = linprog(objective, A_ub=np.array(rows), b_ub=np.array(rhs),
                         bounds=(0, None), method="highs-ds")
        solver_ms = (time.perf_counter_ns() - start) / 1e6
        if not result.success or result.x is None:
            raise AllocationError(f"HiGHS status {result.status}: {result.message}")
        raw_x = result.x[:n]
        if not np.all(np.isfinite(raw_x)) or np.any(raw_x < -1e-7):
            raise AllocationError("Solver returned invalid negative or nonfinite service")
        x = np.maximum(raw_x, 0.0)  # remove only floating-point noise
        if not feasible(x):
            raise AllocationError("Solver result failed independent robust feasibility check")
        # SciPy minimizes -utility; reverse the RHS derivative sign.
        prices = dict(zip(resources, map(float, -result.ineqlin.marginals[:m] / row_scale)))
        solver = "highs-ds"

    planned = np.floor(x) if whole_jobs else x.copy()
    if repair:
        # Fill residual capacity with positive utility jobs if feasible. The
        # LP optimum remains an upper bound; repair is a heuristic, not MILP.
        # Every accepted increment is independently checked against all rows.
        order = sorted(range(n), key=lambda j: (-weights[j], j))
        for _ in range(n):
            for j in order:
                candidate = planned.copy()
                candidate[j] += 1
                if feasible(candidate):
                    planned = candidate
                    break
            else:
                break
    if not feasible(planned):
        raise AllocationError("Planned allocation failed independent robust feasibility check")
    return AllocationResult(
        continuous=dict(zip(keys, map(float, x))),
        planned=dict(zip(keys, map(float, planned))),
        continuous_utility=float(weights @ x),
        planned_utility=float(weights @ planned),
        capacities=dict(zip(resources, map(float, budgets))),
        worst_case_use=dict(zip(resources, map(float, usage(planned)))),
        nominal_use=dict(zip(resources, map(float, a @ planned))),
        shadow_prices=prices, solver=solver, solver_latency_ms=solver_ms,
    )
