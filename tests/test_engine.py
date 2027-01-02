"""Alpha.1 regression tests: mathematical validity, signal state and contracts."""
from __future__ import annotations

import itertools
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from scipy.optimize import linprog

from src.engine.resource_governor import ResourceGovernor
from src.engine.robust_lp import (
    AllocationError, Fidelity, Workload, robust_usage, solve_allocation,
)
from src.governor.agent import ControllerConfig, GovernorAgent
from src.engine.scale_test import run_multi_seed_evaluation
from src.engine.simulation import run_resource_constrained_simulation


def workload(name, backlog, cpu, transfer, dcpu=0, dtransfer=0, priority=1):
    return Workload(name, backlog, priority, (
        Fidelity("full", 1, {"cpu": cpu, "transfer": transfer},
                 {"cpu": dcpu, "transfer": dtransfer}),
    ))


class TestRobustAllocation(unittest.TestCase):
    def setUp(self):
        self.w = (workload("a", 10, 2, 1, 0.8, 0.3),
                  workload("b", 10, 1, 2, 0.2, 0.9))
        self.b = {"cpu": 6, "transfer": 6}

    def test_nominal_two_resource_solution(self):
        r = solve_allocation(self.w, self.b)
        self.assertEqual(r.solver, "highs-ds")
        self.assertAlmostEqual(r.planned["a", "full"], 2)
        self.assertAlmostEqual(r.planned["b", "full"], 2)
        self.assertAlmostEqual(r.continuous_utility, 4)
        self.assertAlmostEqual(r.shadow_prices["cpu"], 1/3)
        self.assertAlmostEqual(r.shadow_prices["transfer"], 1/3)

    def test_fractional_budget_support(self):
        # Contributions are 6, 4 and 1.5; gamma=1.25 protects 6 + .25*4.
        self.assertAlmostEqual(robust_usage([1, 1, 1], [3, 2, 0.5], [2, 2, 3], 1.25), 14)
        self.assertAlmostEqual(robust_usage([1, 1, 1], [3, 2, 0.5], [2, 2, 3], 0), 7)
        self.assertAlmostEqual(robust_usage([1, 1, 1], [3, 2, 0.5], [2, 2, 3], 3), 18.5)

    def test_support_against_independent_uncertainty_lp(self):
        rng = np.random.default_rng(42)
        for n in (1, 2, 5):
            for gamma in (0, 0.25, min(1.5, n), n):
                for _ in range(8):
                    a, d, x = (rng.uniform(0, 5, n) for _ in range(3))
                    adversary = linprog(-d*x, A_ub=[np.ones(n)], b_ub=[gamma],
                                       bounds=(0, 1), method="highs-ds")
                    self.assertTrue(adversary.success)
                    self.assertAlmostEqual(robust_usage(a, d, x, gamma), a@x-adversary.fun, places=7)

    def test_counterpart_against_enumerated_scenarios(self):
        # Independent separation: enumerate all vertices of the two-term
        # uncertainty polytope and constrain the original two-variable problem.
        for gamma in (0, 0.25, 0.5, 1, 1.5, 2):
            scenarios = [(0.0, 0.0)]
            for p, q in itertools.product((0.0, 1.0), repeat=2):
                if p+q <= gamma:
                    scenarios.append((p, q))
            for fixed in (0.0, 1.0):
                other = gamma-fixed
                if 0 <= other <= 1:
                    scenarios.extend(((fixed, other), (other, fixed)))
            rows = []
            for u in scenarios:
                rows.extend(([2+0.8*u[0], 1+0.2*u[1]],
                             [1+0.3*u[0], 2+0.9*u[1]]))
            expected = linprog([-1, -1], A_ub=rows, b_ub=[6]*len(rows),
                               bounds=(0, 10), method="highs-ds")
            actual = solve_allocation(self.w, self.b, gamma)
            self.assertTrue(expected.success)
            self.assertAlmostEqual(actual.continuous_utility, -expected.fun, places=7)
            for name, usage in actual.worst_case_use.items():
                self.assertLessEqual(usage, self.b[name] + 1e-7)

    def test_robust_optimum_nonincreasing(self):
        values = [solve_allocation(self.w, self.b, g).continuous_utility
                  for g in (0, .25, .5, 1, 2)]
        self.assertTrue(all(b <= a + 1e-8 for a, b in zip(values, values[1:])))
        self.assertLess(values[-1], values[0])

    def test_shadow_price_finite_difference(self):
        r = solve_allocation(self.w, self.b, .25)
        eps = 1e-4
        for name in self.b:
            b = {**self.b, name: self.b[name]+eps}
            shifted = solve_allocation(self.w, b, .25)
            difference = (shifted.continuous_utility-r.continuous_utility)/eps
            self.assertAlmostEqual(difference, r.shadow_prices[name], places=5)

    def test_full_demand_fast_path(self):
        small = (workload("a", 2, 2, 1, .8, .3),
                 workload("b", 1, 1, 2, .2, .9))
        r = solve_allocation(small, {"cpu": 20, "transfer": 20}, .5)
        self.assertEqual(r.solver, "full_demand_fast_path")
        self.assertIsNone(r.shadow_prices)
        self.assertEqual(r.solver_latency_ms, 0)
        self.assertEqual(r.planned, {("a", "full"): 2, ("b", "full"): 1})

    def test_fidelity_tiers_share_demand(self):
        w = Workload("a", 4, 1, (
            Fidelity("full", 1, {"cpu": 2}, {"cpu": .4}),
            Fidelity("low", .75, {"cpu": 1}, {"cpu": .1}),
        ))
        r = solve_allocation((w,), {"cpu": 5}, 0)
        self.assertAlmostEqual(sum(r.planned.values()), 4)
        self.assertAlmostEqual(r.planned["a", "full"], 1)
        self.assertAlmostEqual(r.planned["a", "low"], 3)
        self.assertAlmostEqual(r.planned_utility, 3.25)

    def test_conservative_whole_jobs(self):
        r = solve_allocation(self.w, self.b, .5, whole_jobs=True)
        self.assertTrue(all(v == math.floor(v) for v in r.planned.values()))
        self.assertLessEqual(r.planned_utility, r.continuous_utility)
        self.assertTrue(all(r.planned[k] <= r.continuous[k] for k in r.planned))
        for k, use in r.worst_case_use.items():
            self.assertLessEqual(use, self.b[k] + 1e-7)

    def test_empty_backlog_and_zero_budget(self):
        r = solve_allocation((workload("a", 0, 2, 1),), self.b)
        self.assertEqual(sum(r.planned.values()), 0)
        r = solve_allocation(self.w, {"cpu": 0, "transfer": 0}, .5)
        self.assertEqual(sum(r.planned.values()), 0)

    def test_invalid_model_inputs(self):
        for b, gamma in (({"cpu": -1, "transfer": 6}, .1),
                         (self.b, -1), (self.b, 3), (self.b, float("nan")),
                         ({"cpu": 6}, .25)):
            with self.subTest(b=b, gamma=gamma), self.assertRaises(ValueError):
                solve_allocation(self.w, b, gamma)
        with self.assertRaises(ValueError):
            solve_allocation((self.w[0], self.w[0]), self.b)
        with self.assertRaises(ValueError):
            solve_allocation((workload("a", 2.5, 1, 1),), self.b, whole_jobs=True)
        with self.assertRaises(ValueError):
            solve_allocation((workload("a", -1, 1, 1),), self.b)

    def test_solver_failure_is_explicit(self):
        from types import SimpleNamespace
        with patch("src.engine.robust_lp.linprog", return_value=SimpleNamespace(
                success=False, x=None, status=4, message="test failure")):
            with self.assertRaises(AllocationError):
                solve_allocation(self.w, self.b)


