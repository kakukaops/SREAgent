from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from types import SimpleNamespace
from urllib.parse import urlsplit
from modules.cluster_view.src import api
from modules.simulation.src.inspection_live import InspectionSimulation
from modules.simulation.src import inspection_data as sim


class ViewTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runtime=InspectionSimulation(Path(tmp.name))
        self.inv=api.inventory()
        self.control=self.runtime.control

    def query(self,resource="state",**kw):
        status,out=api.query(resource,dict(version=self.inv.version,**kw),self.runtime,None)
        self.assertEqual(status,200)
        return out

    def test_scenes(self):
        count={"switch-fault":3,"ub-shared":6,"nfs":2,"mixed":2,"codes":2,"healthy":0}
        links={"roce-link","optics","switch-fault","lingqu-fault","electrical","ub-shared","codes"}
        self.assertEqual(len(sim.SCENES),26)
        for scene in sim.SCENES:
            with self.subTest(scene=scene):
                self.control.inject(scene)
                before=self.control.read()
                items=self.query(mode="live")["items"]
                self.assertEqual(self.control.read(),before)
                self.assertEqual(len(items),count.get(scene,1))
                edges=[i["edge"] for i in items if "edge" in i]
                self.assertEqual(bool(edges),scene in links)
                if scene=="ub-shared":
                    self.assertEqual(len({e["right"]["device"] for e in edges}),1)
                    self.assertEqual(len({e["id"] for e in edges}),3)
                    self.assertEqual({e["plane"] for e in edges},{4})
                if scene=="ecc":
                    self.assertEqual(items[0]["node"],sim.NODES[0])
                    self.assertTrue(items[0]["obj"].endswith("/npu-0"))
                if scene=="mixed":
                    self.assertEqual([i["node"] for i in items],list(sim.NODES[:2]))
                self.control.inject("healthy")
                self.assertFalse(self.query(mode="live")["items"])
        self.control.status(False)
        self.assertFalse(self.query(mode="live")["running"])

    def test_isolation(self):
        self.assertFalse(self.query(mode="inspection")["items"])
        data=dict(start_ms=1,end_ms=2,coverage="partial",joint={},by_node={})
        self.runtime.results.data=data
        self.assertIn("不符",self.query(mode="inspection")["title"])
        data.update(view_identity=dict(sim.JOB,cluster_id=sim.CLUSTER,source="synthetic",
                                       topology_version=self.inv.version))
        port=sim.fabric.access()[0,0]
        def fact(labels):
            return dict(entity=sim.NODES[0],entity_type="node_uid",relation="host",evidence=[
                dict(binding=labels,decision="signal",ref="metric-checks",position=0,
                     name="ecc",start_ms=1,end_ms=2)])
        data.update(facts=[fact({}),fact({"vdie_id":"0"}),fact({"vdie_id":"42"}),
                           fact(dict(switch_uid=port.device,port=port.port))])
        first=self.query(mode="inspection")
        self.assertNotIn("scene",first)
        self.assertEqual([i["obj"] for i in first["items"]],[
            sim.NODES[0],self.inv.hosts[sim.NODES[0]]+"/npu-0",None,self.inv.endpoints[port.identity]])
        self.control.inject("switch-fault")
        self.runtime.control=None
        self.assertEqual(first["items"],self.query(mode="inspection")["items"])
        data["view_identity"]["attempt_id"]="wrong"
        self.assertEqual(self.query(mode="inspection")["items"],[])

    def test_routes(self):
        self.assertEqual(self.query("search",q=sim.NODES[0])["ids"],[sim.NODES[0]])
        self.assertEqual(self.query("detail",id=sim.NODES[0])["total"],8)
        self.assertEqual(api.query("state",dict(version="old",mode="live"),None,None)[0],409)
        handler=Mock()
        handler.server=SimpleNamespace(local_demo=False,admin=SimpleNamespace(simulation=self.runtime,nightingale_url=None))
        from modules.admin.src.profile_admin import Handler
        handler.path="/cluster-view.html"
        Handler.do_GET(handler)
        self.assertEqual(handler.json_response.call_args.args[0],404)
        handler.server.local_demo=True
        for path,code in [("detail?id=missing",404),("state?mode=wrong",400),
                          ("state?mode=live&mode=inspection",400),("state?mode=live",200)]:
            api.serve(handler,urlsplit(api.PREFIX+path+"&version="+self.inv.version))
            self.assertEqual(handler.json_response.call_args.args[0],code)
