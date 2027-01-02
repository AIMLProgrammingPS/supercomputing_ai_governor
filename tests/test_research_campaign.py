import json
import math
import tempfile
import unittest
from pathlib import Path

from src.engine.native_benchmark import NativeBenchmarkConfig, _kernel
from src.engine.research_campaign import campaign, pagerank_vector, quality_rows, validate_plan


class CampaignTests(unittest.TestCase):
    def test_rank_vector_matches_existing_checksum(self):
        config = NativeBenchmarkConfig()
        for seed in (1, 40):
            rank = pagerank_vector(seed, config.pagerank_nodes, config.pagerank_full_iterations)
            checksum = math.fsum((i+1)*v for i,v in enumerate(rank))
            self.assertAlmostEqual(checksum, _kernel('pagerank', 'full', seed, config))
            self.assertAlmostEqual(sum(rank), 1.0)

    def test_quality_reports_reference_errors(self):
        rows = quality_rows([1, 2], NativeBenchmarkConfig())
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r['full_error'] >= 0 and r['reduced_error'] >= 0 for r in rows))

    def test_plan_rejects_duplicate_seeds(self):
        plan = {'duration': .08, 'warmup': .01, 'interval': .01, 'rates': [10, 10],
                'cpu_budgets': [.005], 'gammas': [0], 'seeds': [1, 1],
                'quality_seeds': [20], 'holdout_repeats': 2, 'calibration_repeats': 2}
        with self.assertRaises(ValueError):
            validate_plan(plan)

    def test_campaign_writes_manifest_and_refuses_overwrite(self):
        plan = {'duration': .06, 'warmup': .01, 'interval': .01, 'rates': [20, 20],
                'cpu_budgets': [.005], 'gammas': [0], 'seeds': [1, 2],
                'quality_seeds': [20], 'holdout_repeats': 2, 'calibration_repeats': 2}
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)/'new'
            scenarios = campaign(plan, target)
            self.assertEqual(len(scenarios), 1)
            self.assertTrue((target/'quality.csv').exists())
            hashes = json.loads((target/'sha256.json').read_text())
            self.assertIn('plan.json', hashes)
            self.assertIn('budget_00_gamma_00/summary.json', hashes)
            with self.assertRaises(FileExistsError):
                campaign(plan, target)


if __name__ == '__main__':
    unittest.main()
