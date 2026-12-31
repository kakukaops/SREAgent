import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from modules.cluster_inspection.lab.fleet_budget import fixture, plan_for
from modules.cluster_inspection.src import fleet, rules, service

END = 1767225900000
HISTORY = END - 400000
LOAD = "node_load1"
RATE = "node_disk_read_bytes_total"


def registry():
    plan = plan_for(6)
    plan.update(max_gap_ms=10000,reference_groups=[],groups=[])
    for metric, keys, delta, direction in [
        (LOAD,{},5,"high"),(rules.READ_TIME,{"device":"sda"},.005,"high"),
        (RATE,{"device":"sda"},10,"low")]:
        objects = [dict(node_uid=f"node-{i}",**keys) for i in range(6)]
        names = [metric,rules.READS] if metric==rules.READ_TIME else [metric]
        plan["groups"].append(dict(inventory=objects,metrics=names))
        plan["reference_groups"].append(dict(metric=metric,revision="lab-1",cohort="worker-nvme",
            minimum_change=delta,objects=objects,verified=True,direction=direction,period_ms=10000,
            valid_from_ms=HISTORY-830000,valid_to_ms=END+1,from_ms=HISTORY-830000,until_ms=HISTORY,exclude=[]))
    return dict(namespace="lab",plans=[dict(users=["operator"],plan=plan,verified_prom=True,budget={})])


