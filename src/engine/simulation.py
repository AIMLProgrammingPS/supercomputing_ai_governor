"""Legacy workload kernels retained for later native benchmarking.

These functions are NOT validated resource actuators: threading does not imply
core pinning and graph resizing does not imply comparable PageRank accuracy.
The old synthetic queue/telemetry benchmark is retired; see v1.1.17 in Git.
"""
from __future__ import annotations

import math
import random
from concurrent.futures import ThreadPoolExecutor

BASE_MONTE_CARLO_ITERATIONS = 8_000
BASE_PAGERANK_NODES = 200


def execute_monte_carlo_pricing(iterations: int = BASE_MONTE_CARLO_ITERATIONS, workers: int = 1):
    """Runs a Monte Carlo European call option kernel."""
    workers = max(1, workers)

    def price_slice(slice_iterations: int):
        spot_price = 100.0
        strike_price = 101.0
        risk_free_rate = 0.03
        volatility = 0.20
        maturity_years = 1.0
        payoff_total = 0.0
        drift = (risk_free_rate - 0.5 * volatility * volatility) * maturity_years
        diffusion = volatility * math.sqrt(maturity_years)
        for _ in range(slice_iterations):
            terminal_price = spot_price * math.exp(drift + diffusion * random.gauss(0.0, 1.0))
            payoff_total += max(terminal_price - strike_price, 0.0)
        return math.exp(-risk_free_rate * maturity_years) * payoff_total

    base, remainder = divmod(max(1, iterations), workers)
    slices = [base + (1 if worker < remainder else 0) for worker in range(workers)]
    with ThreadPoolExecutor(max_workers=workers) as executor:
        total_payoff = sum(executor.map(price_slice, slices))
    return total_payoff / max(1, iterations)

def execute_pagerank_graph(nodes: int = BASE_PAGERANK_NODES, iterations: int = 3):
    """Runs dense PageRank-style power iteration over a stochastic graph."""
    nodes = max(2, nodes)
    damping = 0.85
    teleport = (1.0 - damping) / nodes
    matrix = []
    for _ in range(nodes):
        row = [random.random() for _ in range(nodes)]
        row_sum = sum(row) + 1e-9
        matrix.append([value / row_sum for value in row])

    vector = [1.0 / nodes] * nodes
    for _ in range(max(1, iterations)):
        new_vector = [teleport] * nodes
        for i in range(nodes):
            for j in range(nodes):
                new_vector[i] += damping * matrix[j][i] * vector[j]
        norm = sum(new_vector) + 1e-9
        vector = [value / norm for value in new_vector]
    return vector

def run_resource_constrained_simulation(*args, **kwargs):
    raise RuntimeError(
        "Legacy hardware demo retired: synthetic queue pressure and invalid "
        "savings metrics are not measurements. Native actuation is planned for alpha.3."
    )


if __name__ == "__main__":
    run_resource_constrained_simulation()
