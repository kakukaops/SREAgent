"""Die inventory, independent evidence and a two-sided retry exercise."""
from datetime import datetime
from pathlib import Path
import tempfile
import unittest

from modules.cluster_view.src import api, evidence
from modules.cluster_view.src.dual import Dual
from modules.cluster_view.src.inventory import inventory
from modules.cluster_view.src.paths import paths
from modules.simulation.src import inspection_data as sim, inspection_live
from modules.topology.src.n9e_scale import build


class DualTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inv = inventory()
        cls.dual = cls.inv.dual
        cls.obj = list(cls.dual.dies)[-1]

    def test_inventory_and_independent_links(self):
        d = self.dual
        self.assertEqual(len(d.dies), 16*len(sim.NODES))
        self.assertEqual(len(d.links), 17*8*len(sim.NODES))
        self.assertEqual(len(d.endpoints), 2*len(d.links))
        self.assertEqual(len({v["optic"] for v in d.dies.values()}), len(d.by_card))
        for card, (a,b) in d.by_card.items():
            self.assertEqual(d.dies[a]["backup"], b)
            self.assertEqual(d.dies[b]["backup"], a)
            self.assertEqual(d.dies[a]["sio"], d.dies[b]["sio"])
            self.assertEqual(len(d.dies[a]["ub"]), 7)
            self.assertEqual(d.dies[b]["card"], card)
        if sim.fabric.FULL:
            paired = Dual(self.inv,"paired")
            self.assertTrue(all(paired.dies[a]["leaf"] != paired.dies[b]["leaf"]
                                for a,b in paired.by_card.values()))
        with self.assertRaises(ValueError):
            Dual(self.inv,"unknown")

    def test_routes(self):
        a = self.obj
        b = self.dual.dies[a]["backup"]
        c = sim.fabric.HOSTS[-2]+"/npu-0/die-0"
        for src,dst in ((a,b),(b,a)):
            result = paths(self.inv,src,dst,"ub",1)
            self.assertEqual(result["paths"][0][0]["segment"],"sio")
            self.assertEqual(result["forward"],int(src==b))
        peer = self.dual.peer(a)
        self.assertEqual(len(paths(self.inv,a,peer,"roce",1)["paths"]),2)
        for p in range(1,8):
            self.assertFalse(paths(self.inv,a,peer,"ub",p)["paths"])
            rows=paths(self.inv,a,c,"ub",p)["paths"]
            self.assertEqual(len(rows),16)
            for row in rows:
                self.assertEqual((row[0]["left"]["device"],row[-1]["left"]["device"]),(a,c))
                self.assertEqual(row[1]["right"]["target"],row[2]["right"]["target"])
        self.assertFalse(paths(self.inv,a,self.dual.dies[a]["card"],"ub",1)["paths"])

    def test_bindings_without_simulator_state(self):
        d = self.dual.dies[self.obj]
        for k in [d["roce"], *d["ub"].values()]:
            right = self.dual.links[k]["right"]
            labels = dict(switch_uid=right["device"],port=right["port"])
            self.assertEqual(evidence.binding(self.inv,labels,None)[0],k)
            self.assertIsNone(evidence.binding(self.inv,dict(labels,port="absent"),None)[0])
        for v,expected in (("7",d["card"]),("d15",self.obj),("d16",None)):
            self.assertEqual(evidence.binding(self.inv,dict(node_uid=d["node"],vdie_id=v),None)[0],expected)
        plan=sim.registry(1800000000000,target=self.obj)["plans"][0]
        self.assertEqual(plan["workload"]["world_size"],8*len(sim.NODES))
        self.assertLess(len(sim.selected(self.obj)),120)
        self.assertTrue(all("d15" not in row[2] for row in sim.layout()))

    def test_fault_source_and_peer(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=inspection_live.InspectionSimulation(Path(folder))
            def place(obj,scene):
                runtime.update("sim-inject",dict(fault=scene,target=obj,version=self.inv.version))
                return api.query("state",dict(mode="live",version=self.inv.version),runtime,None)[1]["items"]
            self.assertFalse(place(self.obj,"healthy"))
            rows=place(self.obj,"roce-link")
            self.assertEqual([x["kind"] for x in rows],["bad","impact","impact","impact"])
            self.assertEqual(rows[0]["obj"],self.dual.dies[self.obj]["roce"])
            ev=runtime.control.read()["events"]
            at=int(datetime.fromisoformat(ev[-1]["@timestamp"]).timestamp()*1000)
            docs=list(inspection_live.documents(at,"roce-link",ev,target=self.obj))
            self.assertEqual(len({r["node_uid"] for _,r in docs if r.get("component")=="HCCL"}),2)
            self.assertFalse(place(self.obj,"healthy"))
            self.assertEqual(len(place(rows[0]["obj"],"roce-link")),1)
            for fault in ["ecc","hbm","optics","card-slow"]:
                self.assertEqual(place(self.obj,fault)[0]["obj"],self.obj)
            self.assertFalse(place(None,"healthy"))

    def test_dashboards_and_traffic(self):
        panels={r["id"]:r for r in build(2)[7]["panels"]}
        self.assertIn('card="$card"',panels["die-roce_gbps"]["targets"][0]["expr"])
        def values(scene,obj,name):
            return [float(l.split()[-1]) for l in sim.render(12,scene,{}, {},1000,obj).splitlines()
                    if l.startswith("sre_sim_die_"+name+"{")]
        self.assertEqual(values("healthy",None,"roce_gbps"),[])
        self.assertEqual(values("healthy",self.obj,"roce_gbps"),[144]*4)
        self.assertEqual(values("roce-link",self.obj,"roce_gbps"),[0,176,0,176])
        self.assertEqual(values("roce-link",self.obj,"link_up"),[0,1,1,1])
        self.assertEqual(values("electrical",self.dual.dies[self.obj]["ub"][1],"ub_capacity_gbs"),[182])

    def test_retired_port_and_optical_reading(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=inspection_live.InspectionSimulation(Path(folder))
            control=runtime.control
            obsolete=self.obj+":roce|old-leaf:old-port"
            control.inject("roce-link",target=obsolete)
            self.assertIsNone(control.read()["target"])
            self.assertFalse(api.query("state",dict(mode="live",version=self.inv.version),runtime,None)[1]["items"])
        rows=sim.render(12,"optics",{}, {},1000,self.obj).splitlines()
        observed=next(l for l in rows if l.startswith("npu_chip_optical_tx_power_1{") and 'vdie_id="d15"' in l)
        plotted=next(l for l in rows if l.startswith("sre_sim_die_optical_tx_mw{"))
        self.assertEqual(observed.split()[-1],plotted.split()[-1])
