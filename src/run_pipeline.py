"""Alpha.1 validation entry point. No benchmark results are generated."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import unittest

from src.engine.resource_governor import ResourceGovernor
from src.engine.robust_lp import Fidelity, Workload
from src.engine.closed_loop import run_closed_loop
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
    args = parser.parse_args()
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
    print("Alpha.1 controller validation passed. No empirical benchmark was executed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
