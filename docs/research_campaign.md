# Research campaign

The campaign compares five admission policies on the same scheduled arrivals.
Each scenario uses one shared cost calibration for the entire campaign; the
scenario order is randomized using a recorded seed, and policy order rotates
within each scenario. Native timing still depends on the host, temperature,
and background activity. Neither order randomization nor shared calibration
eliminates those effects.

## Run and inspect

From the repository root, run the short pilot:

```bash
python -m src.engine.research_campaign --plan config/campaign_pilot.json --output logs/campaign_01
python -m src.engine.campaign_report --campaign logs/campaign_01 --output logs/campaign_01_report
```

The pilot has four scenarios, five policies, three seeds and one second per
policy: allow at least 60 seconds plus startup and calibration. Output
directories must be new. A failed or interrupted campaign may be incomplete.
The report verifies file hashes, paired trace hashes, per-task IDs, queue
accounting, scenario coverage, and calibration consistency, then writes mean
estimates and paired intervals. It refuses to write into the original campaign.
These are consistency checks; hashes do not certify the truth of measurements.

The longer example plan in config/campaign_study.json defines a broader grid.
It is a candidate protocol, not a frequency or sample size justified by a
power calculation. First use the pilot to measure the operating region and
choose a primary outcome; freeze and record the final plan before data collection.
The example grid requires at least 75 minutes of wall time. Run on mains power
if that is the chosen condition, with consistent settings and background load.
Record any deviations and preserve all valid runs.

## Policies and allocation

| Policy | Task-work budget | Fidelity | Allocation |
| --- | --- | --- | --- |
| unmanaged | none | full | all pending work |
| static_50 | half nominal budget | full | direct fixed workload order |
| greedy_nominal | nominal budget | both | descending utility per nominal CPU second |
| adaptive_nominal | adaptive budget | both | LP with Gamma = 0 |
| adaptive_lp | adaptive budget | both | robust LP with configured Gamma |

The static workload order can starve a later class. All policies use the same
scheduled arrival times; each admits waiting tasks at its decision ticks. Work is
serial and nonpreemptive. The greedy comparison receives the full nominal budget
and both tiers; it does not share the adaptive feedback mechanism. Adaptive
nominal and robust LP policies share the controller, isolating Gamma more closely.
When Gamma is zero their mathematical policies coincide, but native timing may
differ. The CPU feedback is the process CPU time divided by elapsed wall time
between decision samples, including idle time. It is clipped for the legacy
controller and is not a measurement of total host utilization. Replay thresholds
are explicit in the campaign (default 12 queued jobs and release at 8) rather
than inherited from the legacy 5000-job setting.

Let x_jf be jobs of class j at fidelity f. The continuous problem maximizes
sum_jf priority_j * utility_jf * x_jf subject to the sum of allocations for
each class being no greater than its backlog. For a resource row with nominal
coefficients a, nonnegative deviations d and budget B, feasibility means

    a*x + max { sum_j d_j*x_j*z_j : 0 <= z_j <= 1, sum_j z_j <= Gamma } <= B.

The support function sorts d_j*x_j and sums the largest floor(Gamma) terms,
plus the fractional next term. Its LP counterpart introduces an auxiliary
nonnegative p and q_j, with p+q_j >= d_j*x_j and
a*x + Gamma*p + sum_j q_j <= B. This is budgeted robust optimization; Gamma
is not a probability. Resource rows are normalized before calling HiGHS,
and continuous shadow prices are converted back to original resource units.
In whole-job mode, flooring preserves feasibility; optional integer repair
tries up to one accepted increment per variable count in total, checking the
robust constraints independently. It may improve utility and leave capacity
unused. It is not a MILP and does not guarantee the integer optimum. The
continuous optimum remains an upper bound up to numerical tolerance.
The current campaign has one measured resource row, CPU seconds of task work.

## Measures

- The arrival trace and workload IDs are identical within each scenario. Across
  scenarios with equal arrival rates the same seeds have identical schedules.
  Arrivals may be recognized late due to task execution and OS scheduling.
- Completed-only latency is conditional on completion within the observation
  window. Also report initial and final unfinished jobs, completion fraction,
  and mean outstanding tasks (task-seconds divided by window length).
- Decision share is clipped decision wall-time overlap with the observation
  window divided by window duration, which includes idle time.
- A stall decision has pending work but no completions in its cycle. This is
  not a guarantee about continuous service or any individual task's wait.
- A constrained decision selects fewer jobs than pending. Actual task CPU
  above its effective budget counts as an observed exceedance. These are
  decision-cohort metrics; a last cycle may finish after the window.
- Process CPU seconds for the entire run and task CPU seconds of jobs
  completed during the window have different scopes. Neither is energy.
- Runtime LP calls, mitigation decisions, declared utility, and per-workload
  completions and pending jobs are recorded. A low-load run may not exercise
  reduced fidelity or the robust constraints.

Calibration stores raw process CPU samples and median plus sample standard
deviation per tier. Holdout observations use separate task seeds and report
exceedances of median plus one standard deviation. This is descriptive evidence,
not a coverage guarantee. Workload quality is measured on separate inputs:
Monte Carlo absolute error against pi and PageRank vector L1 distance to a
500-iteration reference. Neither error metric is identical to the declared
optimization utility, which remains a tunable modeling assumption.

Across independent arrival seeds the report computes two-sided paired Student-t
intervals for adaptive minus comparison. It reports missing pairs if a metric
is undefined. They are descriptive, unadjusted intervals, not simultaneous
confidence regions. A single machine cannot establish cross-hardware validity.
The campaign does not enforce OS quotas, control other processes, or measure
memory, transfers, temperature or energy. The two serial kernels are controlled
microbenchmarks, not representative production traffic.
