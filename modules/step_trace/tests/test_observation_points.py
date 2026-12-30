import unittest

from modules.step_trace.lab import observation_points as points
from modules.step_trace.lab.blocking import replay


class ObservationTests(unittest.TestCase):
    def test_replay_consistency(self):
        cases = points.report()["cases"]
        for mode in ("exposed", "hidden", "tie"):
            reference = replay(mode)
            actual = cases[mode]["full"]
            estimate = reference["estimate"]
            self.assertEqual(actual["step"], estimate["model_step_ms"])
            self.assertEqual(actual["gain"], max((v["model_saved_ms"] for v in estimate["scenarios"]), default=0))
            self.assertEqual(actual["wait"], 27)
        self.assertEqual(cases["exposed"]["full"]["review"], "uid-n0017")
        for case in cases.values():
            self.assertEqual(case["full"]["review"], "uid-n0017")

    def test_wait_and_transfer_boundaries(self):
        cases = points.report()["cases"]
        self.assertEqual([cases["queue"]["full"][k] for k in ("tail", "transfer")], [5, 1])
        self.assertEqual([cases["release"]["full"][k] for k in ("wait","block","rest")], [32,27,5])
        self.assertEqual([cases["early"]["full"][k] for k in ("wait","block","gain")], [0,0,0])

    def test_each_deletion(self):
        for mode, item in points.report()["cases"].items():
            for key, lost in item["drops"].items():
                x = points.example(mode)
                del x[key]
                result = points.evaluate(x, "uid-n0017")
                needed = {"identity", "clock", "binding", "signal", "work", "edge", "C", "K", "R", "A"}
                self.assertEqual(result["review"], None if key in needed else "uid-n0017")
                for field, value in item["full"].items():
                    self.assertEqual(result[field], None if field in lost else value)
                if key not in ("signal", "binding"):
                    self.assertIsNone(result["gain"])
        drops = points.report()["cases"]["exposed"]["drops"]
        self.assertEqual(drops["P"], ["gain"])
        self.assertEqual(drops["S"], ["transfer", "gain"])
        self.assertEqual(drops["binding"], ["review"])

    def test_ambiguous_or_invalid_samples(self):
        for patch in (dict(error=11), dict(E=90), dict(S=110), dict(T=140), dict(R=float("nan")),
                      dict(edge=False), dict(P=140), dict(L=90), dict(identity=False)):
            self.assertIsNone(points.evaluate(points.example("exposed") | patch, "uid")["gain"])

    def test_page_current(self):
        self.assertEqual(points.render(), (points.HERE/"docs/observation-points.html").read_text())