class TestController(unittest.TestCase):
    def setUp(self):
        self.cfg = ControllerConfig(cpu_threshold=80, cpu_release=70,
                                    queue_threshold=10, queue_release=8,
                                    alpha_cpu=1, alpha_queue=1)
        self.w = (workload("a", 15, 2, 1), workload("b", 5, 1, 2))
        self.b = {"cpu": 6, "transfer": 6}

    def test_queue_only_pressure_and_no_capacity_penalty(self):
        g = ResourceGovernor(0, self.cfg)
        r = g.decide(30, self.w, self.b)
        self.assertTrue(r.pressure.mitigation)
        self.assertEqual(r.pressure.queue_pressure, 1)
        self.assertEqual(r.pressure.cpu_pressure, 0)
        self.assertEqual(r.pressure.severity, 1)
        self.assertEqual(r.allocation.capacities, self.b)

    def test_queue_pressure_changes_service_priority(self):
        low = ResourceGovernor(0, ControllerConfig(
            cpu_threshold=80, cpu_release=70, queue_threshold=100,
            queue_release=80, alpha_cpu=1, alpha_queue=1))
        high = ResourceGovernor(0, ControllerConfig(
            cpu_threshold=80, cpu_release=70, queue_threshold=10,
            queue_release=8, alpha_cpu=1, alpha_queue=1, queue_priority_gain=8))
        first = low.decide(30, self.w, self.b).allocation
        second = high.decide(30, self.w, self.b).allocation
        self.assertGreater(second.planned["a", "full"], first.planned["a", "full"])

    def test_cpu_derating_and_timing(self):
        g = ResourceGovernor(0, self.cfg)
        r = g.decide(100, self.w, self.b)
        self.assertEqual(r.pressure.cpu_pressure, 1)
        self.assertAlmostEqual(r.allocation.capacities["cpu"], 4.5)
        self.assertEqual(r.allocation.capacities["transfer"], 6)
        self.assertGreaterEqual(r.policy_latency_ms, r.allocation.solver_latency_ms)

    def test_hysteresis_and_reset(self):
        a = GovernorAgent(self.cfg)
        self.assertFalse(a.observe(60, 5).mitigation)
        self.assertTrue(a.observe(81, 5).mitigation)
        self.assertTrue(a.observe(75, 5).mitigation)
        self.assertTrue(a.observe(69, 9).mitigation)
        self.assertFalse(a.observe(69, 8).mitigation)
        a.observe(99, 22)
        a.reset_filter()
        self.assertFalse(a.observe(0, 0).mitigation)

    def test_ema_recurrence(self):
        a = GovernorAgent(ControllerConfig(alpha_cpu=.3, alpha_queue=.25))
        a.observe(10, 100)
        v = a.observe(50, 300)
        self.assertAlmostEqual(v.smoothed_cpu, 22)
        self.assertAlmostEqual(v.smoothed_queue, 150)

    def test_invalid_telemetry_and_config(self):
        a = GovernorAgent(self.cfg)
        for cpu, q in ((-1, 0), (101, 0), (float("nan"), 1), (10, -1), (10, float("inf"))):
            with self.assertRaises(ValueError):
                a.observe(cpu, q)
        self.assertIsNone(a.smoothed_cpu)
        with self.assertRaises(ValueError):
            ControllerConfig(alpha_cpu=0)
        with self.assertRaises(ValueError):
            ControllerConfig(cpu_release=85)
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileNotFoundError):
                ControllerConfig.from_json(Path(d)/"missing.json")

    def test_failed_decision_restores_ema(self):
        g = ResourceGovernor(0, self.cfg)
        g.decide(50, self.w, self.b)
        with self.assertRaises(ValueError):
            g.decide(100, self.w, {"cpu": -1, "transfer": 6})
        self.assertEqual(g.agent.smoothed_cpu, 50)
        self.assertEqual(g.agent.smoothed_queue, 20)
        self.assertTrue(g.agent.mitigation)

    def test_legacy_benchmarks_are_retired(self):
        with self.assertRaises(RuntimeError):
            run_multi_seed_evaluation()
        with self.assertRaises(RuntimeError):
            run_resource_constrained_simulation()


