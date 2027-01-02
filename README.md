# Supercomputing AI Governor — v2.0.0-alpha.5

Research software for adaptive resource allocation on client endpoints.
Target journal: The Journal of Supercomputing (Springer Nature).

**Development milestone, not publication evidence.** Alpha.2 added a synthetic
closed-loop queue experiment; alpha.3 added native Python workload execution
and measured process CPU time and task latency. The native benchmark reports
application-level scheduling results only. It does not enforce OS quotas or
core affinity, measure physical RSS or transfer/I/O, or validate reduced-tier
accuracy. Exploratory runs show material LP decision overhead; no resource-
savings or sub-1% overhead claim is established. Alpha.3.2 separates solver
wall time from total decision time and adds an explicit decision-cadence
ablation to measure whether plan reuse reduces controller cost.

## Scheduled-arrival research pilot

The alpha.4 pilot runs the same scheduled task arrivals through three policies:
unmanaged execution, a fixed 50% budget, and the adaptive governor. It records
completed tasks, backlog, latency, and decision time so we can compare how
each policy handles the same workload.

The pilot runs in one Python process and uses an application-level task budget.
The default run is a short check; longer experiments are needed before drawing
conclusions. For the setup, output files, and limitations, see the
[scheduled arrival methodology](docs/replay_benchmark.md).

## Install and validate

From the repository root, using Python 3.10 or newer:

GitHub Actions runs the test suite on macOS and Linux. For the development
workflow and how to record the environment for an experiment, see
[development and experiment workflow](docs/development_workflow.md).

```bash
python3 -m venv .venv-alpha3
source .venv-alpha3/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m src.run_pipeline --example --gamma 0.25
```

The example prints a synthetic allocation with an independently checked
resource-capacity vector, controller pressures and separate solver/controller
timings. Its coefficients and budgets are illustrative, not calibrated.
The example is optional; the pipeline without arguments only runs tests.

## Alpha.5 research campaign

The next stage of the project examines how robust task admission affects
completion, queueing, and computational quality under different arrival rates
and CPU-work budgets. Five policies receive the same scheduled task arrivals,
including a direct greedy baseline and a nominal version of the adaptive
controller. All scenarios share one measured cost model.

```bash
python -m src.engine.research_campaign --plan config/campaign_pilot.json --output logs/campaign_01
python -m src.engine.campaign_report --campaign logs/campaign_01 --output logs/campaign_01_report
```

The campaign saves the underlying task and decision records, and the reporting
command checks the artifacts before generating comparison tables. The
[research methodology](docs/research_campaign.md) covers the robust LP,
calibration, quality measurements and interpretation of the results.
See the [development workflow](docs/development_workflow.md) for environment
setup and the [submission checklist](docs/submission_readiness.md) for
remaining research and manuscript work.

The code is a research prototype for scheduling tasks within one process.
Measured improvements, if any, must come from the final experiments.

## Version and architecture

- `src/governor/agent.py`: strict config parsing, validated telemetry,
  EMA, independent CPU/queue pressure, hysteresis and state reset.
- `src/engine/robust_lp.py`: explicit per-class, per-fidelity service variables;
  multiple capacity rows; budgeted coefficient uncertainty; HiGHS dual
  simplex; exact feasible full-service shortcut; independent support-function
  check; optional conservative whole-job plan; continuous shadow prices.
- `src/engine/resource_governor.py`: state conditioning and priority/budget
  updates; returns a service plan with timing, not OS resource enforcement.
- `src/engine/native_benchmark.py`: native single-process task kernels,
  measured CPU-cost calibration, application-level policy scheduling and
  latency/queue telemetry.
- `src/run_pipeline.py`: validation, synthetic queue experiment and explicit
  native benchmark entry points.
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
- alpha.3: native single-process workload measurement and application-level
  admission control; no OS-level actuation or multicore scaling claim.
- alpha.3.1: clarify completed-only latency statistics and unfinished backlog
  reporting; characterize rather than assume controller overhead.
- alpha.3.2: separate HiGHS solver time from total decision overhead and test
  periodic plan reuse with queue-conservation and replan-count checks.
- alpha.4: replay scheduled task arrivals and compare the governor with a
  direct fixed-budget heuristic.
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
delay is a queue-work divided by that epoch's service-rate proxy. The native
alpha.3 experiment is a separate workload-execution benchmark described below.

## Alpha.3 native workload benchmark

Run this mode by itself so unit-test activity does not precede measurement:

```bash
python -m src.run_pipeline --native-benchmark \
  --native-seeds 30 --native-epochs 500 --native-warmup 50 \
  --native-cpu-budget 0.006 --native-decision-interval 1 \
  --native-output logs/alpha3_native
```

The run writes an epoch trace, task trace and JSON summary. The budget is a
caller-selected task-work CPU-seconds-per-epoch limit, not an OS quota. The
JSON includes paired confidence intervals across seeds, actual process CPU
time, decision wall time, queue conservation, p95 latency among tasks that
completed during measurement, and the remaining backlog. Report the p95 with
the remaining backlog and completion fraction because unfinished jobs are
excluded from completed-task latency. Mean fidelity utility counts completed
tasks only and is bounded by the configured full and reduced utility scores.
The declared reduced-fidelity utility is not an accuracy measurement; compare
reduced outputs with full-fidelity references before making accuracy claims.

`--native-decision-interval K` runs the static and adaptive LP every K epochs
and reuses its last allocation plan between solves. Solver time is reported
separately from total decision time. Compare multiple K values on the same
seed set; report queue/backlog outcomes with any overhead reduction.

The sweep output is exploratory. Its LP decision overhead is above the
project's 1% target, so do not use this version to claim net resource savings
or sub-1% overhead. See [alpha.3 benchmark methodology and limits](
docs/alpha3_native_benchmark.md) for measurement definitions.
