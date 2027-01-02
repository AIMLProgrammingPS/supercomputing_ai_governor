"""Controller validation and explicitly selected benchmark entry points."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import unittest

from src.engine.resource_governor import ResourceGovernor
from src.engine.robust_lp import Fidelity, Workload
from src.engine.closed_loop import run_closed_loop
from src.engine.native_benchmark import NativeBenchmarkConfig, run_native_benchmark
from src.governor.agent import ControllerConfig


ROOT = Path(__file__).resolve().parents[1]


def controller_example(gamma: float) -> dict:
    """Illustrative coefficients only, never hardware measurements."""
    workloads = (
        Workload("monte_carlo", 4, 1.1, (
            Fidelity("full", 1.0, {"cpu": 2, "transfer": 1}, {"cpu": 0.4, "transfer": 0.1}),
            Fidelity("reduced", 0.7, {"cpu": 1, "transfer": 0.6}, {"cpu": 0.2, "transfer": 0.1}),
        )),
        Workload("pagerank", 4, 1.0, (
            Fidelity("full", 1.0, {"cpu": 1, "transfer": 2}, {"cpu": 0.1, "transfer": 0.4}),
            Fidelity("reduced", 0.7, {"cpu": 0.6, "transfer": 1}, {"cpu": 0.1, "transfer": 0.2}),
        )),
    )
    # Units in this synthetic example: core-seconds and GB transferred per epoch.
    config = ControllerConfig(cpu_threshold=85, cpu_release=75,
                              queue_threshold=5, queue_release=4)
    decision = ResourceGovernor(gamma, config).decide(
        90, workloads, {"cpu": 6, "transfer": 6}, whole_jobs=False
    )
    data = asdict(decision)
    for field in ("continuous", "planned"):
        data["allocation"][field] = [
            {"workload": w, "fidelity": f, "jobs": value}
            for (w, f), value in data["allocation"][field].items()
        ]
    return {"label": "Illustrative controller example, NOT empirical results",
            "gamma": gamma, **data}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", action="store_true",
                        help="also print one synthetic optimization example")
    parser.add_argument("--gamma", type=float, default=0.25)
    parser.add_argument("--closed-loop", action="store_true",
                        help="run the synthetic alpha.2 queue experiment")
    parser.add_argument("--native-benchmark", action="store_true",
                        help="execute native Python workloads and measure CPU time/latency")
    parser.add_argument("--native-seeds", type=int, default=10,
                        help="independent seeds for the native benchmark (minimum 2)")
    parser.add_argument("--native-epochs", type=int, default=120)
    parser.add_argument("--native-warmup", type=int, default=20)
    parser.add_argument("--native-output", default="logs/alpha3_native")
    parser.add_argument("--native-cpu-budget", type=float, default=0.006,
                        help="task-work CPU seconds allowed per epoch; not an OS quota")
    parser.add_argument("--native-decision-interval", type=int, default=1,
                        help="epochs between LP replans for static/adaptive policies")
    args = parser.parse_args()
    if args.native_benchmark:
        if args.native_seeds < 2:
            parser.error("--native-seeds must be at least 2")
        config = NativeBenchmarkConfig(
            epochs=args.native_epochs,
            warmup_epochs=args.native_warmup,
            seeds=tuple(range(100, 100 + args.native_seeds)),
            cpu_budget_seconds_per_epoch=args.native_cpu_budget,
            decision_interval_epochs=args.native_decision_interval,
        )
        summary = run_native_benchmark(config, args.native_output)
        print(json.dumps(summary["policies"], indent=2, allow_nan=False))
        print("Native Python tasks executed; no OS quota or core pinning was applied.")
        return 0
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    if args.closed_loop:
        summary = run_closed_loop()
        print(json.dumps(summary["policies"], indent=2))
        print("Synthetic simulation only; no hardware measurements.")
    if args.example:
        print(json.dumps(controller_example(args.gamma), indent=2, allow_nan=False))
    print("Controller validation passed. No native benchmark was executed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
