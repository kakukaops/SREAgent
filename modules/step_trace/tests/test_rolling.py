"""Synthetic time, SQLite restart and competing workers for rolling Step alerts."""
import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from modules.step_trace.src.investigation import investigations as jobs
from modules.step_trace.src.investigation.investigations import Investigations, nightingale_alert


def observation(*nodes, state="confirmed", scope="review"):
    return {"status": "available", "report": {
        "baseline": {"status": state}, "recovery": {"status": "collect_evidence"},
        "diagnosis": {"node_scope": {"status": scope, "review_node_uids": list(nodes),
                                     "eviction_authorized": False}}}}


class RollingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "jobs.sqlite"
        clock = patch.object(jobs.time, "time", return_value=100)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.base = dict(cluster_id="a3", namespace="training", run_id="job", attempt_id="try-1",
                         step_id="8", status="firing", fingerprint="slow", starts_at="2026-01-01T00:00:00Z",
                         event_time="2026-01-01T00:00:08Z")
        self.calls = []
        self.answer = observation("A")
        self.queue = Investigations(self.db, "training", self.analyze)

    def analyze(self, args):
        self.calls.append(args)
        return self.answer

    def submit(self, **changes):
        reply = self.queue.submit_alert(dict(self.base, **changes))
        self.task = reply["task_id"]
        return reply

    def current(self):
        return self.queue.get(self.task)

    def test_late_data_retry_same_cutoff_after_restart(self):
        self.answer = {"status": "not_found"}
        self.submit()
        self.assertTrue(self.queue.run_one())
        self.assertEqual(self.current()["status"], "queued")
        self.assertTrue(self.submit()["duplicate"])
        self.assertFalse(self.queue.run_one())
        self.clock.return_value = 102
        self.queue = Investigations(self.db, "training", self.analyze)
        self.answer = observation("A")
        self.assertTrue(self.queue.run_one())
        row = self.current()
        self.assertEqual(self.calls[0], self.calls[1])
        self.assertEqual((row["revision"], row["attempts"]), (1, 2))
        self.assertEqual(row["rolling"]["current_review_node_uids"], ["A"])
        self.assertEqual(self.queue.recent()["tasks"][0]["revision"], 1)

    def test_forward_event_replaces_scope_without_merging_old_nodes(self):
        first = self.submit()
        self.queue.run_one()
        self.answer = observation("B", "C")
        changed = self.submit(step_id="9", event_time="2026-01-01T00:00:09Z")
        self.assertEqual(first["task_id"], changed["task_id"])
        row = self.current()
        self.assertNotIn("result", row)
        self.assertEqual(row["rolling"]["current_review_node_uids"], [])
        self.assertEqual(row["rolling"]["last_observation"]["review_node_uids"], ["A"])
        self.assertTrue(self.queue.run_one())
        row = self.current()
        self.assertEqual((row["revision"], row["attempts"]), (2, 1))
        last = row["rolling"]["last_observation"]
        self.assertEqual(last["added"], ["B", "C"])
        self.assertEqual(last["removed"], ["A"])
        self.assertEqual(row["rolling"]["current_review_node_uids"], ["B", "C"])
        for step, second in (("8", 15), ("9", 9), ("10", 8)):
            self.assertTrue(self.submit(step_id=step, event_time=f"2026-01-01T00:00:{second:02}Z")["duplicate"])
        self.assertFalse(self.queue.run_one())
        self.assertEqual(self.current()["revision"], 2)

    def test_pending_partial_and_same_step_revision(self):
        self.answer = observation(state="pending")
        self.submit()
        self.queue.run_one()
        self.assertEqual(self.current()["status"], "queued")
        self.answer = observation("A", scope="partial")
        self.clock.return_value = 102
        self.queue.run_one()
        self.assertEqual(self.current()["rolling"]["current_review_node_uids"], ["A"])
        self.assertFalse(self.submit(event_time="2026-01-01T00:00:10Z")["duplicate"])
        self.answer = observation("B")
        self.queue.run_one()
        self.assertFalse(self.submit(event_time="2026-01-01T00:00:10Z", evidence_revision=1)["duplicate"])
        self.answer = observation(state="normal")
        self.queue.run_one()
        self.assertEqual(self.current()["rolling"]["last_observation"]["removed"], ["B"])
        self.assertTrue(self.submit(event_time="2026-01-01T00:00:10Z", evidence_revision=1)["duplicate"])
        self.assertEqual(self.current()["revision"], 3)

    def test_slow_old_worker_cannot_overwrite_new_step(self):
        started, finish = Event(), Event()

        def slow(args):
            if args["step_id"] == "8":
                started.set()
                finish.wait(4)
                return observation("old")
            return observation("new")

        self.queue.analyze = slow
        self.submit()
        with ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.queue.run_one)
            try:
                self.assertTrue(started.wait(2))
                self.submit(step_id="9", event_time="2026-01-01T00:00:09Z")
                self.assertTrue(self.queue.run_one())
            finally:
                finish.set()
            self.assertTrue(worker.result())
        row = self.current()
        self.assertEqual(row["rolling"]["current_review_node_uids"], ["new"])
        self.assertEqual(row["rolling"]["checks"], 2)

    def test_timeout_survives_revisions_and_restart(self):
        self.queue = Investigations(self.db, "training", self.analyze, budget_seconds=5)
        self.submit()
        self.queue.run_one()
        self.clock.return_value = 104
        self.submit(step_id="9", event_time="2026-01-01T00:00:09Z")
        self.queue = Investigations(self.db, "training", self.analyze, budget_seconds=60)
        self.clock.return_value = 105
        self.assertEqual(self.current()["status"], "timed_out")
        self.assertFalse(self.queue.run_one())
        self.assertEqual(self.submit(step_id="10", event_time="2026-01-01T00:00:10Z")["status"], "timed_out")
        row = self.current()
        self.assertEqual(row["rolling"]["current_review_node_uids"], [])
        self.assertEqual(row["rolling"]["last_observation"]["step_id"], "8")
        self.assertEqual(row["rolling"]["deadline_at"], 105)
        self.assertEqual(len(self.calls), 1)

    def test_expired_worker_cannot_publish(self):
        def slow(_):
            self.clock.return_value = 161
            return observation("late")

        self.queue.analyze = slow
        self.submit()
        self.queue.run_one()
        self.assertEqual(self.current()["status"], "timed_out")
        self.assertNotIn("result", self.current())
        self.assertEqual(self.current()["rolling"]["current_review_node_uids"], [])

    def test_resolution_cancels_retry_and_blocks_reopening(self):
        self.answer = {"status": "not_found"}
        self.submit()
        self.queue.run_one()
        reply = self.submit(status="resolved", ends_at="2026-01-01T00:00:15Z")
        self.assertTrue(self.submit(event_time="2026-01-01T00:00:16Z")["duplicate"])
        self.clock.return_value = 110
        self.assertTrue(self.queue.run_one())
        self.assertFalse(self.queue.run_one())
        self.assertEqual(self.current()["rolling"]["validity"], "resolved")
        self.assertEqual(self.queue.get(reply["recovery_task_id"])["attempts"], 1)

    def test_saturated_queue_invalidates_old_review_then_accepts_resend(self):
        with patch.object(jobs, "QUEUE_LIMIT", 1):
            original = self.submit()["task_id"]
            self.queue.run_one()
            self.submit(fingerprint="other")
            later = dict(self.base, step_id="9", event_time="2026-01-01T00:00:09Z")
            self.assertEqual(self.queue.submit_alert(later)["status"], "queue_full")
            self.assertEqual(self.queue.get(original)["rolling"]["current_review_node_uids"], [])
            self.queue.run_one()
            self.assertEqual(self.queue.submit_alert(later)["status"], "queued")
            self.queue.run_one()
            self.assertEqual(self.queue.get(original)["request"]["step_id"], "9")

    def test_attempts_are_bounded_and_no_retry_past_deadline(self):
        self.answer = {"status": "not_found"}
        self.submit()
        for now in (100, 102, 106):
            self.clock.return_value = now
            self.assertTrue(self.queue.run_one())
        self.clock.return_value = 116
        self.assertFalse(self.queue.run_one())
        self.assertEqual(self.current()["rolling"]["stop_reason"], "retry_limit")
        self.assertEqual(self.current()["result"]["state"], "evidence_gap")

    def test_nightingale_revision_and_invalid_inputs(self):
        payload = dict(hash="slow", is_recovered=False, first_trigger_time=1767225600, trigger_time=1767225608,
                       tags_map=self.base, annotations=dict(sre_step_id="8", sre_evidence_revision="2"))
        self.assertEqual(nightingale_alert(payload)["evidence_revision"], 2)
        for value in (-1, True, "bad"):
            with self.assertRaises(ValueError):
                self.submit(evidence_revision=value)
        with self.assertRaises(ValueError):
            self.submit(event_time="2026-01-01T00:00:08")
        with self.assertRaises(ValueError):
            Investigations(self.db, "training", self.analyze, budget_seconds=0)

    def test_old_database_preserves_identity_and_original_deadline(self):
        old = self.db.parent / "old.sqlite"
        args = jobs.profile_identity(self.base)
        args["event_time"] = self.base["event_time"]
        key = ("a3", "training", "job", "try-1", "slow", 1767225600.0)
        task_id = self.queue.task_id("alert", key)
        with sqlite3.connect(old) as db:
            db.execute("""CREATE TABLE fault_investigations (
                id TEXT PRIMARY KEY, origin TEXT NOT NULL, namespace TEXT NOT NULL, request TEXT NOT NULL,
                status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL, updated_at REAL NOT NULL, available_at REAL NOT NULL,
                resolved_at TEXT, result TEXT)""")
            db.execute("""INSERT INTO fault_investigations VALUES
                       (?, 'alert', 'training', ?, 'completed', 1, 95, 95, 95, NULL, ?)""",
                       (task_id, json.dumps(args), json.dumps({"state": "evidence_gap"})))
        self.queue = Investigations(old, "training", self.analyze)
        self.assertEqual(self.submit()["task_id"], task_id)
        self.assertEqual(self.current()["rolling"]["deadline_at"], 155)
        self.submit(evidence_revision=2)
        self.queue.run_one()
        self.assertEqual(self.current()["rolling"]["checks"], 2)

    def test_reclaim_worker_before_deadline_and_ignore_its_late_return(self):
        started, finish = Event(), Event()

        def interrupted(_):
            started.set()
            finish.wait(4)
            return observation("stale")

        self.queue.analyze = interrupted
        self.submit()
        with ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.queue.run_one)
            try:
                self.assertTrue(started.wait(2))
                self.clock.return_value = 121
                self.queue = Investigations(self.db, "training", self.analyze)
                self.assertTrue(self.queue.run_one())
            finally:
                finish.set()
            self.assertTrue(worker.result())
        self.assertEqual(self.current()["rolling"]["current_review_node_uids"], ["A"])
        self.assertEqual(self.current()["attempts"], 2)

    def test_incident_cap_and_truncated_summary(self):
        self.answer = observation(*(f"host-{i}" for i in range(33)))
        self.submit()
        self.queue.run_one()
        rolling = self.current()["rolling"]
        self.assertEqual(rolling["validity"], "truncated")
        self.assertIsNone(rolling["last_observation"]["added"])
        self.assertEqual(rolling["current_review_node_uids"], [])
        self.answer = observation("A")
        for i in range(1, jobs.rolling.MAX_CHECKS):
            self.submit(evidence_revision=i)
            self.assertTrue(self.queue.run_one())
        self.assertEqual(self.submit(evidence_revision=100)["status"], "exhausted")
        self.assertFalse(self.queue.run_one())
        self.assertEqual(self.current()["rolling"]["current_review_node_uids"], [])

    def test_no_retry_or_live_review_beyond_budget(self):
        self.queue = Investigations(self.db, "training", self.analyze, budget_seconds=2)
        self.answer = observation("A", scope="partial")
        self.submit()
        self.queue.run_one()
        self.assertEqual(self.current()["rolling"]["stop_reason"], "insufficient_budget")
        self.clock.return_value = 102
        self.assertEqual(self.current()["rolling"]["validity"], "expired")
        self.assertEqual(self.current()["rolling"]["current_review_node_uids"], [])
        self.assertFalse(self.queue.run_one())

    def test_retry_error_hides_prior_snapshot(self):
        self.answer = observation("A", scope="partial")
        self.submit()
        self.queue.run_one()
        self.clock.return_value = 102
        self.answer = {"status": "backend_unavailable"}
        self.queue.run_one()
        rolling = self.current()["rolling"]
        self.assertEqual(rolling["last_observation"]["review_node_uids"], ["A"])
        self.assertEqual(rolling["current_review_node_uids"], [])
        self.assertEqual(rolling["next_check_at"], 106)

    def test_nightingale_to_observed_window_to_node_scope(self):
        from datetime import datetime
        from functools import partial

        from modules.assistant.src.tools import Tools
        from modules.step_trace.src.evidence import observed_window
        from modules.simulation.src.generate_fault_telemetry import generate

        case = "dual-npu-throttle"
        root = self.db.parent / "simulation"
        generate(root, [case], 42)
        manifest = json.loads((root / "manifest.json").read_text())["cases"][0]
        identity = manifest["identity"]

        def lines(filename):
            return [json.loads(line) for line in (root / case / filename).read_text().splitlines()]

        events = lines("elasticsearch.bulk.ndjson")[1::2]
        native = lines("native-resource-index.ndjson")
        durations = {row["timestamp_ms"]: row["value"] * 1000 for row in lines("metric-index.ndjson")
                     if row["metric"] == "sre_sim_training_step_duration_seconds"}
        event = dict(hash="slow", first_trigger_time=1767225612, is_recovered=False,
                     tags_map={k: v for k, v in identity.items() if k != "step_id"})
        tools = Tools(self.db, None, "training")
        tools.investigations = Investigations(self.db, "training", partial(tools.call, "analyze_fault_window"))
        calls = []

        def fetch(endpoint, index, scope, start, end):
            calls.append(end.second)
            if len(calls) == 1:
                return []
            return [e for e in events if datetime.fromisoformat(e["@timestamp"]) <= end]

        def notify(step):
            return tools.call("submit_nightingale_fault_alert", dict(
                event, annotations={"sre_step_id": str(step)}, trigger_time=1767225600 + 2 * step))

        env = dict(SRE_DIAGNOSIS_PROMETHEUS_URL="mock", SRE_DIAGNOSIS_ELASTICSEARCH_URL="mock",
                   SRE_SYNTHETIC_DIAGNOSIS_ROOT=str(root / "input"))
        with (patch.dict(os.environ, env),
              patch.object(observed_window, "fetch_events", side_effect=fetch),
              patch.object(observed_window, "fetch_durations", return_value=durations),
              patch.object(observed_window, "fetch_resource_samples", return_value=[]),
              patch.object(observed_window, "fetch_native_resources", return_value=(native, "available")),
              patch.object(observed_window, "fetch_device_events", return_value=[])):
            task = {"task_id": notify(6)["task_id"]}
            tools.investigations.run_one()
            self.clock.return_value = 102
            tools.investigations.run_one()
            self.assertEqual(tools.call("get_fault_investigation", task)["result"]["state"], "pending")
            self.assertEqual(notify(8)["task_id"], task["task_id"])
            tools.investigations.run_one()
            live = tools.call("get_fault_investigation", task)
            self.assertEqual(live["rolling"]["current_review_node_uids"],
                             [f"sim-{case}-node-a", f"sim-{case}-node-b"])
            self.assertEqual(notify(9)["task_id"], task["task_id"])
            tools.investigations.run_one()
            normal = tools.call("get_fault_investigation", task)
            self.assertEqual(normal["rolling"]["last_observation"]["removed"],
                             live["rolling"]["current_review_node_uids"])
            self.assertEqual(normal["result"]["state"], "normal")
            self.assertEqual(calls, [12, 12, 16, 18])
