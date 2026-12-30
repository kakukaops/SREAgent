from itertools import product
import unittest

from modules.step_trace.lab.branch_bounds import bounds, replay
from modules.step_trace.lab.observation_points import MODES, evaluate, example


class BranchBoundsTests(unittest.TestCase):
    def test_full_replay_and_missing_rival(self):
        for mode in MODES:
            point = evaluate(example(mode), None)["gain"]
            self.assertEqual(replay(mode), (point, point))
            lo, hi = replay(mode, omit_parallel=True)
            self.assertLessEqual(lo, point)
            self.assertGreaterEqual(hi, point)
        self.assertEqual(replay("exposed", omit_parallel=True), (0, 20))
        self.assertEqual(replay("tie", omit_parallel=True), (0, 20))
        self.assertEqual(replay("hidden", omit_parallel=True), (0, 0))

    def test_against_explicit_schedule(self):
        for delta, *others in product(range(5), repeat=5):
            current, repaired = 5, 5-delta
            joins = []
            for t in others:
                rival = current + t - 3
                joins.append((current, [rival], True))
                current = max(current, rival) + 1
                repaired = max(repaired, rival) + 1
            gain = current - repaired
            self.assertEqual(bounds(delta, joins, verified=True), (gain, gain))

    def test_partial_membership_and_invalid_inputs(self):
        self.assertEqual(bounds(20, [(120,[101,115],False)], verified=True), (0,5))
        self.assertEqual(bounds(20, [(120,[121],False)], verified=True), (0,0))
        self.assertIsNone(bounds(20, [(120,[101],True)]))
        for rival in ([], [float("nan")], [True]):
            self.assertIsNone(bounds(20, [(120,rival,True)], verified=True))
