import json
import unittest
from copy import deepcopy
from pathlib import Path

from modules.step_trace.lab.xing.xing_domains import compare
from modules.step_trace.lab.xing.xing_workload_demo import example


class WorkloadTest(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((Path(__file__).parents[1] / "fixtures/xing/config.json").read_text())
        self.data = example(self.config, "both")
        self.w = self.data["batch"]["windows"][0]
        self.rows = [s["rows"][1] for s in self.w["steps"]]

    def run_case(self, data=None):
        result = compare(**(data or self.data))["workload"]
        domain, = result["domains"]
        analysis, = [r for r in domain["rank_analysis"] if r["rank"] == 138]
        return domain, analysis, result["physical_review"]

    def test_split_and_provenance(self):
        original = deepcopy(self.data)
        d, r, physical = self.run_case()
        self.assertEqual(self.data, original)
        self.assertEqual(d["pattern"], "device_pattern")
        self.assertEqual(r["interpretation"], "load_and_residual")
        for p in r["points"]:
            self.assertEqual((p["expected_ms"], p["observed_delta_ms"]), (90, 50))
            self.assertEqual((p["load_delta_ms"], p["residual_ms"]), (30, 20))
        self.assertEqual(physical[0]["status"], "repeated_association")
        self.assertEqual(physical[0]["signals"][0]["healthy_samples"], 5)
        self.assertEqual(d["affected"][0]["phase_delta_ms"], [20,20])

    def test_scenarios(self):
        for case, effect, pattern in [
                ("load", "load_shift", "no_repeated_shift"),
                ("residual", "residual", "device_pattern"),
                ("wait", "upstream_wait", "insufficient_controls"),
                ("unseen", "insufficient_history", "insufficient_controls"),
                ("no_telemetry", "load_and_residual", "device_pattern")]:
            with self.subTest(case):
                d, r, physical = self.run_case(example(self.config, case))
                self.assertEqual((r["interpretation"], d["pattern"]), (effect, pattern))
                if case == "no_telemetry":
                    self.assertEqual(physical[0]["status"], "phase_only")
                if case in ("load", "wait", "unseen"):
                    self.assertFalse(physical)

    def test_each_step_uses_own_load(self):
        self.rows[-1].update(expert_tokens=128, compute_ms=80, progress_ms=100)
        d, r, _ = self.run_case()
        self.assertEqual([p["expected_ms"] for p in r["points"]], [90,60])
        self.assertEqual(d["affected"][0]["phase_delta_ms"], [20,20])

    def test_not_an_outlier_under_noise(self):
        for row, extra in zip(self.rows[5:10], [-8,-4,0,4,8]):
            row["compute_ms"] += extra
        d, r, physical = self.run_case()
        self.assertGreater(r["points"][0]["threshold_ms"], 20)
        self.assertEqual(d["pattern"], "insufficient_controls")
        self.assertFalse(physical)

    def test_stale_binding_retains_rank_only(self):
        self.data["config"]["bindings"].pop("138")
        d, r, physical = self.run_case()
        self.assertEqual(r["interpretation"], "load_and_residual")
        self.assertEqual(d["pattern"], "insufficient_controls")
        self.assertFalse(physical)

    def test_context(self):
        for field, value, reason in [
                ("expert_layout", "other", "unverified_layout"),
                ("recompute", "on", "context_changed"),
                ("muon_owner", "owner", "context_changed"),
                ("dsa_bucket", "new", "context_changed"),
                ("expert_tokens", 0, "invalid_tokens"),
                ("compute_ms", None, "missing_phase")]:
            with self.subTest(field):
                data = deepcopy(self.data)
                data["batch"]["windows"][0]["steps"][-1]["rows"][1][field] = value
                d, r, signals = self.run_case(data)
                self.assertEqual(r["interpretation"], reason)
                self.assertEqual(d["pattern"], "insufficient_controls")
                self.assertFalse(signals)

    def test_no_global_token_count(self):
        self.w["expert_tokens_scope"] = "global"
        self.assertEqual(self.run_case()[1]["interpretation"], "unverified_scope")

    def test_tie_and_insufficient_baseline(self):
        self.data["config"]["workload"] = {}
        self.assertEqual(self.run_case()[1]["interpretation"], "residual_without_reference")
        self.data["config"]["workload"]["min_history"] = 6
        self.assertEqual(self.run_case()[1]["interpretation"], "insufficient_history")

    def test_strict_default(self):
        del self.data["config"]["workload"]
        result = compare(**self.data)
        self.assertNotIn("workload", result)
        self.assertEqual(result["domains"][0]["pattern"], "insufficient_controls")

    def test_partial_history(self):
        self.w["steps"][1]["rows"].pop()
        result = compare(**self.data)["workload"]
        self.assertIn("incomplete_or_changed_work", result["domains"][0]["excluded"])
        self.assertFalse(result["physical_review"])

    def test_no_cross_load_device_baseline(self):
        samples = self.data["telemetry"]["samples"]
        for s in samples[:5]:
            s["value"] = 2000
        for s in samples[5:10]:
            s["value"] = 700
        self.assertEqual(self.run_case()[2][0]["status"], "phase_only")

    def test_ep_concentration_requires_membership(self):
        from modules.step_trace.lab.xing.xing_topology import build
        cfg = self.data["config"]
        cfg["ep"] = 2
        cfg["runtime_groups"]["ep"] = build(cfg)["views"]["shard"]["members"]
        for w in self.data["batch"]["windows"]:
            w["axis"] = "ep"
        item = compare(**self.data)["workload"]["ep_distribution"][0]
        self.assertAlmostEqual(item["points"][-1]["max_over_mean"], 4/3)
        self.assertEqual(item["points"][-1]["peak_ranks"], [138])
        self.w["steps"][-1]["rows"].pop()
        self.assertEqual(compare(**self.data)["workload"]["ep_distribution"][0]["status"],
                         "incomplete_counts")

    def test_no_inferred_routing_from_shard(self):
        self.assertEqual(compare(**self.data)["workload"]["ep_distribution"], [])
