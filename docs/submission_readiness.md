# Research and manuscript readiness

The study asks how application-level admission policies trade completed work,
latency, task quality, and decision cost under the same scheduled arrivals.
The current implementation is a pilot. The existence of a controller and
passing tests does not establish an advantage over competing policies.

For a fixed observation window [a,b), report the initial unfinished tasks,
arrivals in the window, tasks completed in the window, and tasks unfinished at
b. Conservation requires initial + arrivals - completed - unfinished = 0.
The completed-task latency percentiles exclude unfinished jobs; always report
the latter and the completion fraction. Decision wall time divided by the
window includes idle time in its denominator; it is not the fraction of CPU
consumed by the governor and is not an overhead estimate under arbitrary load.

For paired seed i and a metric M, calculate the difference M(adaptive,i) -
M(baseline,i). Describe the unit, window, number of complete pairs, estimate,
and uncertainty interval. Student-t intervals across a few seeds can be wide
and sensitive to assumptions; repeated runs on a single machine do not
establish performance across devices. Do not interpret an interval around zero
as proof that two policies are equivalent. Avoid claims of energy, CPU or
memory savings without measurements appropriate to those claims.

Before submission:

- Define the research question and a primary outcome before the final runs.
- Use representative workload cases and an active budget; inspect backlog,
  fairness, task quality, and stability across settings as well as throughput.
- Compare unmanaged and a direct static heuristic. Include a stronger relevant
  baseline where feasible and describe each policy's access to information.
- Use the shared calibration and randomized scenario order, assess actual
  budget exceedances and held-out cost error, and report uncertainty without
  promising a coverage probability.
- Record raw arrivals, task outputs, timing, platform, package versions,
  seed, configuration, and the exact code revision. Preserve all valid runs.
- Review the formulation, related work, citations, tables, figure labels,
  author contributions, disclosure statements, and journal requirements.
- Write the results and limitations from the final evidence. Retire old numbers
  that cannot be reproduced under the corrected implementation.

The implementation schedules work inside a single Python process. It does not
enforce a system CPU quota, cap other applications, or measure whole-machine
memory, I/O, temperature, or energy. See replay_benchmark.md and
research_campaign.md for the detailed experimental assumptions.
