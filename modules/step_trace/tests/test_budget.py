import json
import unittest
from modules.step_trace.lab.budget import classify, observe
from modules.step_trace.lab.budget_report import score
from modules.step_trace.lab.hybrid import build, diagnose
from modules.step_trace.lab.simulate import topology


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.t = topology(2, 32)
        self.ref = build(self.t, "healthy", "1", count=3)["events"]

    def pair(self, case, points=4, target="1", mb=1, step=40):
        sample = build(self.t, case, target, count=3, inject_mb=mb)
        before = observe(self.t, self.ref, step=20, points=points, anchor="1")
        record = observe(self.t, sample["events"], step=step, points=points, anchor="1")
        return before, json.loads(json.dumps(record)), diagnose(self.ref, sample)

    def test_microbatches(self):
        self.assertEqual(self.ref["input/mb2/1"].parents, ("backward/mb1/0/1",))
        self.assertEqual(sum(k.startswith("update/") for k in self.ref), 64)
        self.assertFalse(any("/mb1/" in k and k.startswith(("rs/", "ar/")) for k in self.ref))
        self.assertEqual(self.ref["update/0"].end, 1046)
        active = [self.ref[k] for k in ("backward/mb2/1/1", "ag/mb2/0/D0",
                                        "rs/mb2/2/D0", "ar/mb2/3/P1")]
        self.assertLess(max(e.start for e in active), min(e.end for e in active))

    def test_plans(self):
        for rank in ("1", "5", "13"):
            for case in ("skew", "compute", "ep"):
                for n in (0, 2, 4):
                    a, b, full = self.pair(case, n, rank)
                    self.assertEqual(len(b["rows"]), 4 if n else 0)
                    for row in b["rows"].values():
                        self.assertEqual("input" in row and "release" in row, n == 4)
                    verdict = classify(a, b)
                    hit = n == 4 or (n == 2 and case != "ep")
                    self.assertEqual(score(full, verdict), "同范围" if hit else "未定界")
                    if hit:
                        self.assertEqual(score(full, dict(verdict, target="99")), "误判")

    def test_blind_spots(self):
        for kwargs in [dict(case="tp"), dict(case="cp"), dict(case="fabric", mb=2),
                       dict(case="compute", step=41), dict(case="compute", mb=0),
                       dict(case="compute", target="17")]:
            a, b, full = self.pair(**kwargs)
            self.assertEqual(score(full, classify(a, b)), "未定界")
        for case in ("healthy", "hidden"):
            a, b, full = self.pair(case)
            self.assertEqual(score(full, classify(a, b)), "正确排除")

    def test_bad_evidence(self):
        for case in ("compute", "ep"):
            for key, val in (("step", 1), ("scope", {}), ("local", -1), ("error", 25),
                             ("mb", 2), ("input", None), ("release", 0)):
                a, b, _ = self.pair(case)
                b["rows"]["1"][key] = val
                self.assertIsNone(classify(a, b)["target"], (case, key))
            a, b, _ = self.pair(case)
            del b["rows"]["5"]
            self.assertEqual(classify(a, b)["status"], "组内缺样")
            b["step_ms"] = None
            self.assertIsNone(classify(a, b)["target"])
