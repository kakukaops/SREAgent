import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import redirect_stdout
from io import StringIO

from modules.step_trace.lab.model import diagnose, validate
from modules.step_trace.lab.simulate import CASES, simulate, topology
from modules.step_trace.lab.replay import read, run
from modules.step_trace.lab.demo import values


class TestTrace(unittest.TestCase):
    def setUp(self):
        self.t = topology(3, 4)
        self.base = simulate(self.t, 0)

    def pair(self, case="compute", rank="5"):
        return [simulate(deepcopy(self.t), s, case, rank) for s in (1, 2)]

    def test_all_roles(self):
        expected = ["正常", "节点复核", "计算候选", "输入路径", "域内通信",
                    "跨域通信", "正常", "负载不可比", "更新阶段", "证据不足",
                    "证据不足", "多因或未知"]
        self.assertEqual(len(CASES), len(expected))
        for case, verdict in zip(CASES, expected):
            for rank in self.t["ranks"]:
                with self.subTest(case=case, rank=rank):
                    out = diagnose(self.base, self.pair(case, rank))
                    self.assertEqual(out["verdict"], verdict)
                    if case == "compute":
                        self.assertEqual(out["target"], self.t["ranks"][rank]["host"])
                        self.assertEqual(out["path"][0], "backward/"+rank)
                        self.assertEqual(out["blocked_path"][0], "backward/"+rank)
                        self.assertNotEqual(out["blocked_path"][-1], "update/"+rank)
                        self.assertEqual((out["step_ms"], out["wait_ms"]), (130, 35))

    def test_integrity(self):
        for name, mutate in {
            "edge": lambda x: x["events"]["ar/P1"]["deps"].pop(),
            "clock": lambda x: x.update(aligned=False),
            "scope": lambda x: x["scope"].update(attempt="new"),
            "segment": lambda x: x["scope"].update(segment="other"),
            "order": lambda x: x.update(step=1),
            "binding": lambda x: x["topology"]["ranks"]["5"].update(device="other"),
            "work": lambda x: x["work"].pop("5"),
            "member": lambda x: x["topology"]["copies"]["P0"].pop(),
            "time": lambda x: x["events"]["loss/3"].update(end=float("nan")),
        }.items():
            with self.subTest(name=name):
                steps = self.pair()
                mutate(steps[-1])
                self.assertEqual(diagnose(self.base, steps)["verdict"], "证据不足")

    def test_independent_device_evidence(self):
        steps = self.pair()
        for sample in steps:
            sample["alarms"][0]["device"] = "N2"
        self.assertEqual(diagnose(self.base, steps)["verdict"], "计算候选")
        self.assertEqual(diagnose(self.base, steps[:1])["verdict"], "证据不足")
        self.assertEqual(diagnose(self.base, [steps[0], self.pair()[1]])["verdict"], "证据不足")

    def test_coincident_causes(self):
        steps = self.pair()
        for sample in steps:
            # Same group, two equally late inputs. The RS completion stays unchanged.
            for phase in ("backward", "tail", "update"):
                sample["events"][phase+"/6"].update({
                    k: sample["events"][phase+"/5"][k] for k in ("start", "end")})
        self.assertEqual(diagnose(self.base, steps)["verdict"], "多因或未知")

    def test_persistence(self):
        with TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            root = Path(folder)
            report = run(root, 3, 4, "5")
            self.assertEqual(read(root, 0), self.base)
            self.assertEqual(json.loads((root/"report.json").read_text()), report)
            self.assertEqual(len(list(values(report["results"]))), 42)
            self.assertNotIn("step_ms", report["results"]["clock"])

    def test_full_scale(self):
        t = topology()
        base = simulate(t, 0)
        validate(base)
        self.assertEqual(len(base["events"]), 49472)
        out = diagnose(base, (simulate(t, s, "compute", "4097") for s in (1, 2)))
        self.assertEqual(out["target"], "D16-H0")
        self.assertEqual(out["blocked_path"], ["backward/4097", "rs/D16", "ar/P0", "update/0"])
