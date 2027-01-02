# Alpha.3 native workload benchmark

This benchmark executes deterministic Monte Carlo and PageRank kernels in the
current Python process. It calibrates CPU-seconds per job from pilot executions,
then compares unmanaged full-fidelity service, a static 50% task-work CPU
budget, and adaptive robust-LP task admission. The LP capacity is a caller-set
budget in measured process CPU seconds per epoch; it is not an OS quota.

The workload arrivals are seeded Poisson scenario inputs shared across policies
for each seed. The task calculations themselves execute locally. Each completed
task records process CPU time and wall-clock latency. Epoch traces also record
measured process CPU time, wall time, and time spent choosing the policy plan.
Paired 95% Student-t intervals are reported across seeds.
The adaptive controller receives the preceding epoch's process CPU-time/wall-
time ratio, clipped to its 0--100% input range; this is a signal from this
benchmark process, not whole-machine utilization.

The reduced tier uses fewer iterations or samples. Its LP utility is a declared
assumption (`reduced_utility`, default 0.6), not an accuracy measurement. The
benchmark does not measure fidelity error, physical RSS, Python allocation,
transfer/I/O, an OS CPU quota, or multicore scaling. It uses one Python
process, sequential task kernels, no core affinity, and no multiprocessing;
the GIL is therefore not a parallelism mechanism in this experiment. Decision
timing is measured separately from the interval that includes task execution.
The reported decision-overhead percentage is decision wall time divided by
steady-state epoch wall time, and may exceed the desired 1% target.
Process CPU time is summed across threads in the process and can exceed wall
time if a native numerical component runs multiple threads; the task kernels
themselves are called serially.

The epoch trace separately records HiGHS solver wall time from
`AllocationResult.solver_latency_ms` and total policy-decision wall time. The
first measures the `linprog` call; the second also includes controller and
Python scheduling work. For the unmanaged baseline, solver time is zero and
the measured decision interval is the lightweight construction of its plan.

`--native-decision-interval K` is a decision-cadence ablation. Static and
adaptive policies solve at epoch 0 and then every K epochs; between solves,
they reuse the previous per-workload/per-fidelity job-count plan, capped by
the queue actually available. This can leave capacity unused when a cached
plan targets a workload whose queue has since emptied. The adaptive EMA and
hysteresis state advance only when the LP is solved. Report K with every
result; this option tests amortization and does not imply an OS-level limit.

The reported fidelity utility is averaged over tasks that actually completed,
not the allocation plan. It is therefore bounded by the configured full and
reduced utility scores; planned but unserved jobs do not contribute.

Latency summaries are conditional on completion during the measurement window.
Jobs still queued at the end are not included in the p95; `final_backlog` and
`completion_fraction_of_initial_backlog_plus_arrivals` must be reported beside
that p95. `zero_stall_continuity` means no observed epoch had pending work and
zero completions; it does not mean the queue was empty or all arrivals finished.
The completion fraction is based on the initial steady-state backlog plus
arrivals during the measured window.

The default CLI run writes `native_epoch_trace.csv`, `native_task_trace.csv`,
and `native_summary.json` beneath `logs/alpha3_native`. Select this mode by
itself so unit-test activity does not precede the measured run:

```bash
python -m src.run_pipeline --native-benchmark \
  --native-seeds 30 --native-epochs 500 --native-warmup 50
```

Run the regression suite separately before or after the measurement:

```bash
python -m unittest discover -s tests -v
```

The resulting values describe the machine and software environment recorded in
the JSON file. Do not transfer them to another endpoint or describe them as
OS-enforced resource savings. Repeat the benchmark on the target Mac and retain
the raw CSV and JSON artifacts before making empirical claims.
