"""Executable coverage of all inventory definitions, without a live backend."""
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from modules.cluster_inspection.lab.catalog_replay import verify, END, STEP
from modules.cluster_inspection.lab.fleet_budget import fixture
from modules.cluster_inspection.src import catalog_checks as checks, fleet, policy, publication, service


class CatalogChecks(TestCase):
    def test_all_catalog_cases(self):
        cases = verify()
        self.assertEqual(len(cases), 162)
        self.assertEqual(set(cases), {row["metric"] for row in publication.library_rows()})
        self.assertEqual(Counter(trigger[0] for _,trigger,_ in cases.values()),
                         dict(candidate=147, signal=9, support=3, unknown=3))
        for name,(control,trigger,missing) in cases.items():
            with self.subTest(name=name):
                self.assertNotEqual(control,trigger)
                self.assertEqual(missing[0],"not_evaluated")
                self.assertNotIn(trigger[0],{"no_rule","unconfigured"})

    def test_boundaries_and_exclusions(self):
        def call(metric,values,**opts):
            ticks = [dict(timestamp_ms=END-(len(values)-1-i)*STEP,value=v) for i,v in enumerate(values)]
            return checks.evaluate(metric,ticks, END,STEP,**opts)
        self.assertEqual(call("node_load1",[1]*20+[5]*2)["status"],"unknown")
        self.assertEqual(call("node_load1",[1]*20+[1,5,5])["status"],"not_met")
        self.assertEqual(call("node_load1",[1]*19+[7,5,5,5])["status"],"not_met")
        self.assertEqual(call(checks.FREQUENCY,[1600]*20+[800]*3)["reason"],"load_unverified")
        self.assertEqual(call(checks.HCCS,[8,0,9])["status"],"unknown")
        self.assertEqual(call("up",[1,-1])["status"],"unknown")
        self.assertEqual(call(checks.LAST_STEP,[1,1])["status"],"unknown")
        self.assertEqual(call(checks.LAST_STEP,[END/1000-60]*2,step_limit=60000)["reason"],"insufficient_progress_history")

    def test_no_cross_lane_or_simulation_leak(self):
        name = checks.HCCS
        targets = [dict(node_uid="n",vdie_id="0",link=str(i)) for i in (2,3)]
        p = dict(inspection_id="t",cluster_id="lab",start_ms=END-300000,end_ms=END,source="synthetic",
                 max_gap_ms=300000, groups=[dict(inventory=targets,metrics=[name])])
        called = []
        def fetch(source,path,fields,timeout):
            if source=="prom":
                called.append(fields["query"].partition("{")[0])
            return fixture(set())(source,path,fields,timeout)
        result = fleet.inspect_fleet(p, fetch=fetch, trusted_prom=True)
        self.assertCountEqual(called,[name[:-1]+"2",name[:-1]+"3"])
        self.assertEqual(result["target_metric_pairs"],{"observed":2})
        p["groups"][0]["inventory"][0]["link"]="*"
        with self.assertRaises(ValueError):
            fleet.prepare(p,128)
        p.update(source="customer_observed", groups=[dict(inventory=[dict(switch_uid="sw")],
                                                        metrics=["sre_sim_a3_switch_health"])])
        result = fleet.inspect_fleet(p, fetch=fetch, trusted_prom=True)
        self.assertEqual(len(called),2)
        self.assertEqual(result["target_metric_pairs"],{"not_queried":1})

    def test_non_device_targets_and_alert_lookup(self):
        p = dict(inspection_id="test",cluster_id="lab",source="synthetic",start_ms=END-300000,
                 end_ms=END,max_gap_ms=300000,groups=[
                     dict(inventory=[dict(job="exporter",instance="target")],metrics=["up"]),
                     dict(inventory=[dict(namespace="training",run_id="run")],metrics=[checks.LAST_STEP])],
                 progress_limit_ms=60000)
        cfg = dict(namespace="training", plans=[dict(plan=p,users=["ops"],verified_prom=True,budget={})])
        with TemporaryDirectory() as root:
            path = Path(root)/"plans.json"
            path.write_text(json.dumps(cfg))
            def fetch(source,path,fields,timeout):
                self.assertEqual(source,"prom")
                result = fixture(set())(source,path,fields,timeout)
                if fields["query"].startswith(checks.LAST_STEP):
                    result["data"]["result"][0]["values"]=[[END//1000-10,"1"],[END//1000,"1"]]
                return result
            api=service.Inspections(Path(root)/"db","training",path,fetch=fetch)
            try:
                task=api.call(service.START,dict(plan_id="test"),"ops")["task_id"]
            finally:
                api.close()
            result=api.call(service.SUMMARY,{"task_id":task},"ops")
            self.assertEqual(result["metric_checks"]["outcomes"],{"candidate":1,"unknown":1})
            self.assertIn("insufficient_progress_history",api.report(task,"ops").decode())
            self.assertEqual(result["metric_checks"]["finding_nodes"],0)
            self.assertIn("scrape_failed",api.report(task,"ops").decode())
        p["groups"][1]["inventory"][0]["namespace"]="forbidden"
        with self.assertRaises(ValueError):
            service.validate_registry(cfg,"training")

    def test_registered_ledger_matches_every_single_case(self):
        from modules.cluster_inspection.lab.catalog_replay import through_service
        expected = verify()
        for i,mode in enumerate(("control","trigger","missing")):
            with self.subTest(mode=mode):
                actual,replies,html = through_service(mode)
                self.assertEqual(actual,{k:v[i] for k,v in expected.items()})
                self.assertEqual(replies[2]["metric_checks"]["expected"],170)
                self.assertIn("合成回放",html.decode())
                if mode=="trigger":
                    self.assertIn("window_shift_high",html.decode())
                    self.assertGreaterEqual(replies[3]["evidence"]["review"]["reference_count"],20)

    def test_mapped_source_has_to_be_explicit(self):
        name="sre_sim_a3_switch_fan_ok"
        plan=dict(inspection_id="sw",cluster_id="lab",source="customer_observed",max_gap_ms=300000,
                  start_ms=END-300000,end_ms=END,groups=[dict(inventory=[dict(switch_uid="sw")],metrics=[name])])
        site=dict(revision="lab",metrics={name:dict(name="site_fan_ok")},
                  labels=dict(cluster_id="cluster_id",switch_uid="switch_uid",source="source"),logs=None)
        def fetch(source,path,fields,timeout):
            self.assertTrue(fields["query"].startswith("site_fan_ok{"))
            response=fixture(set())(source,path,fields,timeout)
            response["data"]["result"][0]["metric"]["source"]="customer_observed"
            return response
        rows=[]
        fleet.inspect_fleet(plan,site=site,fetch=fetch,trusted_prom=True,emit=rows.append)
        resource=next(r["metrics"][0]["resources"][0] for r in rows if r.get("metrics"))
        self.assertEqual(resource["review"]["reason"],"state_alarm")

    def test_site_limits_for_signed_power_and_fraction(self):
        def policy_for(metric, limit):
            return dict(revision="test-only",thresholds={metric:dict(op="lt",limit=limit,consecutive=1)})
        name="sre_sim_a3_optical_lane_rx_power_dbm"
        policy.validate_site(policy_for(name,-8))
        result=policy.threshold(policy_for(name,-8)["thresholds"][name],name,
                                {"_tail":[(END,-9.0)]},True,STEP,END)
        self.assertEqual(result["status"],"candidate")
        with self.assertRaises(ValueError):
            policy.validate_site(policy_for("sre_sim_a3_switch_memory_utilization_ratio",90))
