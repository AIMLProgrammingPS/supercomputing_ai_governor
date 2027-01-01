# Supercomputing AI Governor — v2.0.0-alpha.2.2

Research software for adaptive resource allocation on client endpoints.
Target journal: The Journal of Supercomputing (Springer Nature).

**Development milestone, not publication evidence.** Alpha.1 replaced the
optimization and controller core; alpha.2 added a synthetic closed-loop queue
experiment. No native resource savings, endpoint latency, fidelity accuracy, or
OS overhead has been measured.

## Install and validate

From the repository root, using Python 3.10 or newer:

```bash
python3 -m venv .venv-alpha2
source .venv-alpha2/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m src.run_pipeline --example --gamma 0.25
```

The example prints a synthetic allocation with an independently checked
resource-capacity vector, controller pressures and separate solver/controller
timings. Its coefficients and budgets are illustrative, not calibrated.
The example is optional; the pipeline without arguments only runs tests.

## Version and architecture

- `src/governor/agent.py`: strict config parsing, validated telemetry,
  EMA, independent CPU/queue pressure, hysteresis and state reset.
- `src/engine/robust_lp.py`: explicit per-class, per-fidelity service variables;
  multiple capacity rows; budgeted coefficient uncertainty; HiGHS dual
  simplex; exact feasible full-service shortcut; independent support-function
  check; optional conservative whole-job plan; continuous shadow prices.
- `src/engine/resource_governor.py`: state conditioning and priority/budget
  updates; returns a service plan with timing, not OS resource enforcement.
- `src/run_pipeline.py`: validation-only entry point.
- `tests/test_engine.py`: numerical, independent optimization, state,
  configuration and regression tests.

See [alpha.1 model and contracts](docs/alpha1_model.md) for variable definitions,
units, assumptions and limitations.

## Historical artifacts and unfinished experiments

The original v1.1.17 source and archived telemetry remain available through
Git. Existing CSV/PNG files in logs are **historical, invalid as evidence of
resource savings**: the previous benchmark used synthetic independent states
and policy-derived scores. The old benchmark entry points intentionally fail
instead of silently generating misleading results. Old workload kernel
functions remain available for engineering work, not as verified actuators.

Planned milestones:

- alpha.2: stateful arrival/service benchmark and fair independent baselines,
  fidelity validation, paired multi-seed statistics.
- alpha.3: native benchmark and process-based actuation on supported systems;
  true CPU time/queue/latency/overhead measurements.
- beta.1: calibrated experiments, analysis and reproducibility package.

No prior manuscript performance claim is carried forward as a measured result.

## Alpha.2 closed-loop queue benchmark

Run the default seeded queue experiment:

```bash
python -m src.run_pipeline --closed-loop
```

It writes `logs/alpha2/closed_loop_trace.csv` and
`logs/alpha2/closed_loop_summary.json`. Three policies receive identical
arrival sequences for every seed: unmanaged full-fidelity service, a static
50% nominal capacity cap, and the adaptive robust LP controller. Each policy
maintains an independent backlog; arrivals and backlog/service conservation
are recorded.

All arrivals, capacities, per-job resource costs/deviations, fidelity scores,
and CPU signal are synthetic scenario assumptions. Results describe this
queueing model only. They are not endpoint CPU measurements, wall-clock task
latencies, empirical savings, or evidence of model stability. The reported
delay is a queue-work divided by that epoch's service rate proxy. Alpha.3
must replace the fixed CPU signal and calibrate service/resource coefficients
before making hardware claims.
