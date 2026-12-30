import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from modules.step_trace.src.isolation.fault_isolation import read_fault_window
from modules.step_trace.src.investigation.investigations import Investigations, nightingale_alert
from modules.simulation.src.generate_fault_telemetry import CASES, generate


class InvestigationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "tasks.sqlite3"
        self.identity = dict(cluster_id="synthetic-a3", namespace="training", run_id="network-slow",
                             attempt_id="attempt-1", step_id="8")
        self.alert = dict(self.identity, fingerprint="slow-step", status="firing",
                          starts_at="2026-01-01T00:00:16Z")

    def test_concurrent_duplicate_and_recovery_link_survive_restart(self):
        workflow = Investigations(self.database, "training", lambda _: {"status": "not_found"})
        with ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(workflow.submit_alert, [self.alert] * 4))
        self.assertEqual(sum(not row["duplicate"] for row in replies), 1)
        task_id = replies[0]["task_id"]
        self.assertEqual({row["task_id"] for row in replies}, {task_id})
        resumed = Investigations(self.database, "training", workflow.analyze)
        self.assertTrue(resumed.run_one())
        self.assertEqual(resumed.get(task_id)["result"]["state"], "evidence_gap")
        resolution = dict(self.alert, status="resolved", ends_at="2026-01-01T00:00:25Z")
        self.assertEqual(resumed.submit_alert(resolution)["task_id"], task_id)
        self.assertTrue(resumed.submit_alert(resolution)["duplicate"])
        self.assertEqual(resumed.get(task_id)["resolved_at"], "2026-01-01T00:00:25+00:00")
        self.assertEqual(len(resumed.recent()["tasks"]), 1)

    def test_two_distinct_tasks_run_concurrently_and_retry_is_bounded(self):
        barrier = Barrier(2, timeout=5)

        def diagnose(_):
            barrier.wait()
            return {"status": "not_found"}

        workflow = Investigations(self.database, "training", diagnose)
        with patch("modules.step_trace.src.investigation.investigations.time.time", return_value=100) as clock:
            for fingerprint in ("one", "two"):
                workflow.submit_alert(dict(self.alert, fingerprint=fingerprint))
            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(list(pool.map(lambda _: workflow.run_one(), range(2))), [True, True])
            self.assertTrue(all(row["state"] == "evidence_gap" for row in workflow.recent()["tasks"]))
            task = workflow.submit_alert(dict(self.alert, fingerprint="retry"))
            workflow.analyze = lambda _: {"status": "backend_unavailable"}
            self.assertTrue(workflow.run_one())
            self.assertFalse(workflow.run_one())
            clock.return_value = 102
            self.assertTrue(workflow.run_one())
            clock.return_value = 106
            self.assertTrue(workflow.run_one())
            result = workflow.get(task["task_id"])
            self.assertEqual((result["status"], result["attempts"]), ("failed", 3))
            self.assertEqual(result["result"]["state"], "check_failed")

    def test_native_resolution_queues_distinct_post_alert_verification(self):
        payload = {"hash": "native-nightingale", "first_trigger_time": 1767225616,
                   "trigger_time": 1767225617, "is_recovered": False,
                   "tags_map": {key: val for key, val in self.identity.items() if key != "step_id"},
                   "annotations": {"sre_step_id": "8"}}
        examined = []

        def diagnose(args):
            examined.append(args)
            return {"status": "not_found"}

        workflow = Investigations(self.database, "training", diagnose)
        first = workflow.submit_alert(nightingale_alert(payload))
        resolved = dict(payload, is_recovered=True, recover_time=1767225630, annotations={})
        followup = workflow.submit_alert(nightingale_alert(resolved))
        self.assertEqual(first["task_id"], followup["task_id"])
        self.assertEqual(followup["recovery_task_id"],
                         workflow.submit_alert(nightingale_alert(resolved))["recovery_task_id"])
        self.assertTrue(workflow.run_one())
        self.assertTrue(workflow.run_one())
        self.assertFalse(workflow.run_one())
        self.assertEqual([row["event_time"] for row in examined],
                         ["2026-01-01T00:00:17+00:00", "2026-01-01T00:00:30+00:00"])

    def test_manifest_patrol_and_read_only_recovery_simulation(self):
        dataset = self.root / "dataset"
        generate(dataset, CASES, 42)
        registry = dataset / "input/fault-windows"

        def diagnose(identity):
            return read_fault_window(registry, "training", identity)

        workflow = Investigations(self.database, "training", diagnose)
        manifest = dataset / "manifest.json"
        tasks = workflow.patrol(manifest, 300, 600)
        self.assertEqual(len(tasks), len(CASES))
        self.assertTrue(all(row["duplicate"] for row in workflow.patrol(manifest, 300, 601)))
        while workflow.run_one():
            pass
        by_case = {record["request"]["run_id"]: record["task_id"] for record in workflow.recent()["tasks"]}
        for case, state in (("healthy", "normal"), ("network-slow", "anomalous"),
                            ("collection-gap", "evidence_gap"), ("checkpoint", "excluded_stage")):
            self.assertEqual(workflow.get(by_case[case])["result"]["state"], state)
        recovered = workflow.get(by_case["rescheduled"])["result"]["recovery_review"]
        self.assertEqual(recovered["state"], "single_step_improvement")
        self.assertFalse(recovered["stable_verified"])
        self.assertFalse(recovered["executed"])
        denied = workflow.get(by_case["rescheduled-unverified"])["result"]["recovery_review"]
        self.assertEqual(denied["state"], "manual_review")
        window = registry / "synthetic-a3/training/rescheduled/attempt-1/8.json"
        artifact = json.loads(window.read_text())
        artifact["recovery"]["verified_recovery_step_ms"] = 130
        window.write_text(json.dumps(artifact))
        retry = workflow.submit_alert(dict(self.alert, run_id="rescheduled"))
        self.assertTrue(workflow.run_one())
        review = workflow.get(retry["task_id"])["result"]["recovery_review"]
        self.assertEqual(review["state"], "single_step_below_target")
        self.assertFalse(review["stable_verified"])
        self.assertFalse(review["executed"])
