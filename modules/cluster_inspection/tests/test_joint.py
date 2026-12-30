from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_inspection.lab import joint_incident as demo
from modules.cluster_inspection.src import batch, rules, service
from modules.cluster_inspection.tests.test_report import tables


class JointTests(unittest.TestCase):
    def setUp(self):
        self.data = demo.config()
        self.item = self.data["plans"][0]

    def test_mixed_incident(self):
        info, groups, html = demo.replay()
        self.assertEqual(info["groups"],4)
        self.assertEqual(info["related_nodes"],2)
        self.assertEqual(info["impact"],"unconfirmed")
        self.assertEqual(info["gaps"],{})
        self.assertEqual([r["entity"] for r in groups],["sw-1","node-a","node-b","node-c"])
        shared,a,b,c = groups
        self.assertEqual(shared["relation"], "shared")
        self.assertEqual(shared["evidence"][0]["decision"],"recovered")
        self.assertEqual(shared["start_ms"], demo.START*1000+1)
        self.assertEqual(a["relation"],"host")
        self.assertEqual(a["alert"],"matched")
        self.assertEqual([r["ref"] for r in a["evidence"]],["alerts","metric-checks","log-checks"])
        self.assertTrue(a["evidence"][0]["callback"])
        self.assertEqual(a["evidence"][1]["value"],.05)
        self.assertEqual(a["evidence"][2]["count"],12)
        self.assertEqual((b["relation"],b["alert"]), ("attempt","unmatched"))
        self.assertEqual(c["relation"],"other")
        self.assertIn("排除直接归属",html)
        self.assertEqual(len(tables(html)["joint"]),4)
        self.assertNotIn("I/O retry on device",html)

    def test_reordering_groups_does_not_change_findings(self):
        expected,_,_=demo.replay()
        self.item["plan"]["groups"].reverse()
        self.item["log_scan"]["sources"].reverse()
        actual,groups,_=demo.replay(self.data)
        self.assertEqual(expected, actual)
        self.assertEqual(len(groups[1]["evidence"]),3)

    def test_independent_same_node_and_other_job(self):
        policy = self.item["plan"]["policy"]
        policy["alert_rules"][rules.READ_TIME][0]["rule_id"]=999
        info, groups, _ = demo.replay(self.data)
        rows = [r for r in groups if r["entity"]=="node-a"]
        self.assertCountEqual([r["alert"] for r in rows],["matched","unmatched"])
        self.assertEqual(info["groups"],5)
        def different(*args):
            response=demo.alert_query(*args)
            for event in response["dat"]["list"]:
                if event["rule_id"]==100:
                    event["tags"].append("job_uid=foreign")
            return response
        _, groups,_ = demo.replay(alert_fetch=different)
        self.assertTrue(any(g["entity"]=="node-a" and g["relation"]=="other" for g in groups))
        self.assertTrue(all(len(g["evidence"])==1 for g in groups))

    def test_alarm_offline_missing_rule_and_truncated_logs(self):
        self.item["plan"]["groups"][0]["metrics"].append(batch.ERROR_CODE)
        self.item["snapshot"]["capabilities"]["die"].append(batch.ERROR_CODE)
        def fetch(*args):
            data = demo.readings(*args)
            if args[0]=="es" and "aggs" not in args[2]:
                data["hits"]["total"]["value"]=101
            return data
        def unavailable(*args):
            raise TimeoutError()
        info,groups,html=demo.replay(self.data,fetch,unavailable)
        self.assertEqual(info["gaps"]["alerts"],"partial")
        self.assertNotIn("no_rule",info["gaps"])  # Sparse codes are assessed separately.
        self.assertEqual(info["gaps"]["log_pages"],2)
        self.assertEqual(info["alerts"],{"unknown":3})
        self.assertEqual({g["entity"] for g in groups},{"node-a","node-b"})
        self.assertIn("联合诊断缺口",html)
        self.assertIn("不能排除遗漏告警",html)

    def test_no_cross_epoch_transfer(self):
        self.item["workload"]["segments"][0]["start_ms"]=demo.END-270000
        info,groups,_=demo.replay(self.data)
        self.assertEqual(info["gaps"]["history"],"partial")
        self.assertEqual(info["gaps"]["log_checks"],"partial")
        self.assertTrue(all(g["relation"]=="unknown" for g in groups if g["entity"]=="node-a"))

    def test_budget_zero_still_preserves_all_evidence(self):
        self.item["workflow"]["token_budget"]=0
        info,_,html=demo.replay(self.data)
        self.assertEqual(info["multi_source"],1)
        self.assertIn("补证预算不足", html)

    def test_authorization_and_original_evidence(self):
        with TemporaryDirectory() as root:
            path=Path(root)/"registry.json"
            path.write_text(json.dumps(self.data))
            api=service.Inspections(Path(root)/"db","training",path,fetch=demo.readings,
                                    alert_fetch=demo.alert_query,clock=lambda:demo.END/1000)
            try:
                task=api.submit_alert(demo.callback())["task_id"]
            finally:
                api.close()
            diagnosis = api.call(service.DIAGNOSIS, dict(task_id=task), "operator")
            page = diagnosis["node_findings"]
            self.assertLessEqual(len(batch.encode(diagnosis)), 3800)
            hosts = {r["node_uid"]: r for r in page["items"]}
            self.assertEqual(set(hosts), {"node-a", "node-b"})
            self.assertIn("verified_job_host", hosts["node-a"])
            self.assertEqual(hosts["node-a"]["metrics"][0]["unit"], "seconds_per_read")
            self.assertEqual(hosts["node-a"]["logs"][0]["relation"], "host")
            self.assertEqual(hosts["node-a"]["metrics"][0]["device"], "data0")
            follow = dict(task_id=task, ref="node-findings", position=1)
            self.assertEqual(api.call(service.EVIDENCE, follow, "operator")["evidence"]["items"], page["items"][1:])
            with self.assertRaises(service.ToolError):
                api.call(service.EVIDENCE, follow, "other")
            request=dict(task_id=task, ref="joint", position=1)
            with self.assertRaises(service.ToolError):
                api.call(service.EVIDENCE,request,"other")
            result=api.call(service.EVIDENCE, request,"operator")
            for source in result["evidence"]["evidence"]:
                detail=api.call(service.EVIDENCE,dict(task_id=task,ref=source["ref"],position=source["position"]),"operator")
                self.assertIn("node-a",json.dumps(detail))
            with closing(api.connect()) as db, db:
                db.execute("DELETE FROM joint_findings WHERE job=? AND offset=0",(task,))
            with self.assertRaises(service.ToolError) as caught:
                api.report(task,"operator")
            self.assertEqual(caught.exception.status,409)

    def test_same_entity_without_alert_requires_rule_and_time(self):
        # A site rule refers to both host-level observations. The original
        # disk-specific series must remain separate even on the same host.
        plan = self.item["plan"]
        plan["groups"].append(dict(inventory=[dict(node_uid="node-a")], metrics=[rules.CPU_WAIT]))
        inventory = self.item["snapshot"]
        inventory["capabilities"]["host"] = [rules.CPU_WAIT]
        inventory["assets"].append(dict(profile="host", labels=dict(node_uid="node-a")))
        plan["policy"]["thresholds"][rules.CPU_WAIT] = dict(op="gt",limit=.1,consecutive=1)
        plan["policy"]["alert_rules"][rules.CPU_WAIT] = [dict(source="TRAINING/7/9",rule_id=900)]
        self.item["log_scan"]["sources"][0]["rules"][0]["alerts"][0]["rule_id"]=900
        for early in (False, True):
            def series(*args):
                response=demo.readings(*args)
                for row in response.get("data",{}).get("result",[]):
                    if row["metric"]["__name__"]==rules.CPU_WAIT:
                        row["values"]=[[demo.START+10+i*15,str(i*5)] for i in range(20)] if early else [
                            [demo.END//1000-10,"0"],[demo.END//1000,"5"]]
                return response
            _,groups,_=demo.replay(self.data, series)
            unmatched=[g for g in groups if g["entity"]=="node-a" and g["alert"]=="unmatched"]
            self.assertEqual(len(unmatched), 1 if early else 2)
            self.assertEqual(sum(len(g["evidence"]) for g in unmatched),2)

    def test_unmatched_device_and_log_are_retained(self):
        self.item["plan"]["policy"]["alert_rules"][rules.CHIP] = [dict(source="TRAINING/7/9",rule_id=500)]
        def chip(*args):
            response=demo.readings(*args)
            for row in response.get("data",{}).get("result",[]):
                labels=row["metric"]
                if labels["__name__"]==rules.CHIP and labels["node_uid"]=="node-b":
                    row["values"][-1][1]="0"
            return response
        info,groups,_=demo.replay(self.data,chip)
        self.assertEqual(info["alerts"]["unmatched"],2)
        self.assertCountEqual([g["relation"] for g in groups if g["entity"]=="node-b"], ["attempt","allocated"])
        self.assertEqual(info["related_nodes"],2)
