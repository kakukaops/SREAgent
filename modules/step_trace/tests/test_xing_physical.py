import json
import unittest
from pathlib import Path

from modules.step_trace.lab.xing.xing_physical import fixture, inspect


class PhysicalTest(unittest.TestCase):
    def setUp(self):
        self.data = fixture(json.loads((Path(__file__).parents[1] / "fixtures/xing/config.json").read_text()))
        self.b = self.data["config"]["bindings"]["138"]
        self.samples = self.data["telemetry"]["samples"]

    def report(self):
        item, = inspect(**self.data)["physical_review"]
        return item

    def test_unique(self):
        item = self.report()
        self.assertEqual(item["rank"], 138)
        self.assertEqual(item["status"], "repeated_association")
        self.assertEqual(item["independent_samples"], {"npu_clock_hertz": 2})
        self.samples.pop()
        self.assertEqual(self.report()["status"], "single_sample")

    def test_invalid_binding(self):
        self.b["valid_to"] = "2023-11-14T22:13:27Z"
        self.assertEqual(self.report()["status"], "binding_unknown")
        self.b["valid_to"] = None
        self.b["node"] = "other"
        self.assertEqual(self.report()["status"], "binding_unknown")

    def test_ambiguity(self):
        self.data["config"]["bindings"]["139"] = dict(self.b, physical_npu="other")
        self.assertFalse(self.report()["signals"])

    def test_conflict(self):
        self.samples[-1]["value"] = 1400
        self.assertEqual(self.report()["status"], "conflicting")

    def test_host_context(self):
        for i,s in enumerate(self.samples):
            s.update(metric="node_pressure_cpu_waiting_seconds_total", value=max(0,i-4)*0.3)
        item = self.report()
        self.assertEqual(item["status"], "phase_only")
        self.assertEqual(item["signals"][0]["relation"], "supports")

    def test_port(self):
        for s in self.data["batch"]["windows"][4]["steps"]:
            p = s["rows"][1]
            p["comm_ms"] = p["compute_ms"]
            p["compute_ms"] = 60
        self.b.update(switch="sw", switch_uid="sw1", port="p1")
        for i,s in enumerate(self.samples):
            s.update(metric="sre_a3_switch_interface_rx_discards_total",
                     labels={"switch_uid":"sw1", "port":"p1"}, value=max(0,i-4)*10)
        self.assertFalse(self.report()["signals"])
        self.b["physical_links"] = [dict(left=dict(device="demo-npu138", port="a", node_uid="demo-host17"),
                                          right=dict(device="sw", port="p1", device_uid="sw1"),
                                          link_id="demo-npu138:a|sw:p1", source="customer_observed",
                                          source_ref="test-only", segment="roce_access")]
        self.assertEqual(self.report()["signals"][0]["inventory_link"], "demo-npu138:a|sw:p1")
