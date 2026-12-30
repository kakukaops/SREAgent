import unittest
from itertools import product

from modules.step_trace.lab.compute_limits import coverage, excess, interval


class ComputeLimitsTests(unittest.TestCase):
    def test_example(self):
        healthy = dict(span_ms=60, error_ms=1, max_other_ms=0)
        for other, lower in ((None, -61), (20, -2), (4, 14), (0, 18)):
            self.assertEqual(excess(healthy, dict(healthy, span_ms=80, max_other_ms=other)), (lower, 22))

    def test_interval_contains_all_feasible_durations(self):
        for span, error, bound in product(range(1, 6), range(3), range(6)):
            lo, hi = interval(dict(span_ms=span, error_ms=error, max_other_ms=bound))
            feasible = [t-w for t in range(max(0, span-error), span+error+1)
                        for w in range(min(t, bound)+1)]
            self.assertEqual((lo, hi), (min(feasible), max(feasible)))

    def test_missing_and_invalid(self):
        for value in (-1, True, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                interval(dict(span_ms=60, error_ms=1, max_other_ms=value))
        self.assertEqual(interval(dict(span_ms=60, error_ms=1)), (0, 61))

    def test_every_offset(self):
        self.assertEqual(coverage("1"+"0"*19), (0, 0, 20))
        self.assertEqual(coverage("11"+"0"*38), (0, 2, 40))
        self.assertEqual(coverage("110"), (2, 3, 3))
        for n in range(1, 10):
            for bits in product("01", repeat=n):
                if coverage("".join(bits))[0] >= 2:
                    self.assertGreaterEqual(3 * bits.count("1"), 2*n)

    def test_fixed_third_step(self):
        self.assertEqual(coverage("110", require_target=True), (2, 2, 3))
        self.assertEqual(coverage("11"+"0"*38, require_target=True), (0, 1, 40))
        self.assertEqual(coverage("1", require_target=True), (3, 1, 1))
