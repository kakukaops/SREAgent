import json
import unittest
from pathlib import Path

from modules.step_trace.lab.xing.xing_domain_demo import scenario
from modules.step_trace.lab.xing.xing_domains import compare


class DomainTest(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((Path(__file__).parents[1] / "fixtures/xing/config.json").read_text())
        self.data = scenario(self.config, "device")
        self.windows = self.data["batch"]["windows"]
        self.bindings = self.data["config"]["bindings"]

    def domain(self):
        domain, = compare(**self.data)["domains"]
        return domain

    def test_device_with_controls(self):
        result = compare(**self.data)
        d, = result["domains"]
        self.assertEqual(d["pattern"], "device_pattern")
        self.assertEqual((d["sampled"], d["comparable"], d["world_size"]), (12, 12, 1024))
        self.assertEqual(d["affected"][0]["rank"], 138)
        self.assertEqual(next(h for h in d["hosts"] if h["affected"])["control_ranks"], [139])
        self.assertEqual(result["physical_review"][0]["status"], "repeated_association")

    def test_multiple_hosts(self):
        for name, expected, count in [("host","host_pattern",2), ("superpod","superpod_pattern",4),
                                      ("common","shared_across_sample",12), ("mixed","mixed",2)]:
            with self.subTest(name=name):
                result = compare(**scenario(self.config, name))
                d, = result["domains"]
                self.assertEqual((d["pattern"], len(d["affected"])), (expected, count))
                if name == "common":
                    self.assertFalse(result["paths"])
                    self.assertTrue(result["common_shift"])

    def test_no_attribution(self):
        for name, reason in [("wait", "upstream_wait"), ("missing", "invalid_binding")]:
            d, = compare(**scenario(self.config, name))["domains"]
            self.assertEqual(d["pattern"], "insufficient_controls")
            self.assertIn(reason, d["excluded"])

    def test_work_mismatch(self):
        for step in self.windows[-1]["steps"]:
            step["rows"][0]["expert_tokens"] *= 2
        self.assertIn("different_workloads", self.domain()["excluded"])

    def test_duplicate_device(self):
        self.bindings["139"]["physical_npu"] = self.bindings["138"]["physical_npu"]
        self.assertIn("ambiguous_location", self.domain()["excluded"])

    def test_stale_epoch(self):
        self.bindings["138"]["valid_to"] = "2023-11-14T22:13:27Z"
        self.assertIn("invalid_binding", self.domain()["excluded"])

    def test_too_few_hosts(self):
        for w in self.windows[2:]:
            w["scope"]["layer"] += 1
        domains = compare(**self.data)["domains"]
        self.assertEqual(len(domains), 2)
        self.assertEqual(domains[0]["pattern"], "insufficient_controls")
        self.assertEqual(domains[1]["pattern"], "no_repeated_shift")

    def test_one_step(self):
        self.windows[0]["steps"][-1]["rows"][1].update(compute_ms=60, progress_ms=80)
        self.assertIn("inconsistent", self.domain()["excluded"])

    def test_small_gap(self):
        for step in self.windows[0]["steps"][-2:]:
            step["rows"][0].update(compute_ms=64, progress_ms=84)
            step["rows"][1].update(compute_ms=66, progress_ms=86)
        self.assertIn("weak_separation", self.domain()["excluded"])

    def test_policy(self):
        self.data["config"]["domains"] = dict(min_devices=3)
        self.assertEqual(self.domain()["pattern"], "insufficient_controls")
        self.data["config"]["domains"]["min_devices"] = 1
        with self.assertRaises(ValueError):
            self.domain()

    def test_no_scale_assumption(self):
        self.config["world_size"] = 8192
        self.config["dimensions"]["replica"] = 32
        result = compare(**scenario(self.config, "host"))
        self.assertEqual(result["domains"][0]["world_size"], 8192)
        self.assertEqual(result["domains"][0]["pattern"], "host_pattern")