if __name__ == "__main__":
    unittest.main()

class TestClosedLoopAlpha2(unittest.TestCase):
    def test_shared_arrival_and_policy_specific_queues(self):
        from src.engine.closed_loop import BenchmarkConfig, run_closed_loop
        with tempfile.TemporaryDirectory() as d:
            config = BenchmarkConfig(epochs=60, warmup_epochs=10, seeds=(7, 8),
                                     arrival_rates=(2.0, 1.0))
            result = run_closed_loop(config, d)
            with open(Path(d)/"closed_loop_trace.csv", newline="") as f:
                import csv
                rows = list(csv.DictReader(f))
            for seed in config.seeds:
                by_policy = {p: [r for r in rows if int(r["seed"]) == seed and r["policy"] == p]
                             for p in ("unmanaged", "static_50", "adaptive_lp")}
                for epoch in range(config.epochs):
                    incoming = {tuple((x["arrival_a"], x["arrival_b"]))
                                for x in (by_policy[p][epoch] for p in by_policy)}
                    self.assertEqual(len(incoming), 1)
                final_queues = {tuple((by_policy[p][-1]["next_queue_a"],
                                       by_policy[p][-1]["next_queue_b"])) for p in by_policy}
                self.assertGreater(len(final_queues), 1)
            self.assertFalse(result["empirical_hardware_measurements"])

    def test_conservation_and_resource_bounds(self):
        from src.engine.closed_loop import BenchmarkConfig, run_closed_loop
        with tempfile.TemporaryDirectory() as d:
            c = BenchmarkConfig(epochs=80, warmup_epochs=10, seeds=(9,))
            run_closed_loop(c, d)
            import csv
            with open(Path(d)/"closed_loop_trace.csv", newline="") as f:
                rows = list(csv.DictReader(f))
            for r in rows:
                before = float(r["queue_a"]) + float(r["arrival_a"])
                after = float(r["next_queue_a"])
                served = float(r["served_a"])
                self.assertAlmostEqual(before, after + served, places=7)
                if r["policy"] != "unmanaged":
                    self.assertLessEqual(float(r["cpu_use"]), c.cpu_capacity + 1e-7)
                    self.assertLessEqual(float(r["transfer_use"]), c.transfer_capacity + 1e-7)

    def test_reproducible_and_validation(self):
        from src.engine.closed_loop import BenchmarkConfig, run_closed_loop
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            c = BenchmarkConfig(epochs=20, warmup_epochs=5, seeds=(42,))
            x, y = run_closed_loop(c, a), run_closed_loop(c, b)
            self.assertEqual(x["policies"], y["policies"])
            with self.assertRaises(ValueError):
                run_closed_loop(BenchmarkConfig(epochs=5, warmup_epochs=5), a)


    def test_warmup_backlog_included_in_conservation(self):
        from src.engine.closed_loop import BenchmarkConfig, run_closed_loop
        with tempfile.TemporaryDirectory() as d:
            c = BenchmarkConfig(epochs=100, warmup_epochs=50, seeds=(101, 102))
            result = run_closed_loop(c, d)
            for policy, summaries in result["per_seed"].items():
                for metrics in summaries:
                    self.assertLessEqual(metrics["completed"],
                                         metrics["initial_backlog"] + metrics["arrivals"] + 1e-8)
                    self.assertAlmostEqual(metrics["conservation_residual"], 0.0, places=7)


