"""Check the handoff against the evidence ledger, not the wording of a model reply."""
import json
import tempfile
import unittest
from pathlib import Path

from modules.cluster_inspection.lab import joint_incident, metric_incident, log_incident
from modules.cluster_inspection.lab.fleet_budget import fixture, plan_for
from modules.cluster_inspection.src import batch, service
from modules.cluster_inspection.tests.test_events import backend, PLAN
from modules.cluster_inspection.tests.test_policy import storage_plan, disks


def fixed(plan, verified=True):
    return dict(namespace="training", plans=[dict(plan=plan, users=["operator"],
                                                 verified_prom=verified, budget=dict(prom_requests=2048))])


class BriefTests(unittest.TestCase):
    def run_case(self, config, fetch, alerts=metric_incident.no_alerts):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        path = root / "registry.json"
        path.write_text(json.dumps(config))
        api = service.Inspections(root/"db", config["namespace"], path, fetch=fetch, alert_fetch=alerts,
                                  clock=lambda: metric_incident.END/1000)
        try:
            plan = config["plans"][0]["plan"]["inspection_id"]
            task = api.call(service.START, dict(plan_id=plan), "operator")["task_id"]
        finally:
            api.close()
        self.api, self.task = api, task
        result = self.read()
        self.assertEqual(result["state"], "completed")
        return result

    def read(self, **args):
        result = self.api.call(service.BRIEF, dict(task_id=self.task, **args), "operator")
        self.assertLessEqual(len(batch.encode(result)), 3800)
        return result

    def full(self):
        items = []
        while True:
            page = self.read(position=len(items))
            items.extend(page["findings"])
            if "next_position" not in page:
                self.assertEqual(len(items), page["object_relations"])
                return items
            self.assertEqual(len(items), page["next_position"])
            self.assertTrue(page["findings"])

    def test_healthy_plan_is_not_inventory_or_alert_coverage(self):
        data = self.run_case(fixed(plan_for(16)), fixture(set()))
        self.assertEqual(data["metrics"]["scope"], "plan")
        self.assertEqual(data["findings"], [])
        for key in ("logs", "alerts"):
            self.assertEqual(data[key]["coverage"], "not_configured")

    def test_incomplete_backend_is_not_normal(self):
        result = self.run_case(fixed(plan_for(16), False), fixture(set()))
        self.assertEqual(result["batch_coverage"], "partial")
        self.assertEqual(result["metrics"]["judged"], 0)
        self.assertIn("unverified_backend", result["metrics"]["gap_positions"])

    def test_shared_switch_vs_attachment(self):
        for counts, expected in [(None, "shared_evidence"), ({}, "common_attachment")]:
            result = self.run_case(fixed(json.loads(PLAN.read_text())), backend(counters=counts))
            self.assertEqual(result["shared"]["domain_example"]["status"], expected)
            self.assertEqual(result["shared"]["shared_events"], int(counts is None))

    def test_shared_storage(self):
        data = self.run_case(fixed(storage_plan()), disks)
        self.assertEqual(data["shared"]["backend_example"], "pool-a")
        self.assertEqual(data["shared"]["shared_storage_windows"], 1)
        self.assertEqual(data["distinct_entities"]["node_uid"], 2)

    def test_baseline_and_no_matching_alert(self):
        report = self.run_case(metric_incident.config(), metric_incident.fetch)
        self.assertEqual(report["alerts"]["count"], 0)
        self.assertEqual(report["alerts"]["coverage"], "complete")
        self.assertEqual(report["metrics"]["alerts"]["unmatched"], 5)
        self.assertGreater(report["baseline"]["candidate_nodes"], 0)
        metrics = [m for e in self.full() for m in e.get("metrics", [])]
        self.assertTrue(any("baseline_ref" in m for m in metrics))
        self.assertTrue(any("limit" in m for m in metrics))

    def test_recovery_other_job_and_joined_sources(self):
        data = self.run_case(joint_incident.config(), joint_incident.readings, joint_incident.alert_query)
        self.assertGreater(data["alerts"]["states"]["recovered"], 0)
        items = self.full()
        switch = next(e for e in items if "switch_uid" in e)
        self.assertEqual(switch["alerts"][0]["decision"], "recovered")
        self.assertEqual(switch["relation"], "shared")
        other = next(e for e in items if e.get("node_uid") == "node-c")
        self.assertEqual(other["relation"], "other")
        self.assertNotIn("verified_job_host", other)
        a = next(e for e in items if e.get("node_uid") == "node-a")
        self.assertEqual(a["relation"], "host")
        self.assertIn("verified_job_host", a)
        self.assertTrue(a["alerts"] and a["logs"] and a["metrics"])
        self.assertIn("source", a["logs"][0])
        self.assertEqual(data["impact"], "unconfirmed")

    def test_partial_alerts_retain_logs_and_metrics(self):
        def timeout(*args):
            raise TimeoutError()
        data = self.run_case(joint_incident.config(), joint_incident.readings, timeout)
        self.assertEqual(data["alerts"]["coverage"], "partial")
        self.assertTrue(data["metrics"]["alerts"]["unknown"])
        self.assertTrue(data["logs"]["alerts"]["unknown"])

    def test_log_only_signal_and_recovery_without_device_alarm(self):
        result = self.run_case(log_incident.config(), log_incident.recorded)
        self.assertEqual(result["alerts"]["count"], 0)
        self.assertEqual(result["logs"]["decisions"]["recovery"], 1)
        self.assertEqual(result["metrics"]["finding_nodes"], 0)
        logs = [r for e in self.full() for r in e.get("logs", [])]
        self.assertTrue(any(r.get("code") == "EI9999" and r["decision"] == "signal" for r in logs))
        self.assertTrue(any(r.get("history_median") == .01 and r["rate"] == .12 for r in logs))

    def test_source_failure_preserves_other_log_findings(self):
        def query(source, path, fields, timeout):
            if source == "es" and "aggs" in fields and fields["query"]["bool"]["filter"][2]["term"]["log_source"] == "kernel":
                raise TimeoutError()
            return log_incident.recorded(source, path, fields, timeout)
        result = self.run_case(log_incident.config(), query)
        self.assertEqual(result["logs"]["coverage"], "partial")
        self.assertEqual(result["logs"]["decisions"]["signal"], 1)
        self.assertEqual(result["logs"]["affected_sources"], 1)
        row = self.api.call(service.EVIDENCE, dict(task_id=self.task, ref="log-sources"), "operator")["evidence"]
        self.assertEqual(row["source"], "kernel")
        self.assertEqual(sum(row["gaps"].values()), result["logs"]["source_gaps"]["kernel"])
        pos = next(iter(row["positions"].values()))
        raw = self.api.call(service.EVIDENCE, dict(task_id=self.task, ref="log-checks", position=pos), "operator")
        self.assertEqual(raw["evidence"]["decision"], "unknown")

    def test_many_entities_cursors_and_isolation(self):
        affected = {f"node-{i:04d}" for i in range(128)}
        data = self.run_case(fixed(plan_for(1024)), fixture(affected))
        self.assertIn("next_position", data)
        self.assertEqual(data["distinct_entities"]["node_uid"], 128)
        self.assertEqual({e["node_uid"] for e in self.full()}, affected)
        with self.assertRaises(service.ToolError):
            self.api.call(service.BRIEF, dict(task_id=self.task), "other")
        for value in (-1, True, 128, "1"):
            with self.assertRaises(service.ToolError):
                self.read(position=value)
