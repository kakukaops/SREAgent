"""Incident-time allocation, never inferred from current membership or job names."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_inspection.src import fleet, report, rules, service
from modules.cluster_inspection.tests.test_events import backend, PLAN

EXAMPLE = PLAN.with_name("workload-registry.json")


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(EXAMPLE.read_text())
        self.item = self.config["plans"][0]
        self.plan, self.snapshot, self.job = (self.item[k] for k in ("plan", "snapshot", "workload"))
        self.old, self.new = self.job["segments"]

    def inspect(self, fetch=None, trusted=True):
        rows = []
        summary = fleet.inspect_fleet(self.plan, namespace="training", snapshot=self.snapshot,
                                      workload=self.job, fetch=fetch or backend(), trusted_prom=trusted,
                                      emit=rows.append)
        report.render(rows)
        return summary, rows

    def test_replacement_boundary_shared_switch_and_nonmember(self):
        summary, rows = self.inspect()
        self.assertEqual(summary["signal_nodes"], 2)
        self.assertEqual(summary["shared_switches"], 1)
        self.assertEqual(summary["workload"]["marks"], {"other_device": 1, "member": 1})
        self.assertEqual(summary["workload"]["member_signal_nodes"], 1)
        self.assertEqual([r["allocation_status"] for r in summary["examples"]], ["other_device", "member"])
        matched = next(r for r in rows if r.get("ref") == summary["workload"]["member_event_ref"])
        self.assertEqual(matched["evidence"][0]["allocation"]["port"], "p3")
        self.assertEqual(matched["evidence"][0]["allocation"]["pod_uid"], "pod-b")
        self.assertIn("pod-a", report.render(rows))
        self.new["start_ms"] += 1
        self.old["end_ms"] += 1
        previous, _ = self.inspect()
        self.assertNotEqual(previous["workload"]["scope_id"], summary["workload"]["scope_id"])
        self.assertEqual(previous["examples"][0]["allocation_status"], "member")

    def test_same_host_other_die_and_expired_link(self):
        self.new["members"][0].update(node_uid="node-a", physical_npu="node-a-card-1", vdie_id="1")
        summary, rows = self.inspect(fetch=backend(chip={("node-a", "1")}))
        self.assertEqual(summary["workload"]["marks"], {"other_device": 2, "member": 1})
        self.assertEqual(summary["workload"]["member_event_position"], 1)
        self.plan["network_inventory"]["bindings"][1]["physical_links"][0]["valid_to"] = "2026-01-01T00:00:10Z"
        _, rows = self.inspect(fetch=backend(chip={("node-a", "1")}))
        mark = next(m for r in rows if r["kind"] == "node_event" for m in r["evidence"]
                    if m["allocation"]["status"] == "member")
        self.assertNotIn("port", mark["allocation"])

    def test_gap_and_partial_rank_history(self):
        self.new["start_ms"] += 1
        summary, rows = self.inspect()
        self.assertEqual(summary["workload"]["gaps"], 1)
        self.assertEqual(summary["workload"]["marks"], {"history_gap": 2})
        self.assertIn("历史断档", report.render(rows))
        self.new["start_ms"] -= 1
        self.job["world_size"] = 2
        summary, _ = self.inspect()
        self.assertEqual(summary["workload"]["incomplete_segments"], 2)
        self.assertEqual(summary["workload"]["marks"], {"missing_rank": 1, "member": 1})

    def test_unverified_source_and_card_conflict(self):
        summary, _ = self.inspect(trusted=False)
        self.assertEqual(summary["workload"]["marks"], {"unverified_query": 2})
        self.new["members"][0]["physical_npu"] = "replacement"
        summary, _ = self.inspect()
        self.assertEqual(summary["workload"]["marks"], {"other_device": 1, "card_conflict": 1})

    def test_counter_crossing_reassignment(self):
        self.plan["groups"][0]["metrics"].append(rules.ECC_DOUBLE)
        self.snapshot["capabilities"]["die"].append(rules.ECC_DOUBLE)
        query = backend(network=set())

        def fetch(*args):
            data = query(*args)
            for row in data.get("data", {}).get("result", []):
                if row["metric"]["__name__"] == rules.ECC_DOUBLE:
                    row["values"][-1][1] = "2"
            return data

        summary, _ = self.inspect(fetch)
        self.assertEqual(summary["workload"]["marks"], {"cross_segment": 4})

    def test_invalid_scope_fails_before_fetch(self):
        for row, key, value in [
            (self.job, "namespace", "other"), (self.job, "source", "customer_observed"),
            (self.job, "inventory_revision", "stale"), (self.new, "job_uid", "same-name-new-uid"),
            (self.new, "attempt_id", "previous"), (self.new, "run_id", "other-run"),
            (self.new, "start_ms", self.old["end_ms"]), (self.new, "members", self.new["members"] * 2),
            (self.new["members"][0], "node_uid", "node-c"), (self.new["members"][0], "pod_uid", "pod-a"),
        ]:
            with self.subTest(key=key):
                original = row[key]
                row[key] = value
                with self.assertRaises(ValueError):
                    self.inspect(fetch=lambda *a: self.fail("read before validation"))
                row[key] = original

    def test_report_rejects_modified_member_or_summary(self):
        _, rows = self.inspect()
        row = next(r for r in rows if r.get("ref") == "event-000002")
        row["evidence"][0]["allocation"]["rank"] = 7
        with self.assertRaises(ValueError):
            report.render(rows)
        _, rows = self.inspect()
        next(r for r in rows if r.get("ref") == "event-000002")["evidence"][0]["ref"] = "prom-000002"
        with self.assertRaises(ValueError):
            report.render(rows)
        _, rows = self.inspect()
        rows[-1]["workload"]["member_signal_nodes"] = 2
        with self.assertRaises(ValueError):
            report.render(rows)

    def test_registered_plan_and_owner_scoped_evidence(self):
        with TemporaryDirectory() as tmp:
            self.item["verified_prom"] = True
            path = Path(tmp)/"reg.json"
            path.write_text(json.dumps(self.config))
            api = service.Inspections(Path(tmp)/"db", "training", path, fetch=backend())
            try:
                result = api.call(service.START, dict(plan_id="workload-demo"), "operator")
            finally:
                api.close()
            task = dict(task_id=result["task_id"])
            job = api.call(service.SUMMARY, task, "operator")["summary"]["workload"]
            self.assertEqual(result["preflight"]["workload"]["scope_id"], job["scope_id"])
            query = dict(task, ref=job["member_event_ref"], position=job["member_event_position"])
            evidence = api.call(service.EVIDENCE, query, "operator")["evidence"]
            self.assertEqual(evidence["allocation"]["pod_uid"], "pod-b")
            self.assertIn(job["scope_id"], api.report(task["task_id"], "operator").decode())
            with self.assertRaises(service.ToolError):
                api.call(service.EVIDENCE, query, "other")
