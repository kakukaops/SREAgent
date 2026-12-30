import unittest

from modules.step_trace.lab.hybrid import build
from modules.step_trace.lab.rotation import run
from modules.step_trace.lab.simulate import topology


class RotationTest(unittest.TestCase):
    def test_budget_and_coverage(self):
        sites = (("1", 1, 2), ("1", 0, 2), ("1", 1, 1), ("17", 1, 2))
        rows = run(2, 32, sites)
        for index, row in enumerate(rows, 1):
            for mode in ("fixed", "rotate"):
                self.assertEqual(row[mode]["events"], 64)
                self.assertFalse(row[mode]["errors"])
            self.assertEqual(row["fixed"]["hits"], [1, 2, 3, 4] if index == 1 else [])
            self.assertEqual(row["rotate"]["hits"], [index])

    def test_layer_bounds(self):
        with self.assertRaises(ValueError):
            build(topology(2, 16), "compute", "1", inject_layer=4)
