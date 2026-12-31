# Alpha.1 — scope, formulation and verification

## Scope

This is the first controller/model replacement, not the closed-loop
experimental milestone. It carries forward no claimed savings percentage,
hardware performance guarantee, or stable-queue theorem. Default settings
(including EMA coefficients, thresholds, derating and priority gain) are
engineering hypotheses to tune/test on independent data later. Inputs to
the example are explicitly synthetic. No hardware calibration was done.

## Allocation variables and units

For workload class i and fidelity tier f, x[i,f] >= 0 is the amount of
service provisioned per decision epoch. The units are divisible jobs/epoch
(or work-equivalent jobs); the optional whole_jobs mode floors service
quantities to whole jobs. Neither a worker count nor an OS core affinity
follows directly from this LP.

B[i] is the current backlog before service, in jobs and consistent with
x[i,f]; w[i]>0 is a priority weight; q[i,f] in (0,1] is an externally
provided fidelity utility. The q values are utility coefficients, not measured
algorithms' accuracy. Alpha.2 must calibrate or independently validate
acceptable fidelity tiers (e.g., common-reference Monte Carlo and PageRank
error), and preserve task identity across epochs. All alternative tiers
within a class service the same task population, so their service sum cannot
exceed the class backlog.

For each resource r, a[r,i,f]>=0 is nominal consumption per serviced job,
d[r,i,f]>=0 is the maximum positive coefficient deviation, and b[r]>=0 is
the resource budget for this epoch. Use explicit, consistent units e.g.:

| Resource | Coefficient | Budget |
|---|---|---|
| cpu | core-seconds/job | core-seconds/epoch |
| transfer | GB transferred/job | GB transferred/epoch |

The second row is a transfer volume budget, not directly measured memory
bandwidth or allocated memory. Other resources can be supplied, provided
they admit additive consumption per job at this resolution. Coefficients
must eventually be measured or otherwise defensibly modeled.

## Model

Flatten (i,f) into j=1,...,n. The continuous objective is:

    maximize sum_j (w_i * q_j) x_j
    subject to sum_{j in class i} x_j <= B_i
               x_j >= 0

For each resource r we impose a budgeted robust constraint:

    max_{0<=u_rj<=1, sum_j u_rj<=Gamma}
      sum_j (a_rj + d_rj u_rj) x_j <= b_r

Gamma in [0,n] is the uncertainty budget per resource row. Fractional
budgets are valid. Gamma is not a probability, a confidence level or a
uniform resource multiplier. This implementation treats each tier/class
coefficient as an uncertain term; dependence/grouping needs empirical
justification or a revised uncertainty set in subsequent experiments.

For fixed x, maximizing the deviations is a linear program; dualizing it
gives nonnegative p_r and z_rj:

    sum_j a_rj x_j + Gamma p_r + sum_j z_rj <= b_r
    p_r + z_rj >= d_rj x_j
    p_r, z_rj >= 0

These conditions are solved jointly with the backlog constraints and utility
objective using scipy.optimize.linprog(method="highs-ds"). Gamma=0 omits
unneeded auxiliary variables. In contrast to the former model, nonproportional
resource rows and shared per-class backlog caps couple the fidelity choices.
A general multi-class instance has no single aggregate x1+x2 bound. This
does not prove that LP solving is faster than an analytical or heuristic
controller; such comparisons remain necessary.

Independent feasibility check: for each resource, sort the deviations
d_rj*x_j descending. Add the largest floor(Gamma) products and the fractional
part of Gamma times the next product to nominal use. Compare to the budget
with a documented floating-point tolerance (1e-7 * max(1, budget)), and
check each class demand constraint. This directly computes worst-case use.
The full-demand fast path chooses the highest-utility tier for each class;
if feasible, it is optimal given positive priorities and demand upper bounds.
It reports no LP shadow prices and zero solver time; controller time is
still measured. When HiGHS solves, its resource inequality marginal for
minimizing negative utility is sign-reversed. Shadow prices describe local
continuous optimal-value sensitivity, not physical relief, a stability proof,
or the value of the floored plan. Duals may be nonunique at degenerate optima.
Solver or independent feasibility failure raises an error; no fabricated plan.

For indivisible jobs, whole_jobs conservatively floors each continuous
allocation. Since coefficients are nonnegative and all constraints are upper
bounds, flooring preserves feasibility (up to numerical tolerance). It
can leave capacity idle, lose utility or yield zero service. It is NOT
guaranteed integer-optimal or starvation-free. Test feasibility of the
planned allocation and report both utilities. Alpha.2 will need a discrete
scheduler or continuous-work semantics and explicit completion/quality metrics.

## State/control law

The controller accepts CPU utilization in [0,100] percent and actual backlog
by workload class. Aggregate backlog is the sum. Alpha.1 does not obtain
telemetry itself. Independent EMAs update each observation; first samples
initialize the state. Hysteresis enters mitigation if E_cpu>T_cpu or E_q>T_q
and releases only if both are at/below their lower release thresholds.

    s_cpu = clip((E_cpu-T_cpu)/(100-T_cpu), 0, 1)
    s_q   = clip((E_q-T_q)/T_q, 0, 1)
    S     = max(s_cpu, s_q)
    b_cpu_eff = b_cpu * (1 - max_cpu_derating*s_cpu)
    w_i_eff = w_i*(1 + queue_priority_gain*s_q*B_i/sum(B))

If total backlog is zero the final ratio is zero. All other budget rows are
unchanged. CPU congestion can derate the caller's CPU budget, whereas queue
congestion raises the relative utility of serving more backlogged workloads
instead of arbitrarily reducing service capacity. Hysteresis is recorded as
the mode diagnostic; continuous pressure formulas, not the mode flag,
determine the numerical adjustments even within the hysteresis band.
Neither this rule nor hysteresis guarantees closed-loop stability or fairness.
Alpha.2 must evaluate dynamics with actual prior actions influencing state,
and compare this rule against reasonable rival controllers.

Controller state is instance-local and reset between runs. Invalid
observations/configs raise; a failed allocation restores preceding EMA
state. No random sampler, guessed queue pressure, fake savings, or
silent solver substitution is used by the new model/controller.

## Timing

The LP timer uses monotonic perf_counter_ns around scipy's call only.
Controller timing starts before validation and includes input validation,
EMA, model construction, the solver (if called) and feasibility
verification through result packaging prior to ControllerDecision creation.
These diagnostics exclude OS sampling, scheduler dispatch, workload runtime,
logging and external process effects. They must not be described as
end-to-end framework overhead or task latency.

## Test and modeling assumptions

The tests compare the budget support function against an independently
solved adversarial LP, compare the robust counterpart's optimum to a
scenario-enumerated reference LP, verify shadow prices with finite
differences, and exercise pressure/hysteresis, solver failure, fast-path
optimality, validation and quantization.

Alpha.2 must supply exogenous arrival/background traces and independent
endogenous queue trajectories for unmanaged, static and adaptive policies.
Before native execution, choose task granularity, capacity units, service
and quality models; do not confuse differently sized mathematical
problems with equal-quality work. Alpha.3 will calibrate resource
coefficients and evaluate process-level actuation without claiming
unsupported affinity on macOS.
