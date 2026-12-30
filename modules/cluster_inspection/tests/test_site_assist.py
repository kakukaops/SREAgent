import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from modules.cluster_inspection.src import batch, history, rules, service, site_assist as assist

FIXTURE=Path(__file__).resolve().parents[3]/"deploy/site-assist"


class FieldTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.src=self.root/"inputs"
        shutil.copytree(FIXTURE,self.src)
        self.cfg=history.load(self.src/"site.json")

    def run_tool(self,mode,stage="pilot"):
        (self.src/"site.json").write_text(json.dumps(self.cfg))
        return assist.run(mode,self.src,self.root/stage,stage)

    def test_discovery_reads_only_proxy_and_reports_missing_keys(self):
        urls=[]
        class Reply:
            status=200
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def open(self,request,timeout):
                urls.append(request.full_url)
                self.url=request.full_url
                return self
            def read(self,n):
                if self.url.endswith("_mapping"):
                    return b'{"training-raw":{"mappings":{"properties":{"host":{"properties":{"name":{"type":"keyword"}}}}}}}'
                names=["site_chip_fault"] if "__name__" in self.url else ["instance","cluster","die"]
                return json.dumps(dict(status="success",data=names)).encode()
        with patch.object(assist,"build_opener",return_value=Reply()):
            result=self.run_tool("discover")
        self.assertEqual(result["fields"],1)
        self.assertIn("/api/n9e/proxy/7/api/v1/label/__name__/values?",urls[0])
        self.assertIn("/api/n9e/proxy/9/training-raw/_mapping",urls[-1])
        self.assertIn("缺标签 origin",(self.root/"pilot/mapping.html").read_text())
        self.assertIn("host.name",(self.root/"pilot/fields.html").read_text())

    def test_staging_and_roundtrip(self):
        for i,stage in enumerate(("pilot","rack","all"),1):
            preview=self.run_tool("build",stage)
            self.assertEqual(preview["expected_pairs"],18)
            self.assertEqual(preview["planned_pairs"],6*i)
            self.assertEqual(preview["unmapped"],i)
        reg=history.load(self.root/"all/candidate.json")
        site=reg["plans"][0]["site_mapping"]
        keys=["cluster_id","node_uid","vdie_id"]
        targets=[dict(cluster_id="sample-a3",node_uid="uid-a",vdie_id="0")]
        def backend(source,path,query,timeout):
            self.assertIn('instance="192.0.2.1:9100"',query["query"])
            labels=dict(__name__="site_chip_fault",origin="synthetic",die="0",instance="192.0.2.1:9100",cluster="sample-a3")
            return dict(status="success",data=dict(resultType="matrix",result=[
                dict(metric=labels,values=[[1767225899,"1"]])]))
        plan=dict(reg["plans"][0]["plan"],metrics=[rules.CHIP],_site=site)
        import time
        metric,=batch.read_metrics(plan,keys,targets,backend,True,time.monotonic()+10)
        self.assertEqual(metric["signals"][0]["labels"],targets[0])
        alias=site["node_aliases"]
        alias["until_ms"]=plan["end_ms"]
        with self.assertRaises(ValueError):
            service.validate_registry(reg,"training")

    def test_alias_conflict_and_overwrite(self):
        self.run_tool("match")
        with self.assertRaises(FileExistsError):
            self.run_tool("match")
        with (self.src/"nodes.csv").open("a") as f:
            f.write("uid-d,new-host,192.0.2.1\n")
        with self.assertRaises(ValueError):
            self.run_tool("build","all")

    def test_kubernetes_export(self):
        nodes=[dict(metadata=dict(uid="uid-"+c,name=f"worker-0{i}"),
                    status=dict(addresses=[dict(type="InternalIP",address=f"192.0.2.{i}")]))
               for i,c in enumerate("abc",1)]
        (self.src/"nodes.csv").rename(self.src/"nodes.csv.old")
        (self.src/"nodes.json").write_text(json.dumps(dict(items=nodes)))
        pod=dict(metadata=dict(uid="pod-a",name="worker",namespace="training"),spec=dict(nodeName="worker-01"))
        (self.src/"pods.json").write_text(json.dumps(dict(items=[pod])))
        self.run_tool("build")
        self.assertIn("pod-a",(self.root/"pilot/inventory.html").read_text())
        pod["metadata"]["namespace"]="other"
        (self.src/"pods.json").write_text(json.dumps(dict(items=[pod])))
        with self.assertRaises(ValueError):
            self.run_tool("build","rack")

    def test_logs_reject_missing_evidence(self):
        rows=(self.src/"raw.jsonl").read_text().splitlines()
        original=json.loads(rows[3])
        for k in ("maintenance","event","host"):
            rows.append(json.dumps({a:b for a,b in original.items() if a!=k}))
        rows.append(json.dumps(dict(original,message="unseen log")))
        (self.src/"raw.jsonl").write_text("\n".join(rows[1:]))
        result=self.run_tool("logs")
        self.assertEqual(result["accepted"],dict(log=1,heartbeat=8))
        self.assertEqual(result["missing_node_streams"],1)
        self.assertEqual(sum(result["rejected"].values()),4)
        self.assertFalse(result["complete"])
        self.assertNotIn("1100",(self.root/"pilot/normalized.jsonl").read_text())

    def test_bounded_probe_uses_proxy_and_reports_gaps(self):
        self.cfg["source"]="customer_observed"
        self.cfg["verified_prom"]=True
        self.run_tool("build")
        calls=[]
        def read(source,url,fields,timeout,headers):
            calls.append(url)
            if source=="es":
                return dict(timed_out=False,_shards=dict(total=1,successful=1,failed=0),
                            hits=dict(total=dict(value=0,relation="eq"),hits=[]))
            name=fields["query"].split("{")[0]
            labels=dict(__name__=name,cluster="sample-a3",origin="customer_observed",instance="192.0.2.1:9100")
            if 'die=' in fields["query"]:
                labels["die"]="0"
            if 'device=' in fields["query"]:
                labels["device"]="nvme0n1"
            return dict(status="success",data=dict(resultType="matrix",result=[
                dict(metric=labels,values=[[1767225899,"1"]])]))
        with patch.object(batch,"post_query",read):
            result=assist.run("probe",self.root/"pilot",self.root/"probe")
            self.assertEqual(len(calls),6)
            self.assertEqual(result["unresolved"],1)
            self.assertEqual(result["event_query"],"complete")
            self.run_tool("build","rack")
            with self.assertRaises(ValueError):
                assist.run("probe",self.root/"rack",self.root/"wide")
            self.assertEqual(len(calls),6)

    def test_existing_roster(self):
        nodes=[dict(metadata=dict(uid="uid-"+c,name=f"worker-0{i}"),
                    status=dict(addresses=[dict(type="InternalIP",address=f"192.0.2.{i}")]))
               for i,c in enumerate("abc",1)]
        pod=dict(metadata=dict(uid="pod-a",name="worker",namespace="training"),spec=dict(nodeName="worker-01"))
        (self.src/"pods.json").write_text(json.dumps(dict(items=[pod])))
        roster=dict(scope=dict(namespace="training",source="synthetic",cluster_id="sample-a3",inventory_revision="lab-v1"),
                    members=[dict(node_uid="uid-a",pod_uid="pod-a",vdie_id="0")])
        history.publish(self.src/"observation.json",dict(roster=roster,roster_id=history.digest(roster),
                        started_us=1767225601000000,observed_us=1767225602000000))
        self.cfg["roster_profile"]="die"
        with self.assertRaises(ValueError):
            self.run_tool("build","rack")
        (self.src/"assets.csv").write_text("profile,host,device\ndisk,worker-01,nvme0n1\n")
        self.assertEqual(self.run_tool("build")["planned_pairs"],6)
