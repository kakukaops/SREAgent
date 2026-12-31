"""Independent application, network, log and collection coverage on one frozen task."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_inspection.lab import log_incident, metric_incident
from modules.cluster_inspection.src import service, rules, log_scan
from unittest.mock import patch
from modules.cluster_inspection.src.domains import Router, DOMAINS, coverage
from modules.cluster_inspection.tests.test_events import PLAN, backend
from modules.cluster_inspection.tests.test_brief import fixed
from modules.cluster_inspection.tests.test_report import tables


class DomainTests(unittest.TestCase):
    def run_plan(self, data, fetch):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        p = Path(folder.name)
        registry = p/"registry.json"
        registry.write_text(json.dumps(data))
        self.calls = []
        def query(source, path, fields, timeout):
            self.calls.append((source, fields))
            return fetch(source, path, fields, timeout)
        api = self.api = service.Inspections(p/"db", data["namespace"], registry, fetch=query,
                                            alert_fetch=metric_incident.no_alerts,
                                            clock=lambda: log_incident.END/1000)
        item = data["plans"][0]
        try:
            self.task = api.call(service.START, {"plan_id":item["plan"]["inspection_id"]}, "operator")["task_id"]
        finally:
            api.close()
        brief = self.brief = api.call(service.BRIEF, {"task_id": self.task}, "operator")
        self.assertEqual(brief["state"], "completed")
        self.assertLessEqual(len(service.batch.encode(brief)), 3800)
        with closing(api.connect()) as db:
            results = coverage.load(db, self.task)
        self.assertEqual(brief["domain_states"], {k:v["state"] for k,v in results.items()})
        self.assertEqual(brief["metrics"]["expected"],sum(v["metrics"].get("expected",0) for v in results.values()))
        return results

    def test_switch_only_missing_preserves_endpoints_and_host_alert(self):
        data = fixed(json.loads(PLAN.read_text()))
        data["plans"][0]["domains"] = {"roce":{"switch_metrics":False}}
        results = self.run_plan(data, backend(chip={("node-a","1")}))
        self.assertFalse(any(rules.SWITCH_COUNTER in fields.get("query","") for _,fields in self.calls))
        self.assertEqual(results["roce"]["state"],"partial")
        self.assertGreater(results["roce"]["gaps"]["not_connected"],0)
        self.assertGreater(results["npu"]["metrics"]["signal"],0)
        self.assertEqual(self.brief["shared"]["shared_events"],0)
        self.assertEqual(self.brief["shared"]["domain_example"]["status"], "common_attachment")
        self.assertIn("inspection_domains", tables(self.api.report(self.task,"operator").decode()))
        args = dict(task_id=self.task,ref="inspection-domains",position=2)
        self.assertEqual(self.api.call(service.EVIDENCE, args,"operator")["evidence"]["domain"],"roce")
        with self.assertRaises(service.ToolError):
            self.api.call(service.EVIDENCE, args,"other")

    def test_counter_budget_and_cross_domain_dependency(self):
        data = metric_incident.config()
        data["plans"][0]["domains"] = {"storage":{"prom_requests":1}, "host":{"prom_requests":0}}
        result = self.run_plan(data, metric_incident.fetch)
        self.assertGreater(result["storage"]["gaps"]["domain_limit"],0)
        self.assertNotIn("candidate",result["storage"]["metrics"])
        self.assertGreater(result["host"]["gaps"]["domain_limit"],0)
        self.assertTrue(result["npu"]["metrics"]["signal"])
        self.assertFalse(any(rules.CPU_WAIT in f.get("query","") for _,f in self.calls))

    def test_runtime_failure_and_empty_sample_are_distinct(self):
        for mode in ("adapter", "empty"):
            with self.subTest(mode=mode):
                data = metric_incident.config()
                def fetch(source, path, fields, timeout):
                    if rules.CPU_WAIT in fields.get("query",""):
                        if mode == "adapter":
                            raise RuntimeError("synthetic adapter failure")
                        return dict(status="success",data=dict(resultType="matrix",result=[]))
                    return metric_incident.fetch(source,path,fields,timeout)
                result = self.run_plan(data,fetch)
                self.assertGreater(result["host"]["gaps"]["failed" if mode=="adapter" else "missing"],0)
                self.assertGreater(result["npu"]["metrics"]["signal"],0)
                self.assertEqual(self.brief["impact"],"unconfirmed")

    def test_training_logs_independent_from_device_logs(self):
        data = log_incident.config()
        data["plans"][0].update(domains={"training":{"logs":False},"storage":{"log_requests":0}},
                                switch_domains={"sw-1":"roce"})
        result = self.run_plan(data,log_incident.recorded)
        self.assertEqual(result["training"]["state"],"unavailable")
        self.assertTrue(result["storage"]["gaps"]["domain_limit"])
        self.assertGreater(result["npu"]["logs"]["signal"],0)
        self.assertFalse(any("framework" in str(f) or "hccl" in str(f) for _,f in self.calls))

    def test_not_applicable_requires_consistent_inventory(self):
        data = metric_incident.config()
        item = data["plans"][0]
        item["domains"] = {"training":{"absent":True}}
        result = self.run_plan(data,metric_incident.fetch)
        self.assertEqual(result["training"]["state"],"absent")
        self.assertEqual(result["collection"]["state"],"unspecified")
        for invalid in ({"storage":{"absent":True}}, {"host":{"prom_requests":True}}, {"other":{}}):
            item["domains"]=invalid
            with self.assertRaises(ValueError):
                service.validate_registry(data, data["namespace"])

    def test_log_rule_failure_does_not_erase_other_sources(self):
        original = log_scan._judge
        def broken(record, rule, *args):
            if rule["id"] == "io-retry":
                raise RuntimeError("bad source")
            return original(record,rule,*args)
        with patch.object(log_scan,"_judge",broken):
            results = self.run_plan(log_incident.config(),log_incident.recorded)
        self.assertTrue(results["storage"]["gaps"]["rule_error"])
        self.assertTrue(results["npu"]["logs"]["signal"])

    def test_timeout_only_applies_to_matching_domain(self):
        config = metric_incident.config()
        config["plans"][0]["domains"] = {"host":{"timeout_seconds":0.4}}
        calls = {}
        def observe(source,path,fields,timeout):
            if source == "prom":
                calls[fields["query"].split("{")[0]] = timeout
            return metric_incident.fetch(source,path,fields,timeout)
        self.run_plan(config,observe)
        self.assertLessEqual(calls[rules.CPU_WAIT],.4)
        self.assertGreater(calls[rules.CHIP],.4)

    def test_mapping_and_unknown_fabric(self):
        router = Router(dict(plan={},domains={"roce":{"switch_metrics":False}},
                             log_domains={"onsite":"storage"}))
        self.assertEqual(router.log("onsite","my-rule","node","x").key,"storage")
        unknown = router.metric(rules.SWITCH_COUNTER,{"switch_uid":"unknown"})
        self.assertEqual(router.admit(unknown,"metrics",switch=True),"unknown_switch_domain")

    def test_domain_matrix_covers_current_catalogue(self):
        from modules.cluster_inspection.lab.domain_matrix import matrix
        metrics, logs, checks = matrix()
        self.assertEqual([len(metrics),len(logs),len(checks)],[162,33,13])
        self.assertFalse(any(r[0] == "归属待核实" for r in metrics+logs))

    def test_shared_port_names_require_identity(self):
        item = {"plan":{}, "switch_domains":{"r":"roce","l":"lingqu"}}
        router = Router(item)
        for key,expected in (("r","roce"),("l","lingqu"),("other","unclassified")):
            self.assertEqual(router.metric(rules.SWITCH_COUNTER,{"switch_uid":key}).key,expected)
        self.assertEqual(len(DOMAINS),8)
