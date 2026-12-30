"""Inventory, capacity and retry checks with synthetic backends only."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError

from modules.cluster_inspection.lab.inventory_budget import case
from modules.cluster_inspection.src import fleet, inventory, report, service, rules
from modules.cluster_inspection.tests.test_site_mapping import EXAMPLE, backend


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.path = EXAMPLE.with_name("inventory-registry.json")
        self.item = json.loads(self.path.read_text())["plans"][0]
        self.plan, self.site, self.snapshot = (self.item[k] for k in ("plan", "site_mapping", "snapshot"))

    def run_case(self, fetch=backend, **budget):
        rows = []
        summary = fleet.inspect_fleet(self.plan, snapshot=self.snapshot, site=self.site,
                                      fetch=fetch, trusted_prom=True, budget=fleet.Budget(**budget), emit=rows.append)
        return summary, rows

    def test_unregistered_target_prevents_complete_even_if_all_queries_succeed(self):
        summary, rows = self.run_case()
        self.assertEqual(summary["coverage"], "partial")
        self.assertEqual(summary["inventory"], dict(planned_pairs=4, expected_pairs=5, revision="lab-v1", unplanned=1))
        self.assertEqual(summary["sample_outcomes"], dict(normal_samples=2, signal=2))
        html = report.render(rows)
        self.assertIn("node-c", html)
        self.assertIn("计划外 1", html)
        rows[-1]["coverage"] = "complete"
        with self.assertRaises(ValueError):
            report.render(rows)

    def test_conflicts_rejected_before_read(self):
        for key, value in [("cluster_id", "other"), ("source", "customer_observed"), ("start_ms", 0),
                           ("assets", []), ("assets", self.snapshot["assets"] * 2),
                           ("assets", self.snapshot["assets"][1:])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                fleet.inspect_fleet(self.plan, snapshot=dict(self.snapshot, **{key: value}),
                                    fetch=lambda *a: self.fail("unexpected fetch"))
        self.snapshot["assets"][0]["profile"] = "chip-only"
        with self.assertRaises(ValueError):
            self.run_case(fetch=lambda *a: self.fail("unexpected fetch"))

    def test_exact_preview_and_reconciliation(self):
        del self.site["metrics"][rules.NETWORK]
        gaps = []
        jobs = fleet.prepare(self.plan, 1)[1]
        budget = dict(size=1, prom_requests=1, es_requests=1)
        preview = inventory.preview(self.plan, jobs, fleet.Budget(**budget), self.site, self.snapshot, gaps.append)
        self.assertEqual(preview, dict(revision="lab-v1", planned_pairs=4, expected_pairs=5, unplanned=1,
                                      unmapped=2, over_budget=1, logs_over_budget=1))
        self.assertEqual([g["labels"]["node_uid"] for g in gaps if g["reason"] == "over_budget"], ["node-b"])
        summary, rows = self.run_case(**budget)
        self.assertEqual(summary["inventory"], preview)
        self.assertEqual(summary["target_metric_pairs"]["not_queried"], 3)
        corrupt = deepcopy(rows)
        corrupt[-1]["inventory"]["expected_pairs"] = 4
        with self.assertRaises(ValueError):
            report.render(corrupt)

    def test_registration_and_authorized_report(self):
        with TemporaryDirectory() as tmp:
            api = service.Inspections(Path(tmp)/"db", "training", self.path, fetch=backend)
            try:
                result = api.call(service.START, {"plan_id": "inventory-demo"}, "operator")
            finally:
                api.close()
            self.assertEqual(result["preflight"]["over_budget"], 2)
            self.assertNotIn("node-c", json.dumps(result))
            query = dict(task_id=result["task_id"])
            summary = api.call(service.SUMMARY, query, "operator")["summary"]
            self.assertEqual(summary["inventory"], result["preflight"])
            self.assertIn("node-c", api.report(result["task_id"], "operator").decode())
            with self.assertRaises(service.ToolError):
                api.report(result["task_id"], "other")

    def test_retry_respects_cap_and_never_retries_forbidden(self):
        for cap, code, attempts in [(2, 503, 2), (3, 403, 2), (3, 503, 3)]:
            calls = Counter()

            def fetch(source, *args):
                calls[source] += 1
                if source == "prom" and calls[source] == 1:
                    raise HTTPError("mock", code, "error", {}, None)
                return backend(source, *args)

            summary, rows = self.run_case(fetch, prom_requests=cap, retry_requests=1)
            self.assertEqual(calls["prom"], attempts)
            self.assertEqual(summary["retry_requests"].get("prom", 0), attempts - 2)
            self.assertEqual(summary["target_metric_pairs"]["failed"], 0 if attempts == 3 else 2)
            self.assertEqual(sum(summary["sample_outcomes"].values()), 4)
            report.render(rows)

    def test_retry_shared_across_workers_and_sources(self):
        calls = Counter()

        def fetch(source, *args):
            calls[source] += 1
            raise TimeoutError()

        summary, _ = self.run_case(fetch, retry_requests=1)
        self.assertEqual(sum(calls.values()), 4)
        self.assertEqual(sum(summary["retry_requests"].values()), 1)
        self.assertEqual(summary["sample_outcomes"], {"failed": 4})

    def test_missing_data_and_unverified_health_do_not_count_as_normal(self):
        def fetch(*args):
            data = backend(*args)
            if args[0] == "prom":
                data["data"]["result"].pop()
            return data
        summary, _ = self.run_case(fetch)
        self.assertEqual(summary["sample_outcomes"], {"missing": 2, "signal": 2})
        summary = fleet.inspect_fleet(self.plan, snapshot=self.snapshot, site=self.site, fetch=backend)
        self.assertEqual(summary["sample_outcomes"], {"unknown": 2, "signal": 2})

    def test_round_robin_slots_preserve_first_metric_in_each_batch(self):
        plan, snapshot, query = case(16, "slots")
        summary = fleet.inspect_fleet(plan, snapshot=snapshot, fetch=query, trusted_prom=True,
                                      budget=fleet.Budget(prom_requests=2, size=8))
        self.assertEqual(summary["signal_nodes"], 1)
        self.assertEqual(summary["inventory"]["over_budget"], 112)
        self.assertEqual(summary["sample_outcomes"]["not_queried"], 112)
        self.assertEqual(summary["coverage"], "partial")
