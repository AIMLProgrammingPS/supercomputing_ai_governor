# Alpha.2 queue experiment specification

## Purpose and scope

This experiment checks the controller in an explicit discrete-time queue
model. It compares three policies under common exogenous arrivals while
allowing each policy's prior service to change its own future backlog.
The model is synthetic. It is not a hardware benchmark, physical utilization
measurement, or validation of endpoint performance.

## Arrival process and state

For each seed, two independent Poisson arrivals are generated per epoch with
configured rates. The resulting arrival trace is reused exactly across all
three policies. Each policy has its own class backlogs. At epoch k:

    Q[i,k+1] = Q[i,k] + A[i,k] - D[i,k]

where A is the common arrival count and D is service actually completed.
The implementation caps completed service by available backlog and checks
conservation in tests. Run initialization and warm-up are deterministic for
a given seed. Warm-up epochs are excluded from aggregate steady-state metrics
but retained in the trace.

## Policies

- Unmanaged: serve full-fidelity work with no resource cap. This can exceed
  either modeled capacity and is a reference for unconstrained demand.
- Static 50%: optimize the same service utility model subject to half of
  each nominal resource budget, without state-responsive queue/CPU changes.
- Adaptive LP: use the alpha.1 governor, robust uncertainty budget, separate
  queue and CPU pressure inputs, and full nominal capacity budgets.

All policies consume the same per-job resource coefficient tables and quality
values. They can select different amounts and fidelity tiers, so quality
must be reported alongside throughput. This implementation uses a fixed
synthetic CPU signal (50 percent) and synthetic resource coefficients;
alpha.3 will require measured signals and calibrated coefficients.

## Metrics

- Completed throughput: total completed jobs divided by measured epochs.
- Remaining backlog area: sum of end-of-epoch queued jobs; units are job-epochs.
- Queue delay proxy: per-epoch total queue before service divided by jobs
  served that epoch, in epochs. It is undefined when service is zero; such
  epochs are assigned a large sentinel only for percentile ordering. This
  is an approximate workload queue delay, not observed task completion time.
- Stall epochs: epochs with backlog and no service; zero-stall continuity
  means no such epochs in the measured interval.
- Mean resource use: sums of modeled per-job coefficient times service,
  reported in the corresponding synthetic resource units.
- Mean fidelity: quality-weighted completed jobs divided by completed jobs.
- Cross-seed aggregates: equal-weight arithmetic mean of each seed's metric.
  No confidence intervals or significance claims are included yet.

## Reproduction and limits

Default run: Python random seeds 100 through 129, 500 epochs per seed,
first 50 epochs excluded from aggregate metrics, arrival rates (1.5, 1.0),
CPU budget 6 core-seconds per epoch, transfer budget 6 GB per epoch,
and Gamma=0.25. These are benchmark design parameters, not measured
hardware specifications. The CSV trace contains arrivals, queue state,
service, and modeled resource use for every policy/seed/epoch. The JSON
summary stores parameters and per-seed outputs.

The benchmark does not model task-specific service distributions, task-level
completion timestamps, process scheduling, operating-system noise, thermal
behavior, real memory bandwidth, energy, or hardware affinity. Its delay
proxy must not be presented as tail task latency. Queue stability is not
proven; a finite horizon with bounded backlog is not a stability guarantee.
