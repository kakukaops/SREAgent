"""Exercise request selectors, raw point ordering, aggregation and scoped evidence together."""
import json
import tempfile
import unittest
from pathlib import Path

from modules.cluster_inspection.lab.fleet_budget import fixture, plan_for
from modules.cluster_inspection.src import batch, fleet, rules, service


def unique_plan(size):
    plan = plan_for(size)
    for i, target in enumerate(plan["groups"][0]["inventory"]):
        target["vdie_id"] = f"uid-{i:08d}"
    return plan, {row["vdie_id"]: row["node_uid"] for row in plan["groups"][0]["inventory"]}


def request_count(plan):
    return sum(len(names) for _, _, names in fleet.prepare(plan, 128)[1]["prom"])


def timeline(values):
    def fetch(source, path, fields, timeout):
        if source == "es":
            return fixture(set())(source, path, fields, timeout)
        metric = fields["query"].split("{")[0]
        labels = {key: "A" for key in rules.REQUIRED[metric]}
        row = dict(metric=dict(__name__=metric, cluster_id="lab", **labels),
                   values=[[i, str(value)] for i, value in enumerate(values[metric], 1)])
        return dict(status="success", data=dict(resultType="matrix", result=[row]))
    return fetch


def case(metrics):
    labels = {key: "A" for key in rules.REQUIRED[metrics[0]]}
    return dict(inspection_id="rules", cluster_id="lab", source="synthetic", start_ms=1000, end_ms=4000,
                groups=[dict(metrics=metrics, inventory=[labels])])


class PipelineTests(unittest.TestCase):
    def test_cluster_ids_reduce_requests_without_broadening_selectors(self):
        plan, owners = unique_plan(8192)
        self.assertEqual(request_count(plan), 8192)
        plan["vdie_id_scope"] = "cluster"
        self.assertEqual(request_count(plan), 512)
        issued = []
        def fetch(source, path, fields, timeout):
            if source == "prom":
                issued.append(fields["query"])
            return fixture({"node-0001", "node-0999"}, owners)(source, path, fields, timeout)
        result = fleet.inspect_fleet(plan, fetch=fetch, trusted_prom=True)
        self.assertEqual(result["target_metric_pairs"], {"observed": 65536})
        self.assertEqual(result["coverage"], "complete")
        self.assertEqual(result["signal_nodes"], 2)
        self.assertEqual(len(issued), 512)
        self.assertTrue(all('cluster_id="lab-a3"' in q and 'vdie_id=~"' in q and 'node_uid=' not in q for q in issued))

    def test_unique_identity_conflict_fails_before_access(self):
        plan = plan_for(16)
        plan["vdie_id_scope"] = "cluster"
        with self.assertRaisesRegex(ValueError, "conflicting node"):
            fleet.inspect_fleet(plan, fetch=lambda *a: self.fail("unexpected call"))
        plan["groups"] = [dict(metrics=[rules.CHIP], inventory=[dict(node_uid=u, vdie_id="same")])
                          for u in ("A", "B")]
        with self.assertRaisesRegex(ValueError, "conflicting node"):
            fleet.prepare(plan, 128)

    def test_mismatched_backend_binding_cannot_signal(self):
        plan, owners = unique_plan(16)
        plan["vdie_id_scope"] = "cluster"
        owners["uid-00000000"] = "node-0001"
        result = fleet.inspect_fleet(plan, fetch=fixture({"node-0001"}, owners), trusted_prom=True)
        self.assertEqual(result["coverage"], "partial")
        self.assertEqual(result["issues"], {"binding_mismatch": 8})
        self.assertEqual(result["signal_nodes"], 0)

    def test_cross_metric_pairing_survives_batch_boundary(self):
        names = plan_for(1)["groups"][0]["metrics"] + [rules.ECC_DOUBLE]
        groups = list(fleet.metric_groups(names))
        self.assertEqual(len(groups), 2)
        self.assertCountEqual([name for group in groups for name in group], names)
        self.assertTrue(set(rules.COHORTS[0]).issubset(groups[0]))

    def test_increase_hidden_reset_and_gap(self):
        plan = case([rules.ECC_DOUBLE])
        for values, expected in [([0, 5, 10, 20], 1), ([0, 10, 5, 20], 0), ([0, "NaN", 5, 20], 0)]:
            result = fleet.inspect_fleet(plan, fetch=timeline({rules.ECC_DOUBLE: values}), trusted_prom=True)
            self.assertEqual(result["health_signal_nodes"], 0)
            self.assertEqual(result["signal_nodes"], expected)
            if values[1] == 10:
                self.assertEqual(result["rule_status"], {"unknown": 1})
            if values[1] == "NaN":
                self.assertEqual(result["coverage"], "partial")
        plan["max_gap_ms"] = 500
        result = fleet.inspect_fleet(plan, fetch=timeline({rules.ECC_DOUBLE: [0, 5]}), trusted_prom=True)
        self.assertEqual(result["signal_nodes"], 0)
        self.assertEqual(result["rule_status"], {"unknown": 1})

    def test_ratio_on_aligned_points_and_missing_denominator(self):
        plan = case([rules.READ_TIME, rules.READS])
        fetch = timeline({rules.READ_TIME: [0, 1], rules.READS: [1, 5]})
        for cap in [1, 2]:
            rows = []
            fleet.inspect_fleet(plan, fetch=fetch, emit=rows.append, budget=fleet.Budget(prom_requests=cap))
            detail = next(r for r in rows if r.get("source") == "prom")
            rule = detail["metrics"][0]["resources"][0]["rule"]
            if cap == 1:
                self.assertEqual(rule["status"], "unknown")
            else:
                self.assertEqual(rule["evidence"]["ratio"], .25)

    def test_correlated_signal_is_one_node_and_retrievable(self):
        values = {rules.CHIP: [1, 0], rules.NETWORK: [1, 0], rules.ECC_DOUBLE: [0, 1]}
        item = dict(plan=case(list(values)), users=["operator"], verified_prom=True, budget={})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "registry.json"
            path.write_text(json.dumps(dict(namespace="lab", plans=[item])))
            api = service.Inspections(root / "jobs.db", "lab", path, fetch=timeline(values))
            try:
                task = api.call(service.START, {"plan_id": "rules"}, "operator")
            finally:
                api.close()
            args = dict(task_id=task["task_id"])
            summary = api.call(service.SUMMARY, args, "operator")["summary"]
            self.assertEqual(summary["signal_nodes"], 1)
            self.assertEqual(summary["correlated_targets"], 1)
            self.assertEqual(summary["rule_status"], {"signal": 3})
            self.assertLessEqual(len(batch.encode(summary)), batch.SUMMARY_BYTES)
            row = summary["examples"][0]
            evidence = api.call(service.EVIDENCE, dict(args, ref=row["ref"], node_uid=row["node_uid"]), "operator")
            self.assertEqual(len(evidence["evidence"]["evidence"]["correlations"]), 2)