class TestPairedConfidenceIntervals(unittest.TestCase):
    def test_known_mean_interval_and_pairing(self):
        from src.engine.closed_loop import _mean_ci, _paired_differences
        ci = _mean_ci([1, 2, 3, 4, 5])
        self.assertEqual(ci["n"], 5)
        self.assertAlmostEqual(ci["mean"], 3)
        self.assertLess(ci["low"], ci["mean"])
        self.assertGreater(ci["high"], ci["mean"])
        a = [{"throughput": 4.0}, {"throughput": 8.0}, {"throughput": 10.0}]
        b = [{"throughput": 1.0}, {"throughput": 5.0}, {"throughput": 7.0}]
        paired = _paired_differences(a, b)["throughput"]
        self.assertEqual(paired["mean"], 3.0)
        self.assertAlmostEqual(paired["low"], 3.0)
        self.assertAlmostEqual(paired["high"], 3.0)

    def test_single_seed_interval_is_explicitly_unavailable(self):
        from src.engine.closed_loop import _mean_ci
        self.assertEqual(_mean_ci([2.0]), {
            "n": 1, "mean": 2.0, "low": None, "high": None
        })

    def test_mismatched_pairs_rejected(self):
        from src.engine.closed_loop import _paired_differences
        with self.assertRaises(ValueError):
            _paired_differences([{"x":1.}], [])


