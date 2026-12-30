import unittest

from modules.step_trace.lab.model import diagnose, summary, validate
from modules.step_trace.lab.simulate import simulate, topology
from modules.step_trace.lab.sparse import analyze, project


class SparseTest(unittest.TestCase):
    def setUp(self):
        self.topo = topology(3, 4)
        self.base = simulate(self.topo, 0, count=3)
        self.sample = simulate(self.topo, 20, "compute", "5", count=3, inject_mb=1)

    def pair(self, mb=1, error=1):
        return project(self.base, "D1", mb, error), project(self.sample, "D1", mb, error)

    def test_graph(self):
        validate(self.base)
        self.assertEqual(summary(self.base)["step_ms"], 260)
        events = self.sample["events"]
        self.assertEqual(sum(k.startswith("update/") for k in events), 12)
        self.assertEqual(sum(k.startswith("rs/") for k in events), 3)
        self.assertEqual(events["mb2/input/5"]["deps"], ["mb1/tail/5"])
        for mb in range(3):
            pair = (simulate(self.topo, i, "compute", "5", count=3, inject_mb=mb)
                    for i in (20, 40))
            result = diagnose(self.base, pair)
            self.assertEqual(result["step_ms"], 300)
            self.assertEqual(result["blocked_path"][0], f"mb{mb}/backward/5")

    def test_local_vs_propagated(self):
        local = analyze(*self.pair(1))
        late = analyze(*self.pair(2))
        self.assertEqual((local["rank"], late["rank"]), ("5", "5"))
        self.assertEqual((local["local_delta_ms"], late["local_delta_ms"]), (40, 0))
        self.assertEqual(late["status"], "仅观察到晚到")
        self.assertIsNone(analyze(*self.pair(0))["rank"])

    def test_clock_bounds(self):
        for error in (None, 20, 21, float("nan"), -1):
            result = analyze(*self.pair(error=error))
            self.assertIsNone(result["rank"])
            self.assertEqual(result["local_outliers"], ["5"])
        self.assertEqual(analyze(*self.pair(error=19))["min_gap_ms"], 2)

    def test_missing_member(self):
        for member in ("4", "5"):
            a, b = self.pair()
            del b["rows"][member]
            out = analyze(a, b)
            self.assertTrue(out["slow"])
            self.assertIsNone(out["rank"])
            self.assertEqual(out["missing"], [member])

    def test_reject_mixed_samples(self):
        for key, value in (("step", 21), ("mb", 0), ("scope", {}), ("group", "D2"),
                           ("work", 1), ("local", None), ("ready", -10)):
            a, b = self.pair()
            b["rows"]["5"][key] = value
            self.assertIsNone(analyze(a, b)["rank"])
        a, b = self.pair()
        b["scope"] = dict(b["scope"], attempt="a2")
        self.assertIsNone(analyze(a, b)["slow"])

    def test_normal_and_limit(self):
        a, b = self.pair()
        b["step_ms"] = 270
        self.assertFalse(analyze(a, b)["slow"])
        with self.assertRaises(ValueError):
            project(self.base, "D1", 3, 1)
