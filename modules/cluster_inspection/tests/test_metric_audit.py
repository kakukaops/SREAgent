"""Unalerted anomalies, coverage and negative controls through the registered job service."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_inspection.lab import metric_incident as demo
from modules.cluster_inspection.lab.fleet_budget import fixture
from modules.cluster_inspection.src import batch, fleet, policy, rules, service
from modules.cluster_inspection.tests.test_alerts import event, fixture as alerts
from modules.observability.src.npu_metric_catalog import BY_KEY


class IncidentTests(unittest.TestCase):
    def setUp(self):
        self.config = demo.config()
        self.item = self.config["plans"][0]
        self.plan, self.snap = self.item["plan"], self.item["snapshot"]

    def test_five_findings_and_not_comparable_control(self):
        result, checks, html = demo.replay(self.config)
        audit = result["metric_checks"]
        self.assertEqual(audit["alerts"], {"unmatched":5})
        self.assertEqual((audit["expected"], audit["observed"], audit["judged"]), (38,38,24))
        self.assertEqual(audit["outcomes"], dict(signal=1, candidate=4, support=13, normal_samples=19, unknown=1))
        self.assertCountEqual([r["metric"] for r in checks if r["alert"]=="unmatched"], demo.MAPPED)
        self.assertEqual([r["reason"] for r in checks if r["decision"]=="unknown"], ["load_unverified"])
        self.assertIn("有效判定 24",html)
        self.assertIn("已查范围内未匹配 5",html)
        self.assertIn("baseline-000001",html)
        self.assertEqual(result["summary"]["signal_nodes"], 1)
        self.assertEqual(result["summary"]["policy"]["example_position"], 23)

    def test_exact_source_metric_time_and_identity(self):
        ecc = event(1, demo.END//1000-10, rule_id=102, tags=["cluster_id=lab-a3","node_uid=node-0001","vdie_id=0"])
        for changes, state in [
            ({}, "matched"), (dict(rule_id=103), "unmatched"),
            (dict(tags=["cluster_id=lab-a3","node_uid=node-0001"]), "unknown"),
            (dict(tags=["cluster_id=lab-a3","node_uid=node-0001","vdie_id=1"]), "unmatched"),
        ]:
            with self.subTest(state=state):
                _,checks,_ = demo.replay(self.config, alert_query=alerts([dict(ecc,**changes)],[]))
                self.assertEqual(next(r for r in checks if r["decision"]=="signal")["alert"], state)
                self.assertEqual(sum(r["alert"]=="matched" for r in checks), int(state=="matched"))
        ended = dict(ecc, first_trigger_time=demo.END//1000-50, trigger_time=demo.END//1000-50,
                     is_recovered=1,recover_time=demo.END//1000-15,last_eval_time=demo.END//1000-15)
        result,_,_ = demo.replay(self.config, alert_query=alerts([], [ended]))
        self.assertEqual(result["metric_checks"]["alerts"], {"unmatched":5})

    def test_coverage_or_mapping_missing_never_implies_unalerted(self):
        def down(*args):
            raise TimeoutError()
        result,_,_ = demo.replay(self.config,alert_query=down)
        self.assertEqual(result["metric_checks"]["alerts"], {"unknown":5})
        del self.plan["policy"]["alert_rules"][demo.FREQ]
        result,_,_ = demo.replay(self.config)
        self.assertEqual(result["metric_checks"]["alerts"], {"unknown":1,"unmatched":4})
        self.plan["policy"]["alert_rules"][rules.CPU_WAIT][0]["source"]="OTHER/7/9"
        with self.assertRaises(ValueError):
            service.validate_registry(self.config,"training")

    def test_inventory_includes_unconnected_and_unplanned(self):
        self.snap["capabilities"]["host"].append("node_load1")
        self.snap["capabilities"]["die"].append(rules.NETWORK)
        result,checks,html = demo.replay(self.config)
        audit = result["metric_checks"]
        self.assertEqual(result["summary"]["coverage"], "partial")
        self.assertEqual(audit["expected"], 46)
        self.assertEqual(audit["readings"], {"observed":38,"not_connected":1,"unplanned":7})
        self.assertIn("未接入", html)
        self.assertEqual(sum(v["reading"]=="not_connected" for v in checks), 1)

    def test_query_errors_and_sparse_codes(self):
        names = [BY_KEY["voltage"].official,batch.ERROR_CODE]
        self.plan["groups"][0]["metrics"].extend(names)
        self.snap["capabilities"]["die"].extend(names)
        def fetch(source,path,fields,timeout):
            if source=="prom":
                metric = fields["query"].split("{")[0]
                if metric == rules.CPU_WAIT:
                    raise TimeoutError()
                if metric in names:
                    return fixture(set())(source,path,fields,timeout)
                if metric == rules.READ_TIME:
                    return dict(status="success",data=dict(resultType="matrix",result=[]))
            return demo.fetch(source,path,fields,timeout)
        result,checks,_=demo.replay(self.config,query=fetch)
        audit = result["metric_checks"]
        self.assertEqual(audit["readings"]["failed"],1)
        self.assertEqual(audit["readings"]["missing"],1)
        self.assertNotIn("no_rule", audit["outcomes"])
        self.assertEqual(sum(c["metric"]==batch.ERROR_CODE and c["decision"]=="support" for c in checks),7)
        self.assertEqual(sum(c["metric"]==names[0] and c["decision"]=="unknown" for c in checks),7)
        self.assertEqual(sum(audit["outcomes"].values()), len(checks))

    def test_spurious_signals_with_untrusted_data_or_reset_are_not_counted(self):
        self.item["verified_prom"]=False
        result,_,_=demo.replay(self.config)
        self.assertEqual(result["metric_checks"]["judged"], 0)
        self.item["verified_prom"]=True
        def fetch(*args):
            data=demo.fetch(*args)
            for r in data.get("data",{}).get("result",[]):
                name=r["metric"]["__name__"]
                if name==rules.ECC_DOUBLE:
                    r["values"][0][1]="10"
                if name in (rules.TX_PACKETS,rules.READS):
                    for point in r["values"]:
                        point[1]="1"
            return data
        result,checks,_=demo.replay(self.config, query=fetch)
        self.assertEqual(result["metric_checks"]["alerts"], {"unmatched":2})
        self.assertEqual(sum(r["reason"]=="counter_decreased" for r in checks), 7)
        self.assertEqual(sum(r["reason"]=="zero_denominator" for r in checks), 8)
        self.assertEqual(sum(r["reason"]=="denominator_not_advancing" for r in checks), 8)

    def test_coincident_rules_do_not_double_count(self):
        self.plan["policy"]["thresholds"][demo.FREQ]=dict(op="lt",limit=1400,consecutive=3)
        result,checks,_=demo.replay(self.config)
        self.assertEqual(result["metric_checks"]["alerts"], {"unmatched":5})
        self.assertEqual(next(r["decision"] for r in checks if r["metric"]==demo.FREQ
                              and r["labels"]["node_uid"]=="node-0006"),"unknown")

    def test_positions_are_scoped_and_chunked(self):
        from modules.cluster_inspection.lab.fleet_budget import plan_for
        plan=plan_for(40)
        self.item.clear()
        self.item.update(users=["operator"],plan=plan,budget={},verified_prom=True)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"reg"
            path.write_text(json.dumps(self.config))
            api=service.Inspections(Path(tmp)/"db","training",path,fetch=fixture(set()))
            try:
                task=api.call(service.START,dict(plan_id=plan["inspection_id"]),"operator")["task_id"]
            finally:
                api.close()
            query=dict(task_id=task,ref="metric-checks",position=319)
            result=api.call(service.EVIDENCE,query,"operator")
            self.assertEqual(result["matches"],320)
            self.assertNotIn("next_position", result)
            for q, user in [(dict(query, position=320),"operator"), (query,"other")]:
                with self.assertRaises(service.ToolError):
                    api.call(service.EVIDENCE,q,user)


class ExtraRuleTests(unittest.TestCase):
    def measure(self, target, values, *, limit=0, op="gt", consecutive=1, inventory=None):
        p=demo.config()["plans"][0]["plan"]
        del p["baseline"]
        p["groups"]=[dict(inventory=[inventory or dict(node_uid="n",vdie_id="0")], metrics=list(values))]
        p["policy"]=dict(revision="test", thresholds={target:dict(op=op,limit=limit,consecutive=consecutive)})
        def fetch(*args):
            body=fixture(set())(*args)
            for r in body.get("data",{}).get("result",[]):
                seq=values[r["metric"]["__name__"]]
                r["values"]=[[demo.END//1000-(len(seq)-1-i)*15,str(v)] for i,v in enumerate(seq)]
            return body
        rows=[]
        fleet.inspect_fleet(p,fetch=fetch,emit=rows.append,trusted_prom=True)
        return next(e for r in rows for e in r.get("metrics",[]) if e["metric"]==target)["resources"][0]["threshold"]

    def test_expected_state_hbm_and_optics(self):
        for metric in policy.FLAGS:
            self.assertEqual(self.measure(metric,{metric:[0]},op="ne",limit=1)["status"],"candidate")
            self.assertEqual(self.measure(metric,{metric:[2]},op="ne",limit=1)["status"],"unknown")
        used,total=rules.HBM_USED,rules.HBM_TOTAL
        self.assertEqual(self.measure(used,{used:[90],total:[100]},op="ge",limit=90)["value"],90)
        for capacity in ([0],[80]):
            self.assertEqual(self.measure(used,{used:[90],total:capacity})["status"],"unknown")
        self.assertEqual(self.measure(used,{used:[90]})["status"],"unknown")
        temp=rules.OPTICAL[0]
        self.assertEqual(self.measure(temp,{temp:[95],rules.PRESENT:[0]})["status"],"unknown")
        self.assertEqual(self.measure(temp,{temp:[95],rules.PRESENT:[1]})["status"],"candidate")
        power=policy.SWITCH_OPTICAL
        kwargs=dict(op="lt",limit=-15, inventory=dict(switch_uid="sw",port="p",lane="1"))
        self.assertEqual(self.measure(power,{power:[-10]},**kwargs)["status"],"not_met")
        self.assertEqual(self.measure(power,{power:[-20]},**kwargs)["status"],"candidate")

    def test_current_counts_are_delta_only(self):
        for metric in policy.COUNTS:
            for seq,state in (([10,10],"not_met"),([10,11],"candidate"),([10,0,1],"unknown")):
                with self.subTest(metric=metric, seq=seq):
                    self.assertEqual(self.measure(metric,{metric:seq})["status"],state)

    def test_remaining_gauges_and_optional_delta_thresholds(self):
        for key, value, limit, op in (("processes", 3, 4, "ne"), ("voltage", .7, .8, "lt"),
                                      ("hbm_total_mb", 8192, 16384, "ne"), ("hbm_util", 90, 90, "ge")):
            metric = BY_KEY[key].official
            with self.subTest(key=key):
                self.assertEqual(self.measure(metric, {metric:[value]}, limit=limit, op=op)["status"], "candidate")
        for name in rules.OPTICAL:
            with self.subTest(metric=name):
                self.assertEqual(self.measure(name, {name:[2], rules.PRESENT:[1]})["status"],"candidate")
        for name in policy.DELTAS:
            with self.subTest(metric=name):
                labels = dict(switch_uid="sw", port="p") if name == rules.SWITCH_COUNTER else None
                self.assertEqual(self.measure(name, {name:[9,10]},inventory=labels)["value"], 1)
                self.assertEqual(self.measure(name, {name:[9,2]},inventory=labels)["status"], "unknown")

    def test_unaligned_or_missing_retransmission_denominator(self):
        for extra in ({}, {rules.TX_PACKETS:[1,2,3]}, {rules.TX_PACKETS:[100,99]}):
            with self.subTest(extra=extra):
                result=self.measure(rules.RETRIES, {rules.RETRIES:[0,2], **extra})
                self.assertEqual(result["status"],"unknown")
