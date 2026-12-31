import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.step_trace.src.isolation.fault_isolation import analyze_window
from modules.assistant.src.tools import ToolError, Tools


def replay_window():
    step = {"stage": "train", "tokens": 100, "config": "v1"}
    return {
        "identity": {"cluster_id": "demo", "namespace": "training", "run_id": "run",
                     "attempt_id": "attempt", "step_id": "8"},
        "source": "synthetic",
        "healthy": [dict(step, step_id=str(i), duration_ms=100) for i in range(1,6)],
        "steps": [dict(step, step_id=str(index), duration_ms=140) for index in (6, 7, 8)],
        "topology": {"0": {"node": "a", "physical_npu": "a0", "verified_paths": ["fabric-a"]},
                     "1": {"node": "b", "physical_npu": "b0", "verified_paths": ["fabric-a"]}},
    }


class FaultIsolationTests(unittest.TestCase):
    def setUp(self):
        self.window = replay_window()
        self.collective = {
            "group_id": "dp", "sequence_id": "8:0", "members": [0, 1], "ready_ms": {"0": 50, "1": 80},
            "clock_error_ms": 1, "clock_alignment_ref": "fixture", "healthy_arrival_skew_ms": 5,
            "transfer_ms": 20, "healthy_transfer_ms": 20, "same_operation_and_bytes": True,
        }
        self.window["steps"][-1]["collectives"] = [self.collective]

    def test_late_rank_and_its_waiting_peer(self):
        result = analyze_window(self.window)
        self.assertEqual(result["baseline"]["first_slow_step"], "6")
        self.assertEqual(result["baseline"]["extra_ms"], 40)
        self.assertEqual(result["diagnosis"]["collectives"][0]["potentially_waiting_ranks"], [0])
        self.assertEqual(result["diagnosis"]["candidates"][0]["physical_npu"], "b0")
        self.assertEqual(result["recovery"]["status"], "manual_review")
        self.assertFalse(result["recovery"]["executed"])

    def test_communication_slow_or_unknown_with_missing_clock(self):
        self.collective.update(ready_ms={"0": 50, "1": 51}, transfer_ms=35)
        result = analyze_window(self.window)
        self.assertEqual(result["diagnosis"]["candidates"][0]["verified_shared_paths"], ["fabric-a"])
        self.collective["clock_error_ms"] = None
        self.assertEqual(analyze_window(self.window)["diagnosis"]["status"], "insufficient_evidence")
        self.assertIsNone(analyze_window(self.window)["diagnosis"]["recovery_gain_estimate"])

    def test_customer_path_requires_evidence_for_the_same_collective(self):
        self.window["source"] = "customer_observed"
        self.collective.update(ready_ms={"0": 50, "1": 51}, transfer_ms=35)

        def paths():
            diagnosis = analyze_window(self.window)["diagnosis"]
            self.assertEqual(diagnosis["collectives"][0]["status"], "communication_slow")
            return diagnosis["candidates"][0]["verified_shared_paths"]

        self.assertEqual(paths(), [])
        self.collective.update(verified_paths=["fabric-a"])
        self.assertEqual(paths(), [])
        self.collective.update(verified_paths=["fabric-b"], path_evidence_ref="telemetry/8:0")
        self.assertEqual(paths(), [])
        self.collective["verified_paths"] = ["fabric-a"]
        self.assertEqual(paths(), ["fabric-a"])

    def test_workload_checkpoint_and_missing_samples_do_not_confirm(self):
        row = self.window["steps"][1]
        row["tokens"] = 200
        self.assertEqual(analyze_window(self.window)["baseline"]["status"], "pending")
        row.update(tokens=100, stage="checkpoint")
        self.assertEqual(analyze_window(self.window)["baseline"]["status"], "pending")
        row.update(stage="train", duration_ms=None)
        self.assertEqual(analyze_window(self.window)["baseline"]["status"], "pending")

    def test_verified_graph_estimates_gain_and_rejects_bad_fit(self):
        graph = {"verified_dependencies": True, "activities": [
            {"id": "a", "after": [], "duration_ms": 90},
            {"id": "b", "after": [], "duration_ms": 120, "healthy_ms": 80, "resource": "node:b"},
            {"id": "sync", "after": ["a", "b"], "duration_ms": 20},
        ]}
        self.window["steps"][-1]["execution_graph"] = graph
        estimate = analyze_window(self.window)["diagnosis"]["recovery_gain_estimate"]
        self.assertEqual(estimate["scenarios"][0]["model_saved_ms"], 30)
        graph["activities"][2]["duration_ms"] = 50
        result = analyze_window(self.window)["diagnosis"]
        self.assertEqual(result["critical_path_attribution"], "unreliable_model_fit")
        self.assertIsNone(result["recovery_gain_estimate"])

    def test_recovery_requires_gates_and_comparable_samples(self):
        self.window["recovery"] = dict(checkpoint_valid=True, spare_capacity=True, compatible_placement=True,
                                       operator_approved=True, verified_recovery_step_ms=105,
                                       same_workload_verified=True)
        result = analyze_window(self.window)["recovery"]
        self.assertEqual(result["status"], "eligible_for_operator_review")
        self.assertAlmostEqual(result["observed_recovery_fraction"], .875)
        self.assertFalse(result["executed"])

    def test_registered_window_tool_is_namespace_scoped(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            file = root / "demo/training/run/attempt/8.json"
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps(self.window))
            tools = Tools(root / "tasks.db", None, "training")
            with patch.dict(os.environ, {"SRE_FAULT_WINDOW_ROOT": name}):
                self.assertEqual(tools.call("analyze_fault_window", self.window["identity"])["status"], "available")
                with self.assertRaises(ToolError) as err:
                    tools.call("analyze_fault_window", dict(self.window["identity"], namespace="another"))
                self.assertEqual(err.exception.status, 403)
                file.write_text('{"identity": {}}')
                self.assertEqual(tools.call("analyze_fault_window", self.window["identity"])["status"],
                                 "invalid_artifact")
