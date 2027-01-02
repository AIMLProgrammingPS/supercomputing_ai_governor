import json
import tempfile
import unittest
from pathlib import Path

from src.engine.robust_lp import Fidelity, Workload, solve_allocation
from src.engine.replay_benchmark import greedy_plan, backlog_area
from src.engine.research_campaign import campaign, POLICIES
from src.engine.campaign_report import report


def workload(name, backlog, cost, utility=1):
    return Workload(name, backlog, 1., (Fidelity('full', utility, {'cpu': cost}, {'cpu': 0.}),))


class Alpha5Tests(unittest.TestCase):
    def test_small_resource_units_and_shadow_price(self):
        for scale in (1., 1e-9, 1e6):
            model = [workload('a', 3, scale)]
            result = solve_allocation(model, {'cpu': 1.5*scale}, whole_jobs=True)
            self.assertAlmostEqual(result.continuous['a','full'], 1.5)
            self.assertEqual(result.planned['a','full'], 1)
            self.assertAlmostEqual(result.shadow_prices['cpu']*scale, 1.)

    def test_integer_repair_fills_residual_without_exceeding_budget(self):
        model = [workload('a', 2, 2.), workload('b', 3, 1., .4)]
        floored = solve_allocation(model, {'cpu': 3}, whole_jobs=True)
        repaired = solve_allocation(model, {'cpu': 3}, whole_jobs=True, repair=True)
        self.assertGreater(repaired.planned_utility, floored.planned_utility)
        self.assertLessEqual(repaired.worst_case_use['cpu'], 3)
        self.assertLessEqual(repaired.planned_utility, repaired.continuous_utility + 1e-8)

    def test_greedy_respects_shared_backlog_and_cost(self):
        model = [Workload('a', 2, 1., (Fidelity('full',1.,{'cpu':2.},{'cpu':0.}),
                                         Fidelity('reduced',.8,{'cpu':1.},{'cpu':0.})))]
        self.assertEqual(greedy_plan(model,4.)['a','full'],2)
        plan = greedy_plan(model,3.)
        self.assertEqual(sum(plan.values()),2)
        self.assertLessEqual(2*plan['a','full']+plan['a','reduced'],3)

    def test_backlog_integral_includes_unfinished(self):
        arrivals = [{'id':'a','arrival':0.}, {'id':'b','arrival':1.5}]
        done = [{'id':'a','completion':1.5}]
        self.assertEqual(backlog_area(arrivals,done,1.,2.),1.)

    def test_campaign_report_detects_tampering(self):
        plan = {'duration': .06, 'warmup': .01, 'interval': .01, 'rates': [20,20],
                'cpu_budgets': [.005], 'gammas': [0,.5], 'seeds':[1,2],
                'quality_seeds':[3,4], 'holdout_repeats':2,'calibration_repeats':2}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/'campaign'
            campaign(plan,root)
            summary = report(root, Path(d)/'report')
            self.assertEqual(summary['scenarios'],2)
            for path in root.glob('budget_*/summary.json'):
                data = json.loads(path.read_text())
                self.assertEqual({r['policy'] for r in data['per_seed']},set(POLICIES))
            with (root/'quality.csv').open('a') as f:
                f.write('tampered\n')
            with self.assertRaisesRegex(ValueError,'checksum'):
                report(root,Path(d)/'bad')

    def test_campaign_report_emits_reconciled_analysis_outputs(self):
        plan = {'duration': .06, 'warmup': .01, 'interval': .01, 'rates': [20,20],
                'cpu_budgets': [.005], 'gammas': [0], 'seeds':[1,2],
                'quality_seeds':[3,4], 'holdout_repeats':2,'calibration_repeats':2}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/'campaign'
            campaign(plan, root)
            out = Path(d)/'report'
            summary = report(root, out)
            self.assertEqual(summary['raw_run_rows'], 10)
            self.assertTrue((out/'analysis.json').is_file())
            self.assertTrue((out/'analysis.md').is_file())
            self.assertTrue((out/'policy_summary.csv').is_file())
            with (out/'policy_summary.csv').open() as stream:
                rows = list(__import__('csv').DictReader(stream))
            self.assertEqual(len(rows), len(POLICIES))
            for row in rows:
                self.assertEqual(float(row['n']), 2)
                self.assertGreaterEqual(float(row['completion_fraction_mean']), 0)
                self.assertLessEqual(float(row['completion_fraction_mean']), 1)
                self.assertGreaterEqual(float(row['zero_stall_rate']), 0)
                self.assertLessEqual(float(row['zero_stall_rate']), 1)
