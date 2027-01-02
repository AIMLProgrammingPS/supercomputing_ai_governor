# Scheduled arrival benchmark: experimental pilot

This experiment replays the same Poisson arrival times, measured in seconds
from the start of each run, for each policy and seed. A new task is eligible
once its scheduled time has passed. Tasks execute serially and are not
preemptible; arrivals during a task are recognized at the next decision.
An overloaded decision loop skips missed decision ticks; it does not recover
unused budgets for missed ticks. Policy order rotates across seeds.

The unmanaged policy runs all waiting tasks at full fidelity. The static policy
uses a direct workload-order, full-fidelity greedy rule limited by half the
nominal per-decision task CPU budget; it does not call the LP. The adaptive
policy uses the existing robust LP and controller. This static rule can starve
later workloads and should not be interpreted as an OS CPU limit. LP budgets
are based on estimated task work; actual CPU can exceed the estimate. The
controller now reads the CPU/wall ratio between decision samples, including
idle time; it is not total host utilization. It cannot detect competing processes.

The scheduled arrival trace is identical by construction, but the operating
system can delay each policy differently. Every task has an arrival offset and
completion offset. A job completing after the observation horizon is counted
as unfinished at that horizon, including in-service work. Completed-only p95
can improve when slow jobs remain unfinished; always report backlog and
completion fraction beside it. The reported decision share is decision wall
time for decisions started in the measured window divided by the full window,
including idle time. Decision wall time is clipped to its overlap with the measurement window. CPU time is recorded for the entire run and is not a
window-normalized utilization or evidence of resource savings.

LP coefficients are medians from calibration; deviations are sample standard
deviations. They are descriptive inputs, not coverage bounds. Gamma controls
the row-wise budgeted uncertainty set; it is not a probability. Fidelity
utility remains a declared weight. The separate fidelity.csv compares kernel
outputs; for Monte Carlo it also records error against pi. PageRank produces a
weighted checksum, so its absolute difference is a diagnostic only, not an
error norm for the rank vector.

For allocation variables x[j,f] (jobs per decision), the LP maximizes the
sum of priority[j] * utility[j,f] * x[j,f], with the sum over fidelity tiers
bounded by each workload's current queue. Each resource row constrains the
worst-case sum of (nominal[j,f] + deviation[j,f]*z[j,f]) * x[j,f] to the
supplied capacity, for 0 <= z <= 1 and sum(z) <= Gamma. The controller may
derate the CPU budget and alter priorities using its EMA state. The LP is
continuous; its conservative whole-job plan is rounded after optimization,
and therefore is not guaranteed to be the optimal integer solution. Shadow
prices belong to the continuous problem. See alpha1_model.md for details.
The native replay has one resource row; this experiment does not validate the
other dimensions supported by the generic LP.

Run the pilot on the target machine from the repository root:

```bash
python -m src.engine.replay_benchmark --duration 2 --warmup 0.4 --seeds 3 --output logs/replay_pilot
```

Use independent runs, enough seeds, representative workloads and predeclared
settings for research claims. The CSV files hold arrivals, completions,
decision timings and fidelity diagnostics; summary.json records environment,
configuration, calibration, per-seed metrics and paired t intervals. Paired
intervals may be unavailable when p95 cannot be computed for one policy.
The short default is a smoke pilot, not a publication study. The previous
native benchmark uses seeded per-epoch arrival counts rather than a fixed
real-time trace; keep its results separate from this experiment.

For the expanded five-policy alpha.5 campaign, see [research campaign](research_campaign.md).
