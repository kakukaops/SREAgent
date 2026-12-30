import unittest

from modules.step_trace.lab.hybrid import build, diagnose, groups
from modules.step_trace.lab.hybrid_report import extract
from modules.step_trace.lab.simulate import topology


class HybridTest(unittest.TestCase):
    def setUp(self):
        self.t = topology(3, 32)
        self.ref = build(self.t, "healthy", "1")["events"]

    def test_axes(self):
        tiles = groups(self.t)
        for r in self.t["ranks"]:
            memberships = {axis: set(rs) for (axis, _), rs in tiles.items() if r in rs}
            self.assertEqual({k: len(v) for k, v in memberships.items()}, dict(tp=2, cp=2, ep=4))
            self.assertEqual(set.intersection(*memberships.values()), {r})

    def test_load(self):
        for r in ("0", "15", "67", "95"):
            for case, verdict in (("skew", "专家负载变化"), ("compute", "专家计算候选")):
                sample = build(self.t, case, r)
                result = diagnose(self.ref, sample)
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(result["delta"], 20)
                rows = extract(self.t, sample, r)
                self.assertIn(result["evidence"][0], {row["key"] for row in rows})
                for (axis, _), members in groups(self.t).items():
                    if axis == "ep":
                        self.assertEqual(sum(sample["events"]["expert/2/"+m].work
                                             for m in members), 256)

    def test_overlap(self):
        active = [self.ref[k] for k in ("backward/1/1", "ag/0/D0", "rs/2/D0", "ar/3/P1")]
        self.assertEqual((max(e.start for e in active), min(e.end for e in active)), (292, 297))
        self.assertEqual(diagnose(self.ref, build(self.t, "hidden", "1"))["delta"], 0)

    def test_collectives(self):
        for case in ("tp", "cp", "ep"):
            self.assertEqual(diagnose(self.ref, build(self.t, case, "2"))["verdict"],
                             case.upper()+" 通信组")

    def test_shared(self):
        sample = build(self.t, "fabric", "1")
        self.assertIn("共享路径候选", diagnose(self.ref, sample)["verdict"])
        sample["alarms"].clear()
        self.assertEqual(diagnose(self.ref, sample)["verdict"], "跨域通信组")
        self.assertEqual(diagnose(self.ref, build(self.t, "unmapped", "1"))["verdict"], "跨域通信组")
        del sample["events"]["expert/2/0"]
        with self.assertRaises(ValueError):
            diagnose(self.ref, sample)
