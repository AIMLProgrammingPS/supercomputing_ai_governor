# Supercomputing AI Governor

An ultra-lightweight, native software middleware layer designed to dynamically govern compute scaling metrics for high-fidelity digital ecosystem modeling and Operations Research (OR) workloads on resource-constrained client endpoints.

## Target Submission

- **Journal:** *The Journal of Supercomputing* (Springer Nature)
- **Special Issue:** Simulation-Powered Innovation: Driving the Future of Digital Ecosystems
- **Track:** Advanced Paradigms and Software Architectures for Distributed and Real-Time Simulations

## Core System Architecture

The ecosystem balances continuous simulation fidelity against host infrastructure constraints through three integrated modules:

1. **Signal Conditioning Governor Agent (`src/governor/agent.py`)** A fault-tolerant runtime state classification wrapper that samples instantaneous CPU registers ($\hat{\rho}$) and scheduler backlogs ($\hat{Q}$). It passes raw telemetric input streams through a first-order recurrence Moving Average (EMA) filter to eradicate transient operating system noise and prevent controller chattering.

2. **Continuous Severity-Dependent Optimization Engine (`src/engine/resource_governor.py`)** Calculates a relative telemetric threshold overrun distance, or severity factor ($S_k \in [0, 1]$), the moment safety caps are breached. This factor dynamically modulates internal polyhedral bounds ($l_1(S_k), u_1(S_k)$) inside a 4-variable robust linear programming counterpart matrix resolved via the HiGHS dual-simplex solver engine.

3. **Telemetry & Visualization Matrix (`src/utils/visualizer.py`)** Compiles telemetry into structured CSV traces and comparative validation charts, including CPU/task pressure, LP mitigation response, and governed workload-resolution scaling.

## Technical Performance Profile

To isolate the optimization efficacy of the policy from frequency activation anomalies, the framework is validated under a strict **matched-signal ablation profile**. Both the robust governor and a conventional fixed-cap static baseline are subjected to identical EMA-filtered telemetry feeds.

Cross-run metrics are compiled across 30 independent stochastic simulation trajectories, using seeds 100-129 and 100 cycles per seed.

- Gamma 0.00: static baseline 4.35%; robust LP governor 10.03%; 95% CI [8.65%, 11.42%].
- Gamma 0.25: static baseline 4.35%; robust LP governor 10.54%; 95% CI [9.09%, 11.99%].
- Gamma 0.50: static baseline 4.35%; robust LP governor 10.14%; 95% CI [8.75%, 11.54%].

These values are policy-derived governed-load savings from the matched-signal benchmark. The separate hardware telemetry path uses `psutil` to verify local runtime behavior, and the optional stress demo exercises visible mitigation cycles.

## Installation

Recommended on macOS with Anaconda:

```bash
/opt/anaconda3/bin/python -m pip install scipy psutil matplotlib
```

Generic Python environment:

```bash
python3 -m pip install scipy psutil matplotlib
```

The benchmark has standard-library fallbacks for the LP solver and CPU sampler, but `scipy`, `psutil`, and `matplotlib` are recommended for the full HiGHS, telemetry, and plotting workflow.

## Project Directory

Before running any simulations, create the required output directories:

```bash
mkdir -p logs
```

## Workflow Execution

### Run Everything

Runs the full pipeline: parametric Γ sweeps, 100-cycle governed hardware simulation, visualization generation, summary metrics, and regression tests.

```bash
PYTHONPATH=. python3 -m src.run_pipeline
```

With Anaconda on macOS:

```bash
PYTHONPATH=. /opt/anaconda3/bin/python -m src.run_pipeline
```

### Stress Demo

To intentionally exercise mitigation behavior for the hardware telemetry chart:

```bash
PYTHONPATH=. python3 -m src.run_pipeline --stress-demo
```

With Anaconda on macOS:

```bash
PYTHONPATH=. /opt/anaconda3/bin/python -m src.run_pipeline --stress-demo
```

The normal run writes `logs/telemetry.csv` and `logs/performance_chart.png`. The stress demo writes `logs/stress_telemetry.csv` and `logs/stress_performance_chart.png`.

### Individual Commands

#### 1. Hardware Verification

Runs a short simulation to verify logging and configuration.

```bash
export PYTHONPATH=. && python3 src/engine/simulation.py
```

#### 2. High-Density Parametric Sweeps

Runs simulations across all Γ levels and generates telemetry CSV files.

```bash
export PYTHONPATH=. && python3 src/engine/scale_test.py
```

#### 3. Analytics Visualization

Generates plots from the telemetry stored in the `logs/` directory.

```bash
export PYTHONPATH=. && python3 src/utils/visualizer.py
```

#### 4. Regression Testing

Runs the complete unit test suite.

```bash
export PYTHONPATH=. && python3 -m unittest discover -s tests
```

## Expected Summary

Expected output:

```
Gamma 0.00: 10.03%
Gamma 0.25: 10.54%
Gamma 0.50: 10.14%
```
