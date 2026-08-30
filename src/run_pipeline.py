"""
One-command execution pipeline for the full Supercomputing AI Governor workflow.
"""

from __future__ import annotations

import csv
import argparse
import os
import unittest

from src.engine.scale_test import run_multi_seed_evaluation
from src.engine.simulation import run_resource_constrained_simulation
from src.utils.logger import log_event
from src.utils.visualizer import generate_performance_plots


GAMMA_SWEEP = [0.00, 0.25, 0.50]


def summarize_scale_metrics() -> list[tuple[float, float]]:
    summary = []
    for gamma in GAMMA_SWEEP:
        csv_path = os.path.join("logs", f"scale_telemetry_gamma_{gamma:.2f}.csv")
        with open(csv_path, newline="") as f:
            rows = list(csv.DictReader(f))
        mean_saved = sum(float(row["EfficiencySaved"]) for row in rows) / len(rows) * 100.0
        summary.append((gamma, mean_saved))
    return summary


def run_tests() -> bool:
    suite = unittest.defaultTestLoader.discover("tests")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the complete Supercomputing AI Governor pipeline.")
    parser.add_argument(
        "--stress-demo",
        action="store_true",
        help="Amplify local queue pressure during the hardware telemetry run so mitigation behavior is visible.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    os.makedirs("logs", exist_ok=True)
    log_event("info", "Starting complete governor pipeline...")

    for gamma in GAMMA_SWEEP:
        run_multi_seed_evaluation(total_seeds=30, execution_cycles=100, gamma=gamma)

    telemetry_path = os.path.join("logs", "stress_telemetry.csv" if args.stress_demo else "telemetry.csv")
    chart_path = os.path.join("logs", "stress_performance_chart.png" if args.stress_demo else "performance_chart.png")
    run_resource_constrained_simulation(stress_demo=args.stress_demo, output_csv=telemetry_path)
    chart_created = generate_performance_plots(csv_path=telemetry_path, output_png=chart_path)

    print("\n" + "=" * 65)
    print("   COMPLETE PIPELINE SUMMARY")
    print("=" * 65)
    for gamma, mean_saved in summarize_scale_metrics():
        print(f"Gamma {gamma:.2f}: {mean_saved:.2f}% mean robust LP savings")
    print(f"Telemetry CSV: {telemetry_path}")
    print(f"Stress demo  : {'enabled' if args.stress_demo else 'disabled'}")
    print("Scale CSVs   : logs/scale_telemetry_gamma_*.csv")
    if chart_created:
        print(f"Chart        : {chart_path}")
    else:
        print(f"Chart        : skipped; install matplotlib to generate {chart_path}")
    print("=" * 65 + "\n")

    if not run_tests():
        log_event("error", "Pipeline completed, but regression tests failed.")
        return 1

    log_event("info", "Complete governor pipeline finished successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
