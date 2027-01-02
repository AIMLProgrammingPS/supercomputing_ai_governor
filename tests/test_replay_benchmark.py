import math
import tempfile
import unittest
from pathlib import Path

from src.engine.replay_benchmark import (ReplayConfig, arrival_digest, fixed_plan,
                                         make_arrivals, run, summarize)
from src.engine.robust_lp import Fidelity, Workload


class ReplayBenchmarkTests(unittest.TestCase):
    def test_arrivals_are_seeded_absolute_schedules(self):
        config = ReplayConfig(duration=1, warmup=.1)
        a = make_arrivals(123, config)
        self.assertEqual(a, make_arrivals(123, config))
        self.assertNotEqual(arrival_digest(a), arrival_digest(make_arrivals(124, config)))
        self.assertEqual(a, sorted(a, key=lambda e: (e['arrival'], e['id'])))
        self.assertTrue(all(0 <= x['arrival'] < config.duration for x in a))
        self.assertEqual(len({x['id'] for x in a}), len(a))

    def test_window_accounts_for_jobs_in_service_at_end(self):
        config = ReplayConfig(duration=2, warmup=1)
        events = [{'id': 'a', 'arrival': .1}, {'id': 'b', 'arrival': 1.2},
                  {'id': 'c', 'arrival': 1.9}]
        completions = [{'id': 'a', 'arrival': .1, 'completion': 1.1, 'fidelity': 'full'},
                       {'id': 'b', 'arrival': 1.2, 'completion': 2.1, 'fidelity': 'full'}]
        result = summarize(events, completions, 1, 2, [], 0, config)
        self.assertEqual((result['initial_backlog'], result['arrivals'], result['completed'],
                          result['final_backlog_including_in_service']), (1, 2, 1, 2))
        self.assertEqual(result['conservation_residual'], 0)
        self.assertAlmostEqual(result['p95_completed_latency_seconds'], 1.0)

    def test_static_is_a_direct_full_fidelity_budget_rule(self):
        full = Fidelity('full', 1, {'cpu': .2}, {'cpu': 0})
        reduced = Fidelity('reduced', .6, {'cpu': .1}, {'cpu': 0})
        work = [Workload('a', 2, 1, (full, reduced)), Workload('b', 3, 1, (full, reduced))]
        self.assertEqual(fixed_plan(work, .5), {('a', 'full'): 2, ('b', 'full'): 0})

    def test_invalid_configuration(self):
        with self.assertRaises(ValueError):
            ReplayConfig(duration=1, warmup=1)
        with self.assertRaises(ValueError):
            ReplayConfig(rates=(math.nan, 1))
        with self.assertRaises(ValueError):
            ReplayConfig(seeds=(1, 1))

    def test_end_to_end_shared_trace_and_conservation(self):
        config = ReplayConfig(duration=.08, warmup=.01, interval=.01,
                              rates=(60, 40), seeds=(7, 8), calibration_repeats=2)
        with tempfile.TemporaryDirectory() as directory:
            summary = run(config, Path(directory))
            for seed in config.seeds:
                rows = [r for r in summary['per_seed'] if r['seed'] == seed]
                self.assertEqual(len(rows), 3)
                self.assertEqual(len({r['arrival_sha256'] for r in rows}), 1)
                self.assertTrue(all(r['conservation_residual'] == 0 for r in rows))
            self.assertTrue((Path(directory)/'arrivals.csv').exists())
            self.assertTrue((Path(directory)/'summary.json').exists())


if __name__ == '__main__':
    unittest.main()