def fetch(source,path,fields,timeout):
    result = fixture(set())(source,path,fields,timeout)
    if source=="prom":
        t = int(float(fields["time"]))
        for row in result["data"]["result"]:
            bad = t==END//1000 and row["metric"].get("node_uid")=="node-0"
            name = row["metric"]["__name__"]
            inc = {rules.READS:100,rules.READ_TIME:1.8 if bad else .2,RATE:200 if bad else 800}
            row["values"] = [[t-10*i, str(inc[name]*(100-i) if name in inc else 30 if bad else 8)]
                             for i in reversed(range(31 if t==END//1000 else 84))]
    return result


class References(TestCase):
    def setUp(self):
        self.config=registry()
        self.plan=self.config["plans"][0]["plan"]
        self.groups=self.plan["reference_groups"]

    def inspect(self,read=fetch,**budget):
        return fleet.inspect_fleet(self.plan,fetch=read,trusted_prom=True,budget=fleet.Budget(**budget))

    def test_constant_window_and_report(self):
        reg = service.validate_registry(self.config,"lab")["fleet-001"]
        self.assertEqual(reg[4]["history_request_cap"],4)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"plan.json"
            path.write_text(json.dumps(self.config))
            api=service.Inspections(Path(tmp)/"db","lab",path,fetch=fetch)
            try:
                task=api.call(service.START,dict(plan_id="fleet-001"),"operator")["task_id"]
            finally:
                api.close()
            result=api.call(service.SUMMARY,dict(task_id=task),"operator")
            self.assertEqual(result["state"],"completed",result)
            self.assertEqual(result["metric_checks"]["outcomes"]["candidate"],3)
            info=result["summary"]["baseline"]
            self.assertEqual(info["counts"],{"dual":3,"no_persistent_shift":15})
            self.assertEqual(info["candidate_nodes"],1)
            self.assertIn("device=sda",api.report(task,"operator").decode())

    def test_exclusion_and_budget(self):
        self.groups[1]["exclude"]=[[HISTORY-70000,HISTORY]]
        self.assertEqual(self.inspect()["baseline"]["issues"],{"insufficient_history":6})
        calls=[]
        def read(*args):
            calls.append(args[0])
            return fetch(*args)
        info=self.inspect(read,prom_requests=4)
        self.assertEqual(calls.count("prom"),4)
        self.assertEqual(info["baseline"]["issues"],{"history_request_limit":18})

    def test_incomplete_or_reset(self):
        def read(*args):
            result=fetch(*args)
            if args[0]=="prom" and int(float(args[2]["time"]))==HISTORY//1000:
                if args[2]["query"].startswith(LOAD):
                    result["partial"]=True
                if args[2]["query"].startswith(rules.READS):
                    for row in result["data"]["result"]:
                        for i,p in enumerate(row["values"]):
                            p[1]=str(100-i)
            return result
        info=self.inspect(read)["baseline"]
        self.assertEqual(info["counts"]["dual"],1)
        self.assertEqual(info["counts"]["unknown"],12)

    def test_invalid_members_and_scope(self):
        for update in (dict(verified=False),dict(until_ms=END),dict(objects=[dict(node_uid="outside")]),
                       dict(objects=[dict(node_uid="node-1")]*2),dict(direction="low")):
            with self.subTest(update=update),self.assertRaises(ValueError):
                self.plan["reference_groups"]=[dict(self.groups[0],**update)]
                self.inspect(lambda *args:self.fail("early query"))

    def test_all_registered_transforms(self):
        from modules.cluster_inspection.lab.metric_samples import identity_for, series
        from modules.cluster_inspection.src import batch, catalog_checks, references
        from modules.cluster_inspection.src.inspection_catalog import catalog
        supported=[c for c in catalog() if references.method(c.name)]
        self.assertEqual(len(supported),87)
        for field in supported:
            name=field.name
            with self.subTest(name=name):
                labels=identity_for(field,"sample")
                parent=references.owner(labels)[0]
                objects=[dict(labels,**{parent:f"object-{i}"}) for i in range(6)]
                direction=references.method(name).split("_")[-1]
                spec=dict(self.groups[0],metric=name,objects=objects,
                          direction="low" if direction=="low" else "high")
                names=references.inputs(name)
                plan=dict(self.plan,groups=[dict(metrics=names,inventory=objects)],reference_groups=[spec])
                def read(source,path,fields,timeout):
                    data=fixture(set())(source,path,fields,timeout)
                    if source=="prom":
                        end=int(float(fields["time"]))
                        for row in data["data"]["result"]:
                            key=row["metric"]["__name__"]
                            key=name if name in catalog_checks.INDEXED else key
                            sample=series(key,False,name)
                            delta=sample[1]-sample[0]
                            n=84 if end==HISTORY//1000 else 30
                            if key==catalog_checks.LAST_STEP:
                                row["values"]=[[end-10*i,str(end-10*i)] for i in reversed(range(n))]
                                continue
                            row["values"]=[[end-10*(n-1-i),str(sample[0]+(i*delta if key in batch.METRICS and
                                            (batch.METRICS[key].kind=="累计" or key in rules.PRESSURE or
                                             key in rules.DENOMINATORS or key in catalog_checks.COUNTERS or
                                             key in rules.RATIOS) else 0))] for i in range(n)]
                    return data
                result=fleet.inspect_fleet(plan,fetch=read,trusted_prom=True)
                self.assertEqual(result["baseline"]["counts"],{"no_persistent_shift":6},result["baseline"])

    def test_tolerance_uses_real_time_and_no_substitution(self):
        from modules.cluster_inspection.src import references
        stamps=[7000,16900,27000,36900]
        series=[[dict(timestamp_ms=t,value=i*100) for i,t in enumerate(stamps)]]
        self.assertIsNone(references.values(RATE,series,37000,10000,4,0,10200))
        values=references.values(RATE,series,37000,10000,4,150,10200)
        self.assertAlmostEqual(values[0],100/9.9)
        self.assertIsNone(references.values(RATE,series,37000,10000,4,150,10000))
        self.groups[0]["tolerance_ms"]=5000
        with self.assertRaises(ValueError):
            self.inspect()

    def test_history_uses_nightingale_mapping(self):
        from unittest.mock import patch
        item=self.config["plans"][0]
        item["nightingale"]={"prom":41,"es":42}
        self.plan["reference_groups"]=self.groups[:1]
        self.plan["groups"]=self.plan["groups"][:1]
        item["site_mapping"]=dict(revision="lab-v2",labels=dict(node_uid="host",cluster_id="cluster",source="source"),
                                  metrics={LOAD:dict(name="site_load")},logs=None)
        sent=[]
        def mapped(source,url,fields,timeout,headers):
            self.assertIn("/proxy/41/api/v1/query",url)
            self.assertIn("site_load{",fields["query"])
            sent.append(fields["time"])
            result=fetch(source,url,fields,timeout)
            for row in result["data"]["result"]:
                row["metric"]["source"]="synthetic"
                row["values"]=[[t,"30" if row["metric"]["host"]=="node-0" and int(float(fields["time"]))==END//1000 else "8"]
                               for t,_ in row["values"]]
            return result
        with TemporaryDirectory() as tmp,patch("modules.cluster_inspection.src.batch.post_query",mapped):
            path=Path(tmp)/"registry.json"
            path.write_text(json.dumps(self.config))
            api=service.Inspections(Path(tmp)/"db","lab",path)
            try:
                task=api.call(service.START,dict(plan_id="fleet-001"),"operator")["task_id"]
            finally:
                api.close()
            summary=api.call(service.SUMMARY,dict(task_id=task),"operator")
            self.assertEqual(summary["summary"]["baseline"]["counts"]["dual"],1)
            self.assertEqual(len(sent),2)

    def test_site_mapping_required_for_synthetic_application(self):
        plan=self.plan
        name="sre_training_step_duration_seconds"
        objects=[dict(namespace="lab",run_id=f"r{i}") for i in range(6)]
        plan.update(source="customer_observed",groups=[dict(metrics=[name],inventory=objects)],
                    reference_groups=[dict(self.groups[0],metric=name,objects=objects)])
        result=self.inspect(lambda *args:self.fail("unmapped source queried"))
        self.assertEqual(result["baseline"]["history_requests"],0)
        self.assertEqual(result["baseline"]["counts"],{"unknown":6})
