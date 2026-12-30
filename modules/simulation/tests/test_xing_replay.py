import unittest

from modules.step_trace.lab.xing.xing_trace import diagnose
from modules.simulation.src.xing_replay import CASES, window


class XingReplay(unittest.TestCase):
    def setUp(self):
        self.base = [window("normal", i) for i in range(3)]

    def test_rotations(self):
        for i in range(4):
            node = f"host-{i}"
            expected = {
                "normal": ("正常", "-"), "hidden": ("正常", "-"),
                "compute": ("节点复核", node), "no_alarm": ("计算候选", node),
                "network": ("通信域", f"RS{i//2}"), "input": ("输入路径", node),
                "tail": ("尾部计算", node), "update": ("更新阶段", node),
                "missing": ("证据不足", "-"), "clock": ("证据不足", "-"),
                "mixed": ("多因或未知", "-"), "workload": ("负载不可比", "-"),
            }
            for case in CASES:
                with self.subTest(case=case, rank=i):
                    sample = [window(case, s, i)[::-1] for s in range(3, 6)]
                    self.assertEqual(diagnose(self.base, sample), expected[case])

    def test_reject_bad_windows(self):
        for key, value in (("step", 2), ("attempt", 2), ("rs", "other"),
                           ("node", "migrated"), ("join", 0), ("ready", None)):
            sample = [window("compute", s) for s in range(3, 6)]
            sample[0][0][key] = value
            self.assertEqual(diagnose(self.base, sample), ("证据不足", "-"))

    def test_transient(self):
        sample = [window("compute" if s == 3 else "normal", s) for s in range(3, 6)]
        self.assertEqual(diagnose(self.base, sample), ("证据不足", "-"))