class TestNativeBenchmarkAlpha3(unittest.TestCase):
    def test_kernels_are_deterministic(self):
        from src.engine.native_benchmark import NativeBenchmarkConfig, _kernel
        config = NativeBenchmarkConfig(
            epochs=4, warmup_epochs=1, seeds=(3, 4), calibration_repeats=2,
            monte_carlo_samples=100, pagerank_nodes=6,
            pagerank_full_iterations=2)
        self.assertEqual(_kernel("monte_carlo", "full", 42, config),
                         _kernel("monte_carlo", "full", 42, config))
        self.assertEqual(_kernel("pagerank", "reduced", 42, config),
                         _kernel("pagerank", "reduced", 42, config))

    def test_native_run_measures_tasks_and_conserves_queues(self):
        from src.engine.native_benchmark import NativeBenchmarkConfig, run_native_benchmark
        with tempfile.TemporaryDirectory() as d:
            config = NativeBenchmarkConfig(
                epochs=8, warmup_epochs=2, seeds=(11, 12),
                arrival_rates=(1.2, 0.8), cpu_budget_seconds_per_epoch=0.001,
                calibration_repeats=2, monte_carlo_samples=100,
                pagerank_nodes=6, pagerank_full_iterations=2)
            result = run_native_benchmark(config, d)
            self.assertTrue(result["native_workload_execution"])
            self.assertFalse(result["os_resource_enforcement"])
            for policy, per_seed in result["per_seed"].items():
                for metrics in per_seed:
                    self.assertAlmostEqual(metrics["conservation_residual"], 0, places=7)
                    self.assertGreater(metrics["process_cpu_seconds"], 0)
                    self.assertGreater(metrics["wall_seconds"], 0)
                    self.assertGreaterEqual(
                        metrics["completion_fraction_of_initial_backlog_plus_arrivals"], 0)
                    self.assertLessEqual(
                        metrics["completion_fraction_of_initial_backlog_plus_arrivals"], 1)
                    self.assertEqual(metrics["pending_jobs_at_window_end"],
                                     metrics["final_backlog"])
                    self.assertGreaterEqual(metrics["mean_completed_fidelity_utility"], 0)
                    self.assertLessEqual(metrics["mean_completed_fidelity_utility"], 1)
                    self.assertIn("p95_completed_task_latency_ms", metrics)
                    self.assertNotIn("p95_task_latency_ms", metrics)
            self.assertNotIn(
                "zero_stall_continuity",
                result["paired_differences_95_t_by_seed"]["adaptive_lp_minus_unmanaged"])
            with (Path(d) / "native_epoch_trace.csv").open(newline="") as stream:
                import csv
                trace = list(csv.DictReader(stream))
            for seed in config.seeds:
                for epoch in range(config.epochs):
                    rows = [row for row in trace if int(row["seed"]) == seed
                            and int(row["epoch"]) == epoch]
                    self.assertEqual(len({(row["arrival_monte_carlo"],
                                           row["arrival_pagerank"]) for row in rows}), 1)
                adaptive_signals = [float(row["cpu_signal_percent"]) for row in trace
                                    if int(row["seed"]) == seed
                                    and row["policy"] == "adaptive_lp"]
                self.assertEqual(adaptive_signals[0], 0.0)
                self.assertTrue(any(value > 0 for value in adaptive_signals[1:]))
            self.assertTrue((Path(d) / "native_epoch_trace.csv").exists())
            self.assertTrue((Path(d) / "native_task_trace.csv").exists())
            self.assertTrue((Path(d) / "native_summary.json").exists())

    def test_native_config_rejects_single_seed_and_bad_budget(self):
        from src.engine.native_benchmark import NativeBenchmarkConfig
        with self.assertRaises(ValueError):
            NativeBenchmarkConfig(seeds=(1,))
        with self.assertRaises(ValueError):
            NativeBenchmarkConfig(cpu_budget_seconds_per_epoch=0)
        with self.assertRaises(ValueError):
            NativeBenchmarkConfig(decision_interval_epochs=0)

    def test_solver_timing_and_replan_interval(self):
        from src.engine.native_benchmark import NativeBenchmarkConfig, run_native_benchmark
        with tempfile.TemporaryDirectory() as d:
            config = NativeBenchmarkConfig(
                epochs=8, warmup_epochs=2, seeds=(21, 22),
                arrival_rates=(1.2, 0.8), cpu_budget_seconds_per_epoch=0.001,
                decision_interval_epochs=3, calibration_repeats=2,
                monte_carlo_samples=100, pagerank_nodes=6,
                pagerank_full_iterations=2)
            result = run_native_benchmark(config, d)
            for policy, runs in result["per_seed"].items():
                for metrics in runs:
                    self.assertGreaterEqual(metrics["solver_wall_seconds"], 0)
                    self.assertGreaterEqual(metrics["solver_share_of_decision_percent"], 0)
                    self.assertAlmostEqual(metrics["conservation_residual"], 0, places=7)
            for metrics in result["per_seed"]["unmanaged"]:
                self.assertEqual(metrics["decision_calls"], 6)
                self.assertEqual(metrics["plan_reuses"], 0)
            for policy in ("static_50", "adaptive_lp"):
                for metrics in result["per_seed"][policy]:
                    self.assertEqual(metrics["decision_calls"], 2)
                    self.assertEqual(metrics["plan_reuses"], 4)
