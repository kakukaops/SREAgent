"""Rule-level and cross-batch checks. All thresholds here are synthetic examples."""
import time
import unittest
from copy import deepcopy

from modules.cluster_inspection.lab import baseline_demo, log_incident
from modules.cluster_inspection.lab.fleet_budget import fixture
from modules.cluster_inspection.src import batch, fleet, log_scan, metric_audit, rule_library as lib, service
from modules.cluster_inspection.src.inspection_catalog import SCOPES


class RuleLibraryTests(unittest.TestCase):
    def gauge(self, name, series, limit=0, op="gt", extra=None, gap=1000):
        labels = {k: "x" for k in lib.FIELDS[name].identity}
        measures = {name: series, **(extra or {})}
        plan = dict(inspection_id="check", cluster_id="lab", source="synthetic",
                    start_ms=100000, end_ms=102000, max_gap_ms=gap,
                    groups=[dict(metrics=list(measures), inventory=[labels])],
                    policy=dict(revision="v1", thresholds={name:dict(op=op, limit=limit, consecutive=1)}))

        def fetch(*args):
            result = fixture(set())(*args)
            for row in result.get("data", {}).get("result", []):
                seq = measures[row["metric"]["__name__"]]
                row["values"] = [[103-len(seq)+i, str(v)] for i,v in enumerate(seq)]
            return result

        rows = []
        fleet.inspect_fleet(plan, fetch=fetch, trusted_prom=True, emit=rows.append)
        entry = next(e for row in rows for e in row.get("metrics", []) if e["metric"] == name)
        resource = entry["resources"][0]
        verdict = resource["threshold"]
        self.assertEqual(metric_audit.decide(plan, entry, resource, None)[0],
                         {"not_met":"normal_samples"}.get(verdict["status"], verdict["status"]))
        return verdict

    def test_all_extension_methods(self):
        self.assertEqual(len(lib.FIELDS), 16)
        for name, rule in lib.FIELDS.items():
            with self.subTest(name=name):
                self.assertEqual(tuple(SCOPES[batch.METRICS[name].scope][1].split(",")), rule.identity)
                if rule.method == "denominator":
                    continue
                if rule.method == "flag":
                    self.assertEqual(self.gauge(name, [1], op="ne")["status"], "candidate")
                    self.assertEqual(self.gauge(name, [2], op="ne")["status"], "unknown")
                    continue
                if rule.method == "gauge":
                    self.assertEqual(self.gauge(name, [9], limit=10, op="lt")["status"], "candidate")
                    continue
                extra = {lib.WRITES: [10,12,14]} if name == lib.WRITE_TIME else None
                test = self.gauge(name, [1,1,2], extra=extra)
                self.assertEqual(test["status"], "candidate")
                self.assertEqual(test["value"], {"delta":1,"throughput":.5,"pressure":.5,"latency":.25}[rule.method])
                self.assertEqual(self.gauge(name, [2,1,2], extra=extra)["status"], "unknown")
                self.assertEqual(self.gauge(name, [1,1,2], extra=extra, gap=500)["status"], "unknown")

    def test_denominators_and_units(self):
        for counts in ([], [1,1], [2,1], [1,2,3]):
            extra = {lib.WRITES: counts} if counts else {}
            self.assertEqual(self.gauge(lib.WRITE_TIME, [.1,.2], extra=extra)["status"], "unknown")
        self.assertEqual(self.gauge(lib.TOTAL, [0])["status"], "unknown")
        self.assertEqual(self.gauge(lib.IO_NOW, [.5])["status"], "unknown")
        self.assertEqual(self.gauge("node_pressure_io_waiting_seconds_total", [0,2])["status"], "unknown")

    def test_frequency_limit_requires_verified_activity(self):
        def check(state):
            p = baseline_demo.plan_for_comparison()
            p["max_gap_ms"] = 15000
            p["policy"] = dict(revision="test", thresholds={lib.FREQUENCY:dict(op="lt",limit=1550,consecutive=3)})
            member = p["baseline"]["members"][0]
            if state == "absent":
                del p["baseline"]
            elif state == "idle":
                member["active"] = False
            elif state == "expired":
                member["valid_to_ms"] = p["end_ms"]
            rows = []
            fleet.inspect_fleet(p, trusted_prom=True, fetch=baseline_demo.fetch, emit=rows.append)
            return next(r["threshold"]["status"] for row in rows for m in row.get("metrics", [])
                        if m["metric"] == lib.FREQUENCY for r in m["resources"]
                        if r["labels"]["node_uid"] == "node-0000")
        self.assertEqual(check("active"), "candidate")
        for state in ("absent","idle","expired"):
            self.assertEqual(check(state), "unknown")

    def test_request_floor_applies_before_peer_selection(self):
        cfg = log_incident.config()
        item = cfg["plans"][0]
        rate = item["log_scan"]["sources"][0]["rules"][0]["rate"]
        rate["min_requests"] = 101
        service.validate_registry(cfg, "training")
        raw = log_scan.collect(item, "training", log_incident.recorded, time.monotonic()+10, 11)
        self.assertEqual(raw["io-retry",0][0]["issue"], "insufficient_requests")
        rows = log_scan.evaluate(item, raw, {"summary":{"coverage":"complete"}, "events":[]})
        self.assertEqual(rows[0]["decision"], "unknown")
        for bad in (0, -1, True):
            rate["min_requests"] = bad
            with self.assertRaises(ValueError):
                service.validate_registry(cfg, "training")

    def test_pod_history_needs_its_own_binding(self):
        item = log_incident.config()["plans"][0]
        src = item["log_scan"]["sources"][1]
        self.assertEqual(src["scope"], "pod")
        item["log_scan"]["sources"] = [src]
        src["history_offsets_ms"] = [log_incident.WINDOW]
        src["rules"][0].update(mode="frequency", rate=dict(unit="per_minute", min_count=1,
            min_peers=1, min_history=1, factor=2, min_delta=1))
        raw = log_scan.collect(item, "training", log_incident.recorded, time.monotonic()+10, 11)
        self.assertEqual(raw["data-retry",0][1]["issue"], "binding_gap")
        job = deepcopy(item["workload"])
        original = job["segments"][0]
        self.assertTrue(log_scan.bound_pods(job, original["start_ms"], original["end_ms"]))
        self.assertFalse(log_scan.bound_pods(job, original["start_ms"]-1, original["end_ms"]))

    def test_rate_at_boundary(self):
        target = {k:"same" for k in log_scan.COHORT}
        target["uid"] = "a"
        rule = {"rate":dict(unit="per_request", min_count=1, factor=3, min_delta=.2,
                            min_peers=1, min_history=1)}
        peers = {("same",)*4: ({"a":.3,"b":.1},[.1,.3])}
        data = dict(target=target, count=3, rate=.3)
        self.assertEqual(log_scan._judge(data, rule, {1:dict(rate=.1)}, peers), "candidate")
        data["rate"] = .2999
        self.assertEqual(log_scan._judge(data, rule, {1:dict(rate=.1)}, peers), "below_limit")

    def test_appendix_matches_catalog_rules_and_log_plans(self):
        from modules.cluster_inspection.lab import rule_appendix
        from modules.cluster_inspection.src.inspection_catalog import catalog
        html = rule_appendix.OUTPUT.read_text()
        start = html.index(rule_appendix.START)
        end = html.index(rule_appendix.END) + len(rule_appendix.END)
        appendix = html[start:end]
        self.assertEqual(appendix, rule_appendix.render())
        for row in catalog():
            self.assertEqual(appendix.count(f'data-metric="{row.name}"'), 1, row.name)
        self.assertEqual(appendix.count("data-log="), 55)
