"""Plans inherit predicates without expanding inventory or introducing synthetic limits."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_inspection.lab import library_demo
from modules.cluster_inspection.lab.fleet_budget import fixture
from modules.cluster_inspection.src import fleet, policy, publication, rules, service

OOM = "node_vmstat_oom_kill"


class DefaultsTests(unittest.TestCase):
    def test_default_plan(self):
        cfg = json.loads((Path(__file__).parents[1]/"examples/builtin-registry.json").read_text())
        self.assertEqual(cfg["plans"], [library_demo.entry()])
        plan = cfg["plans"][0]["plan"]
        effective = service.validate_registry(cfg, "training")["builtin-demo"][0]["plan"]
        self.assertNotIn("policy", plan)
        self.assertEqual(plan["groups"], effective["groups"])
        self.assertEqual(effective["policy"]["thresholds"], policy.BUILTIN)
        self.assertEqual(len(policy.BUILTIN), 16)
        self.assertFalse(policy.BUILTIN.keys() & (rules.ERRORS | rules.HEALTH))

    def test_inherit_override_and_missing_gap(self):
        entries = [library_demo.entry() for _ in range(3)]
        for i, item in enumerate(entries):
            item["plan"]["inspection_id"] = str(i)
        def rule(n):
            return dict(op="gt", limit=n, consecutive=1)
        entries[0]["plan"]["policy"] = dict(revision="special", thresholds={OOM:rule(5)})
        entries[2]["plan"].pop("max_gap_ms")
        cfg = dict(namespace="training",plans=entries,site_policy=dict(revision="all", thresholds={OOM:rule(2)}))
        active = service.validate_registry(cfg, "training")
        self.assertEqual(active["0"][0]["plan"]["policy"]["thresholds"][OOM],rule(5))
        self.assertEqual(active["1"][0]["plan"]["policy"]["thresholds"][OOM],rule(2))
        self.assertNotIn("policy",active["2"][0]["plan"])
        with TemporaryDirectory() as root:
            page = publication.Publication(root, "training")
            result = page.validate(json.dumps(cfg))
            self.assertEqual([r["effective"][OOM]["source"] for r in result],["计划例外","现场通用","待补证"])
            cfg["site_policy"]["thresholds"]["not-a-metric"] = rule(1)
            with self.assertRaises(ValueError):
                page.validate(json.dumps(cfg))

    def test_unconfigured_counter_uses_builtin_in_real_report(self):
        item = library_demo.entry()
        item["verified_prom"] = True
        item["plan"]["groups"] = [dict(inventory=[dict(node_uid="a")], metrics=[OOM])]
        def query(*args):
            reply = fixture(set())(*args)
            for row in reply.get("data",{}).get("result",[]):
                row["values"] = [[1767225890,"2"],[1767225900,"3"]]
            return reply
        with TemporaryDirectory() as root:
            path=Path(root)/"registry.json"
            path.write_text(json.dumps(dict(namespace="training",plans=[item])))
            api=service.Inspections(Path(root)/"db","training",path,fetch=query)
            try:
                task=api.call(service.START,{"plan_id":"builtin-demo"},"operator")["task_id"]
            finally:
                api.close()
            data=api.call(service.SUMMARY,{"task_id":task},"operator")
            self.assertEqual(data["metric_checks"]["outcomes"],{"candidate":1})
            self.assertIn(OOM,api.report(task,"operator").decode())
