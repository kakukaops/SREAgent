"""Offline evidence limits. No device hooks or production thresholds."""
import unittest

from modules.step_trace.lab import ablation, blind_worker
from modules.step_trace.lab.observation_points import evaluate, example


class MinimumEvidenceTests(unittest.TestCase):
    def test_candidates_without_operation_summary(self):
        mesh = ablation.cluster(1024)
        for case in ("compute", "host", "data", "same_node", "within", "across", "wait", "cp_wait"):
            for seed in ablation.SEEDS:
                with self.subTest(case=case, seed=seed):
                    frame, key = ablation.inject(mesh, case, seed)
                    reduced = ablation.project(frame, "operations", seed)
                    result = blind_worker.run(reduced)
                    self.assertEqual(result["status"], "review")
                    self.assertCountEqual(result["selected"], key["truth"])
                    self.assertFalse(result["waiting"])
                    self.assertFalse(blind_worker.run(ablation.project(reduced, "progress", seed))["selected"])

    def test_shared_domain_needs_evidence(self):
        frame, _ = ablation.inject(ablation.cluster(1024), "shared", 17)
        self.assertEqual(blind_worker.run(frame)["status"], "shared_domain")
        result = blind_worker.run(ablation.project(frame, "operations", 17))
        self.assertEqual(result["status"], "undetermined")
        self.assertFalse(result["selected"])

    def test_one_unseen_boundary_can_change_gain(self):
        base = example("exposed")
        self.assertEqual(evaluate(base, None)["gain"], 20)
        # All other observations, including step duration, remain identical.
        for point, value in dict(D=100, N=105, Q=120, P=130).items():
            with self.subTest(point=point):
                alternative = dict(base, **{point: value})
                self.assertEqual(evaluate(alternative, None)["gain"], 0)
                del alternative[point]
                self.assertIsNone(evaluate(alternative, None)["gain"])

    def test_completion_matters_when_consumer_overlaps(self):
        x = dict(example("exposed"), N=95)
        self.assertEqual(evaluate(x, None)["gain"], 10)
        self.assertEqual(evaluate(dict(x, E=101), None)["gain"], 6)
