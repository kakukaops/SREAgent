import json
from unittest import TestCase
from modules.cluster_inspection.lab import a3_logs, log_incident, metric_samples
from modules.cluster_inspection.src import catalog_checks as checks, joint
from modules.cluster_inspection.src.inspection_catalog import catalog


class A3Scope(TestCase):
    def test_registered_events_and_capture(self):
        cfg = a3_logs.config()
        self.assertEqual(cfg,json.loads((log_incident.ROOT/"examples/a3-log-incident.json").read_text()))
        summary,rows,_ = log_incident.replay(a3_logs.recorded,cfg)
        self.assertEqual(summary["log_checks"]["coverage"],"complete")
        self.assertEqual(summary["log_checks"]["checked"],98)
        hits = [r for r in rows if r["decision"] in ("signal","candidate","recovery")]
        self.assertEqual({r["rule"] for r in hits},
                         {r["id"] for s in cfg["plans"][0]["log_scan"]["sources"] for r in s["rules"]})
        for r in hits:
            if r["decision"]=="signal":
                self.assertEqual(r["count"],1)
                if r["rule"]!="runtime-code":
                    self.assertEqual(r["target"]["uid"],"sw-1" if r["rule"]=="port-down" else "node-a")
            if r["rule"]=="io-retry":
                self.assertEqual((r["count"],r["requests"]),(12,100))

    def test_event_series_keeps_last_observation_and_object_uid(self):
        base = dict(log_source="kubernetes",namespace="training",pod_uid="pod-a")
        event = dict(involvedObject=dict(uid="pod-a",kind="Pod",namespace="training"),reason="FailedMount",
                     metadata=dict(uid="event-3"),count=7,lastTimestamp="2026-01-01T08:05:00+08:00")
        normalized = a3_logs.event_row(base,event)
        self.assertEqual(normalized["@timestamp"],log_incident.END)
        self.assertEqual(normalized["origin_id"],"event-3")
        with self.assertRaises(ValueError):
            a3_logs.event_row(dict(base,pod_uid="new"),event)

    def test_enrichment_does_not_cross_lifetimes(self):
        member = joint.Membership(a3_logs.config()["plans"][0])
        labels = dict(namespace="training",pod_uid="pod-a")
        end = log_incident.END
        self.assertEqual(member.enrich(labels,end-1,end)["node_uid"],"node-a")
        self.assertNotIn("node_uid",member.enrich(labels,end-log_incident.WINDOW,end))
        for bad in (dict(namespace="other"),dict(pod_uid="old"),dict(attempt_id="other")):
            self.assertNotIn("node_uid",member.enrich({**labels,**bad},end-1,end))

    def test_realistic_shapes(self):
        self.assertEqual(set(metric_samples.SHAPES),{m.name for m in catalog()})
        for n,(_,_,_,shape) in metric_samples.SHAPES.items():
            for trigger in (False,True):
                values = metric_samples.series(n,trigger,n)
                if shape in ("delta","event","window","progress"):
                    self.assertEqual(values,sorted(values),n)
                if n in checks.FLAGS:
                    self.assertLessEqual(set(values),{0,1},n)
        self.assertEqual(checks.shift([1]*20+[5]*6+[1]*4,"high"),("high",1,20,25))
        self.assertIsNone(checks.shift([1]*20+[5]*2+[1]*8,"high"))
        self.assertIsNone(checks.shift([1]*20+[5,0]*5,"both"))

    def test_state_and_unit_guards(self):
        def evaluate(metric,values,**labels):
            return checks.evaluate(metric,[dict(labels=labels,timestamp_ms=i*1000,value=v)
                                           for i,v in enumerate(values)],1000*(len(values)-1),1000)["status"]
        self.assertEqual(evaluate("node_load1",[1]*18+[9]*3),"unknown")
        self.assertEqual(evaluate("node_disk_read_bytes_total",list(range(23))),"unknown")
        self.assertEqual(evaluate("npu_chip_info_link_status",[1,-1]),"unknown")
        self.assertEqual(evaluate("node_cpu_seconds_total",[1,4,5],mode="idle"),"unknown")
        self.assertEqual(evaluate("kube_node_status_condition",[1]*3,condition="Ready",status="unknown"),"unknown")
        self.assertEqual(evaluate("kube_node_status_condition",[1]*3,condition="DiskPressure",status="true"),"candidate")
        self.assertEqual(evaluate("kube_pod_status_ready",[1,1,0],condition="false"),"not_met")
        self.assertEqual(evaluate("kube_pod_container_status_restarts_total",[4,0,2]),"unknown")
        self.assertEqual(evaluate("kubelet_volume_stats_available_bytes",[0]),"candidate")
