"""End-to-end local handoff with synthetic observations in the customer adapter schema."""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from modules.admin.src.handoff import Handoff
from modules.admin.src.profile_admin import ProfileAdmin
from modules.step_trace.src.isolation.fault_isolation import analyze_window
from modules.step_trace.src.investigation.investigations import Investigations
from modules.step_trace.tests.test_fault_isolation import replay_window
from modules.step_trace.tests.test_node_scope import binding, collective

NOW = 1767225616


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        clock = patch("time.time", return_value=NOW)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.db = self.root / "tasks.sqlite"
        self.journal = self.root / "audit.sqlite"
        self.window = replay_window()
        self.window["source"] = "customer_observed"
        for row in self.window["healthy"]:
            row["valid_tokens"] = 100
        self.window["identity"].update(cluster_id="a3-east", run_id="xing41", attempt_id="try-01")
        assets = {str(i): binding(i, host) for i, host in enumerate(("n-06", "n-17", "n-32"))}
        for asset in assets.values():
            asset["source"] = "customer_observed"
        self.window["topology"] = assets
        for row in self.window["steps"]:
            row["event_time"] = iso(NOW - (8 - int(row["step_id"])))
            row["rank_phases"] = [dict(assets[str(rank)], rank=rank, phase="compute", comparable=True,
                                       healthy_ms=50, duration_ms=80, wait_excluded=True) for rank in (1, 2)]
        target = self.window["steps"][-1]
        target["collectives"] = [collective()]
        target["resource_evidence"] = [dict(metric="npu_clock_hertz", phase="compute", relation="supports",
                                            healthy_median=1500000000, incident_value=900000000,
                                            asset=dict(node=a["node"], device=a["physical_npu"]))
                                       for a in (assets["1"], assets["2"])]
        self.workflow = Investigations(self.db, "training",
                                      lambda _: dict(status="available", report=analyze_window(self.window)))
        self.alert = dict(self.window["identity"], fingerprint="slow", status="firing", starts_at=iso(NOW - 2),
                          event_time=iso(NOW))
        self.task = self.workflow.submit_alert(self.alert)["task_id"]
        self.workflow.run_one()
        self.path = self.root / "input/a3-east/training/xing41.json"
        self.path.parent.mkdir(parents=True)
        self.snapshot = dict(task_id=self.task, identity=self.window["identity"].copy(), revision=1, check_attempt=1,
                             source="customer_observed", observed_at=iso(NOW), impact_verified=True,
                             checkpoint_id="ckpt-006", checkpoint_valid=True, spare_capacity=True,
                             spare_node_uids=["uid-n-51", "uid-n-52"], compatible_placement=True,
                             target_node_uids=["uid-n-17", "uid-n-32"], operator_approved=True,
                             approval_ref="CHG-008", rollback_ref="RB-006",
                             placements={r: {k: assets[r][k] for k in ("node_uid", "node", "physical_npu", "pod_uid")}
                                         for r in ("1", "2")})
        self.publish()
        self.service = Handoff(self.db, self.journal, self.root / "input", "training")
        self.admin = ProfileAdmin(self.root / "input", self.root / "registry", "training", handoff=self.service)
        self.confirm = dict(task_id=self.task, version=self.view()["version"], operator="sre1",
                            operation_id="OP-123", acknowledged=True)

    def publish(self, **changes):
        self.path.write_text(json.dumps(dict(self.snapshot, **changes)))

    def view(self):
        return self.admin.request("handoff-detail", {"task_id": self.task})

    def test_dual_node_and_waiter_with_server_checks(self):
        self.assertEqual(self.admin.request("handoff-list", {})["tasks"][0]["task_id"], self.task)
        view = self.view()
        self.assertTrue(view["can_confirm"], view["checks"])
        self.assertEqual(view["waiting_ranks"], [0])
        self.assertEqual(view["rolling"]["current_review_node_uids"], self.snapshot["target_node_uids"])
        self.assertEqual(view["nodes"][0]["support"][0]["supporting_steps"], [6, 7, 8])
        self.assertEqual(view["nodes"][0]["members"][0]["pod_uid"], "pod-n-17")
        self.assertFalse(view["eviction_authorized"])

    def test_missing_or_invalid_snapshot_cannot_be_overridden_by_client(self):
        self.path.write_text("bad")
        self.assertFalse(self.view()["can_confirm"])
        self.path.rename(self.path.with_suffix(".pending"))
        self.assertFalse(self.view()["checks"]["snapshot"])
        with self.assertRaises(FileExistsError):
            self.service.request("handoff-confirm", dict(self.confirm, **self.snapshot))
        self.assertFalse(self.view()["history"])

    def test_gate_failures(self):
        for changes in (dict(impact_verified=False), dict(spare_capacity="true"),
                        dict(checkpoint_valid=1), dict(checkpoint_id=""), dict(approval_ref=""),
                        dict(operator_approved=False), dict(rollback_ref=None), dict(compatible_placement=False),
                        dict(target_node_uids=["uid-n-17"]), dict(spare_node_uids=["a", "a"]),
                        dict(spare_node_uids=["uid-n-17", "other"]), dict(spare_node_uids=["a"]),
                        dict(task_id="0"*32), dict(revision=2), dict(check_attempt=2),
                        dict(source="synthetic"), dict(observed_at=iso(NOW + 1)),
                        dict(observed_at=iso(NOW - 1)), dict(identity=dict(self.snapshot["identity"], attempt_id="try-02"))):
            with self.subTest(changes=changes):
                self.publish(**changes)
                self.assertFalse(self.view()["can_confirm"])
                with self.assertRaises(FileExistsError):
                    self.service.request("handoff-confirm", self.confirm)

    def test_placement_changes_block_confirmation(self):
        for field in ("node_uid", "node", "physical_npu", "pod_uid"):
            placements = self.snapshot["placements"]
            self.publish(placements={**placements, "1": dict(placements["1"], **{field: "other"})})
            self.assertFalse(self.view()["checks"]["bindings"])
        self.publish(checkpoint_id="ckpt-007")
        self.assertTrue(self.view()["can_confirm"])
        with self.assertRaises(FileExistsError):
            self.service.request("handoff-confirm", self.confirm)

    def test_version_race_expiry_and_resolution(self):
        self.clock.return_value = NOW + 30
        self.assertFalse(self.view()["checks"]["fresh"])
        self.publish(observed_at=iso(NOW + 30))
        self.assertTrue(self.view()["can_confirm"])
        self.workflow.submit_alert(dict(self.alert, evidence_revision=2))
        self.assertFalse(self.view()["can_confirm"])
        self.workflow.run_one()
        self.assertFalse(self.view()["checks"]["version"])
        self.publish(observed_at=iso(NOW + 30), revision=2)
        self.assertTrue(self.view()["can_confirm"])
        with self.assertRaises(FileExistsError):
            self.service.request("handoff-confirm", self.confirm)
        self.workflow.submit_alert(dict(self.alert, status="resolved", ends_at=iso(NOW + 32)))
        self.assertFalse(self.view()["can_confirm"])

    def with_coverage_gap(self):
        gaps = [dict(role="worker", group_id=f"cp-{i}", comparable_ranks=0, expected_ranks=32)
                for i in range(28, 32)]
        self.window["steps"][-1]["rank_screening"] = dict(
            status="candidates", expected_ranks=1024, comparable_ranks=896,
            incomplete_group_count=len(gaps), incomplete_groups=gaps)
        self.workflow.submit_alert(dict(self.alert, evidence_revision=1))
        self.workflow.run_one()
        self.publish(revision=2)
        return self.view()

    def test_coverage_gap_retains_local_nodes_but_blocks_confirmation(self):
        view = self.with_coverage_gap()
        self.assertEqual(view["rolling"]["current_review_node_uids"], self.snapshot["target_node_uids"])
        self.assertEqual(view["coverage"]["incomplete_group_count"], 4)
        self.assertEqual(view["coverage"]["incomplete_groups"][-1]["group_id"], "cp-31")
        self.assertEqual(view["scope_status"], "partial")
        self.assertFalse(view["checks"]["complete"])
        self.assertFalse(view["can_confirm"])
        with self.assertRaises(FileExistsError):
            self.service.request("handoff-confirm", dict(self.confirm, version=view["version"]))

    def test_partial_and_simulated_have_no_handoff(self):
        self.window["steps"][-1]["resource_evidence"].pop()
        self.workflow.submit_alert(dict(self.alert, evidence_revision=1))
        self.workflow.run_one()
        self.publish(revision=2)
        self.assertEqual(self.view()["scope_status"], "partial")
        self.assertFalse(self.view()["checks"]["complete"])
        self.window["source"] = "synthetic"
        self.workflow.submit_alert(dict(self.alert, evidence_revision=2))
        self.workflow.run_one()
        self.assertFalse(self.view()["checks"]["production"])

    def test_duplicate_confirmation_and_receipt_after_expiry(self):
        before = self.db.read_bytes()
        with ThreadPoolExecutor(3) as pool:
            replies = list(pool.map(lambda _: self.service.request("handoff-confirm", self.confirm), range(3)))
        self.assertEqual(sorted(r["status"] for r in replies), ["already_recorded", "already_recorded", "recorded"])
        self.assertFalse(self.view()["can_confirm"])
        with self.assertRaises(FileExistsError):
            self.service.request("handoff-confirm", dict(self.confirm, operation_id="OP-999"))
        self.clock.return_value = NOW + 121
        receipt = dict(task_id=self.task, operator="sre2", operation_id="OP-123", outcome="executed",
                       actual_node_uids=["uid-n-17"], receipt_ref="scheduler-321")
        with self.assertRaises(ValueError):
            self.service.request("handoff-receipt", receipt)
        with self.assertRaises(ValueError):
            self.service.request("handoff-receipt", dict(receipt, outcome="failed", actual_node_uids=["unknown"]))
        receipt["outcome"] = "failed"
        self.assertEqual(self.service.request("handoff-receipt", receipt)["status"], "recorded")
        self.assertEqual(self.service.request("handoff-receipt", receipt)["status"], "already_recorded")
        with self.assertRaises(FileExistsError):
            self.service.request("handoff-receipt", dict(receipt, receipt_ref="different"))
        resumed = Handoff(self.db, self.journal, self.root / "input", "training")
        history = resumed.request("handoff-detail", {"task_id": self.task})["history"]
        self.assertEqual([r["kind"] for r in history], ["confirmed", "receipt"])
        self.assertEqual(history[1]["actual_node_uids"], ["uid-n-17"])
        self.assertEqual(self.db.read_bytes(), before)

    def test_isolation_and_invalid_confirm(self):
        other = Handoff(self.db, self.journal, self.root / "input", "other")
        self.assertEqual(other.request("handoff-list", {}), {"tasks": []})
        with self.assertRaises(FileNotFoundError):
            other.request("handoff-detail", {"task_id": self.task})
        for bad in ({"operator": ""}, {"acknowledged": "true"}, {"operation_id": ""}):
            with self.assertRaises(ValueError):
                self.service.request("handoff-confirm", dict(self.confirm, **bad))
        with self.assertRaises(ValueError):
            self.service.request("handoff-receipt", dict(self.confirm, outcome="cancelled",
                                                        receipt_ref="R-1", actual_node_uids=[]))
