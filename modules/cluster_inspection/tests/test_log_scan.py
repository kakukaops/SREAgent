"""Replay bounded responses from a disposable ES 8.15.5 instance."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from modules.cluster_inspection.lab import log_incident as demo
from modules.cluster_inspection.src import log_scan, service
from modules.cluster_inspection.tests.test_alerts import event, fixture as alerts


class LogScanTests(unittest.TestCase):
    def setUp(self):
        self.cfg = demo.config()
        self.item = self.cfg["plans"][0]
        self.sources = self.item["log_scan"]["sources"]
        self.kernel = self.sources[0]

    def checks(self, fetch=demo.recorded, cap=11, scan=None):
        raw = log_scan.collect(self.item, "training", fetch, time.monotonic()+10, cap)
        return log_scan.evaluate(self.item,raw,scan or {"summary":{"coverage":"complete"}, "events":[]})

    def test_zero_alert_incident(self):
        result, checks, html = demo.replay(demo.recorded)
        self.assertEqual(result["summary"]["signal_nodes"],0)
        self.assertEqual(result["summary"]["coverage"],"complete")
        self.assertEqual(result["metric_checks"]["observed"],5)
        self.assertEqual(result["alerts"]["count"],0)
        info = result["log_checks"]
        self.assertEqual(info["checked"],38)
        self.assertEqual(info["alerts"],{"unmatched":2})
        self.assertEqual(info["coverage"],"complete")
        a,b,c,_ = checks[:4]
        self.assertEqual((a["count"], a["forwarded"], a["requests"]), (12,12,100))
        self.assertEqual((a["rate"], a["history_median"], a["peer_median"]), (.12,.01,.01))
        self.assertEqual(a["decision"],"candidate")
        self.assertEqual((b["count"], c["count"], c["requests"]), (1,10,1000))
        self.assertEqual((b["rate"],c["rate"],c["decision"]), (.01,.01,"below_limit"))
        self.assertEqual(sum(r.get("excluded",0) for r in checks),2)
        self.assertEqual(sum(r["decision"]=="recovery" for r in checks),1)
        direct, = [r for r in checks if r["decision"]=="signal"]
        self.assertEqual((direct["code"],direct["count"],direct["target"]["pod_uid"]),("EI9999",1,"pod-b"))
        self.assertNotIn("I/O retry on device",html)
        self.assertIn("日志异常、恢复与频次",html)

    def test_delivery_failures_and_truncation_have_distinct_reasons(self):
        def query(*args):
            body = demo.recorded(*args)
            if args[2]["query"]["bool"]["filter"][2]["term"]["log_source"] == "kernel":
                buckets = body["aggregations"]["targets"]["buckets"]
                buckets["0"]["r0"]["actual"]["origins"]["sum_other_doc_count"] = 1
                buckets["1"]["heartbeat1"]["doc_count"] = 0
                buckets["2"]["doc_count"] = 0
                buckets["3"]["requests"]["doc_count"] = 0
            return body
        rows = self.checks(query)
        self.assertEqual([r["issue"] for r in rows[:4]],
                         ["truncated","stream_gap","no_delivery","missing_denominator"])
        self.assertEqual(log_scan.summarize(rows)["coverage"], "partial")
        self.assertTrue(any(r["decision"]=="signal" for r in rows))

    def test_budget_keeps_other_current_sources_and_records_unknown_history(self):
        calls = []
        def query(*args):
            calls.append(args[1])
            return demo.recorded(*args)
        self.item["budget"]["es_requests"] = 10
        result, rows, _ = demo.replay(query,self.cfg)
        self.assertEqual(sum("search" in p for p in calls),10)
        self.assertEqual(result["log_checks"]["coverage"],"partial")
        self.assertEqual(rows[0]["issue"], "insufficient_history")
        self.assertEqual(rows[0]["history_issues"], {"request_limit":3})
        self.assertTrue(any(row["decision"]=="signal" for row in rows))

    def test_wrong_version_or_scope_configuration_fails_before_queries(self):
        for obj, k, value in [(self.kernel,"index","*"), (self.kernel,"history_offsets_ms",[1]),
                              (self.kernel["targets"][0],"uid","other-node"),
                              (self.sources[1]["targets"][0],"pod_uid","pod-old"),
                              (self.sources[6]["targets"][0],"port","foreign-port"),
                              (self.kernel,"fields",{"node_uid":"source"}),
                              (self.sources[4]["rules"][0],"match",{"code":"EI9999"}),
                              (self.kernel["rules"][0],"alerts",[dict(source="OTHER/7/9",rule_id=1)])]:
            with self.subTest(k=k):
                original = obj[k]
                obj[k] = value
                with self.assertRaises(ValueError):
                    service.validate_registry(self.cfg,"training")
                obj[k] = original

    def test_fault_in_one_source_never_hides_another(self):
        self.kernel["verified"] = False
        self.sources[1]["index"] = None
        def query(*args):
            if args[2]["query"]["bool"]["filter"][2]["term"]["log_source"] == "network":
                raise TimeoutError()
            return demo.recorded(*args)
        rows = self.checks(query)
        self.assertEqual(rows[0]["issue"],"unverified_source")
        self.assertEqual(rows[8]["issue"],"not_connected")
        self.assertIn("transport_error",log_scan.summarize(rows)["gaps"])
        self.assertEqual(sum(r["decision"]=="signal" for r in rows),1)

    def test_pod_rotation_and_mismatched_cohorts(self):
        self.item["workload"]["segments"][0]["start_ms"] += 1
        self.kernel["targets"][0]["role"] = "different"
        rows = self.checks()
        self.assertEqual(rows[0]["issue"], "insufficient_peers")
        self.assertEqual(rows[8]["issue"],"binding_gap")
        self.assertFalse(any(r["decision"] in {"candidate","signal"} for r in rows))

    def test_time_rate_and_one_sided_differences(self):
        self.kernel["rules"][0]["rate"].update(unit="per_minute", min_delta=1)
        rows = self.checks()
        self.assertEqual(rows[0]["rate"], 2.4)
        self.assertEqual(rows[0]["decision"],"candidate")
        def query(*args):
            body=demo.recorded(*args)
            if args[2]["query"]["bool"]["filter"][2]["term"]["log_source"]=="kernel":
                buckets=body["aggregations"]["targets"]["buckets"]
                for i in ("1","2","3"):
                    buckets[i]=deepcopy(buckets["0"])
            return body
        self.assertEqual(self.checks(query)[0]["decision"],"history_only")

    def test_no_alert_claim_without_verified_mapping(self):
        self.kernel["rules"][0].pop("alerts")
        self.assertEqual(self.checks()[0]["alert"],"unknown")
        result,rows,_=demo.replay(demo.recorded,alert_query=lambda *_:dict(err="down"))
        self.assertEqual(result["log_checks"]["alerts"],{"unknown":2})
        matched=event(12,demo.END//1000-290,rule_id=100,tags=["cluster_id=lab-a3","node_uid=node-a"])
        result,rows,_=demo.replay(demo.recorded,alert_query=alerts([matched],[]))
        self.assertEqual(rows[0]["alert"],"matched")
        self.assertEqual(result["log_checks"]["alerts"],{"matched":1,"unmatched":1})

    def test_invalid_sample_and_duplicate_origins_are_unresolved(self):
        def query(*args):
            body=demo.recorded(*args)
            if args[2]["query"]["bool"]["filter"][2]["term"]["log_source"]=="kernel":
                buckets=body["aggregations"]["targets"]["buckets"]
                buckets["0"]["r0"]["actual"]["sample"]["hits"]["hits"][0]["_index"]="other"
                buckets["1"]["r0"]["actual"]["origins"]["buckets"]=[]
                buckets["2"]["r0"]["doc_count"]+=1
            return body
        rows=self.checks(query)
        self.assertEqual([v["issue"] for v in rows[:3]],["invalid_reference","unresolved_origin","unknown_maintenance"])

    def test_authorized_detail_and_report_consistency(self):
        with TemporaryDirectory() as root:
            path=Path(root)/"registry.json"
            path.write_text(json.dumps(self.cfg))
            api=service.Inspections(Path(root)/"db","training",path,fetch=demo.recorded,
                                    alert_fetch=demo.no_alerts,clock=lambda:demo.END/1000)
            try:
                task=api.call(service.START,dict(plan_id="log-incident"),"operator")["task_id"]
            finally:
                api.close()
            query=dict(task_id=task)
            result=api.call(service.DIAGNOSIS,query,"operator")["diagnosis"]
            self.assertEqual(result["candidate"],"log_finding")
            self.assertEqual(result["steps"][0]["ref"],"log-checks")
            with self.assertRaises(service.ToolError):
                api.call(service.EVIDENCE,dict(query,ref="log-checks"),"another")
            with api.connect() as db:
                db.execute("DELETE FROM log_checks WHERE job=? AND offset=0",(task,))
            db.close()
            with self.assertRaises(service.ToolError):
                api.report(task,"operator")
