"""
The Journal of Supercomputing (Springer Nature)
Track: Simulation-Powered Innovation: Driving the Future of Digital Ecosystems
Description: Robust Resource-Aware Governor solving a linear optimization counterpart,
             incorporating dynamic severity scaling directly into bounds constraints.
"""

from __future__ import annotations

from src.governor.agent import GovernorAgent
import time

try:
    from scipy.optimize import linprog
except ModuleNotFoundError:
    linprog = None

class SimulationWorkloadGovernor:
    def __init__(self, available_cores: int, memory_bandwidth_gbps: float, gamma: float = 0.00):
        self.max_cores = available_cores
        self.max_bandwidth = memory_bandwidth_gbps
        self.agent = GovernorAgent()
        self.gamma = gamma  # Budget of uncertainty parameter

    def determine_execution_policy(self, current_cpu_load: float, total_pending_tasks: int) -> dict:
        policy_start = time.perf_counter()
        execution_mode, smooth_cpu, smooth_task = self.agent.evaluate_system_state(current_cpu_load, total_pending_tasks)
        
        policy = {
            "execution_mode": execution_mode,
            "allocated_cores": self.max_cores,
            "approximation_scale": 1.0,
            "core_fraction": 1.0,
            "severity_factor": 0.0,
            "optimized_efficiency": 0.0,
            "smoothed_cpu": round(smooth_cpu, 2),
            "smoothed_task": round(smooth_task, 2),
            "policy_latency_ms": 0.0
        }
        
        if execution_mode == "APPROXIMATED_ROBUST_LP":
            severity_factor = min(1.0, max(0.0, (smooth_cpu - self.agent.cpu_threshold) / (100.0 - self.agent.cpu_threshold + 1e-5)))
            min_core_bound = max(0.1, 0.4 - (0.3 * severity_factor))
            max_core_bound = max(0.2, 0.7 - (0.3 * severity_factor))
            policy["severity_factor"] = float(round(severity_factor, 4))
            
            c = [-1.0, -1.0, 0.0, 0.0]  
            
            a_ub = [
                [1.0, 1.0, self.gamma, self.gamma],
                [1.0, 0.0, -1.0, 0.0],
                [0.0, 1.0, 0.0, -1.0]
            ]
            b_ub = [0.85, 0.0, 0.0]
            
            bounds = [
                (min_core_bound, max_core_bound),
                (0.1, 0.7),                        
                (0.0, None),                       
                (0.0, None)                        
            ]
            
            res = self._solve_robust_lp(c, a_ub, b_ub, bounds)
            
            if res.success:
                core_fraction, fidelity_fraction, _, _ = res.x
                policy["core_fraction"] = float(round(core_fraction, 4))
                policy["allocated_cores"] = max(1, int(self.max_cores * core_fraction))
                policy["approximation_scale"] = float(round(fidelity_fraction, 2))
                policy["optimized_efficiency"] = float(round(-res.fun, 4))
            else:
                policy["core_fraction"] = 0.1
                policy["allocated_cores"] = max(1, int(self.max_cores * 0.1))
                policy["approximation_scale"] = 0.1
                policy["optimized_efficiency"] = 0.10
                
        policy["policy_latency_ms"] = round((time.perf_counter() - policy_start) * 1000.0, 4)
        return policy

    def _solve_robust_lp(self, c: list[float], a_ub: list[list[float]], b_ub: list[float], bounds: list[tuple[float, float | None]]):
        if linprog is not None:
            return linprog(c, A_ub=a_ub, b_ub=b_ub, bounds=bounds, method="highs")

        lower_x1, upper_x1 = bounds[0]
        lower_x2, upper_x2 = bounds[1]
        gamma = self.gamma

        best_vector = None
        best_objective = float("inf")
        for x1 in self._candidate_values(lower_x1, upper_x1):
            z1 = max(0.0, x1)
            x2_limit = 0.85 - x1 - (gamma * z1)
            if gamma > 0:
                x2_limit /= (1.0 + gamma)
            x2 = min(upper_x2, x2_limit)
            if x2 < lower_x2:
                continue
            z2 = max(0.0, x2)
            vector = [x1, x2, z1, z2]
            if self._is_feasible(vector, a_ub, b_ub, bounds):
                objective = sum(weight * value for weight, value in zip(c, vector))
                tied_objective = abs(objective - best_objective) <= 1e-9
                prefers_higher_fidelity = best_vector is None or vector[1] > best_vector[1]
                if objective < best_objective - 1e-9 or (tied_objective and prefers_higher_fidelity):
                    best_objective = objective
                    best_vector = vector

        class FallbackResult:
            def __init__(self, x, fun):
                self.success = x is not None
                self.x = x
                self.fun = fun

        return FallbackResult(best_vector, best_objective)

    @staticmethod
    def _candidate_values(lower: float, upper: float):
        midpoint = lower + ((upper - lower) / 2.0)
        return [lower, midpoint, upper]

    @staticmethod
    def _is_feasible(vector: list[float], a_ub: list[list[float]], b_ub: list[float], bounds: list[tuple[float, float | None]]) -> bool:
        for value, (lower, upper) in zip(vector, bounds):
            if value < lower - 1e-9:
                return False
            if upper is not None and value > upper + 1e-9:
                return False
        for row, limit in zip(a_ub, b_ub):
            if sum(coef * value for coef, value in zip(row, vector)) > limit + 1e-9:
                return False
        return True
