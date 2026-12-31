"""Physical RoCE module, two logical channels and no invented failover."""
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_view.src import api
from modules.cluster_view.src.inventory import inventory
from modules.simulation.src import inspection_data as sim, inspection_live as live
from modules.simulation.src import inspection_results as results, targets


class SharedOpticTests(unittest.TestCase):
    def setUp(self):
        self.inv=inventory()
        self.dual=self.inv.dual
        self.module=list(self.dual.optics)[-1]
        self.meta=self.dual.optics[self.module]
        self.a,self.b=[self.dual.dies[d] for d in self.meta["channels"]]

    def test_unique_module_ips_and_lookup(self):
        self.assertEqual(len(self.dual.optics),8*len(sim.NODES))
        self.assertEqual(len(self.dual.by_ip),16*len(sim.NODES))
        self.assertEqual(len({m["serial"] for m in self.dual.optics.values()}),len(self.dual.optics))
        for key,m in self.dual.optics.items():
            self.assertEqual(m["channels"],self.dual.by_card[m["card"]])
            self.assertEqual(m["gbps"],400)
            for index,obj in enumerate(m["channels"]):
                d=self.dual.dies[obj]
                self.assertEqual((d["optic"],d["index"],d["gbps"]),(key,index,200))
                self.assertTrue(ip_address(d["parameter_ip"]).is_private)
                self.assertEqual(self.dual.by_ip[d["parameter_ip"]],obj)
        for q,obj in ((self.a["parameter_ip"],self.a["id"]),(self.b["parameter_ip"],self.b["id"]),
                      (self.meta["serial"],self.module)):
            self.assertEqual(api.query("search",dict(q=q,version=self.inv.version),None,None)[1]["ids"],[obj])
        for obj in (self.a["roce"],self.module,self.b["id"],self.a["card"]):
            r=api.query("detail",dict(id=obj,version=self.inv.version),None,None)[1]
            self.assertEqual(r["optic"],self.meta)

    def test_removal_and_recovery(self):
        with TemporaryDirectory() as root:
            runtime=live.InspectionSimulation(Path(root))
            def place(scene):
                runtime.update("sim-inject",dict(fault=scene,target=self.module,version=self.inv.version))
                return api.query("state",dict(mode="live",version=self.inv.version),runtime,None)[1]["items"]
            def docs():
                events=runtime.control.read()["events"]
                stamp=int(datetime.fromisoformat(events[-1]["@timestamp"]).timestamp()*1000)
                return [doc for _,doc in live.documents(stamp,events[-1]["fault"],events,target=self.module)]
            with self.assertRaises(ValueError):
                place("roce-link")
            self.assertFalse(place("healthy"))
            rows=place("module-down")
            self.assertEqual([x["obj"] for x in rows if x["kind"]=="bad"],[self.module])
            self.assertEqual({x["obj"] for x in rows if x["kind"]=="impact"},{self.a["roce"],self.b["roce"]})
            documents=docs()
            self.assertFalse(any(x.get("component")=="HCCL" for x in documents))
            self.assertEqual(sum(x.get("component")=="RoCE-optic" for x in documents),1)
            self.assertEqual(sum(x.get("action")=="down" for x in documents),2)
            self.assertFalse(place("healthy"))
            self.assertEqual(sum(x.get("action")=="up" for x in docs()),2)

    def test_capacity_and_module_sensors(self):
        for scene,obj,capacity,traffic,links in (
                ("healthy",self.module,400,288,[1,1]),
                ("roce-link",self.b["roce"],200,144,[0,1]),
                ("module-down",self.module,0,0,[0,0])):
            with self.subTest(scene=scene):
                token=targets.token(scene,obj)
                text=sim.render(30,scene,{token:10},{token:1},1790000000000,obj)
                rows=[r.split() for r in text.splitlines()]
                self.assertEqual(len(rows),len(set(k for k,v in rows)))
                def values(name):
                    return [float(v) for k,v in rows if k.startswith(name+'{')]
                self.assertEqual(values("sre_sim_roce_module_available_gbps"),[capacity])
                self.assertEqual(values("sre_sim_roce_module_traffic_gbps"),[traffic])
                self.assertEqual(values("sre_sim_die_link_up"),links)
                self.assertEqual(sum(n==0 for n in values(sim.rules.PRESENT)),int(not capacity))
                self.assertEqual(sum(n==0 for n in values(sim.rules.NETWORK)),0 if capacity==400 else 1 if capacity else 3)
                self.assertFalse(any('vdie_id="d' in k and k.startswith(sim.rules.PRESENT+"{") for k,v in rows))
                if not capacity:
                    self.assertFalse(values("sre_sim_die_optical_tx_mw"))
                    self.assertFalse(values("sre_sim_die_optical_rx_mw"))
        plan=sim.registry(1790000000000,target=self.module)["plans"][0]["plan"]
        self.assertNotIn("rail_pairs",plan["network_inventory"])
        labels=results.live_labels("healthy",self.module)
        self.assertIn('ip0="'+self.a["parameter_ip"]+'"',labels)
        self.assertIn('ip1="'+self.b["parameter_ip"]+'"',labels)

    def test_two_down_ports_alone_do_not_prove_module_failure(self):
        def hit(name,labels,t=1000):
            return dict(ref="metric-checks",name=name,value=-1,decision="candidate",end_ms=t,binding=labels)
        rows=[]
        for d in (self.a,self.b):
            ep=self.dual.links[d["roce"]]["right"]
            rows.append(hit("sre_sim_a3_live_port_link_up",dict(switch_uid=ep["device"],port=ep["port"])))
        facts=[dict(evidence=rows)]
        self.assertFalse(results.module_events(self.inv,facts))
        rows.append(hit(sim.rules.PRESENT,dict(node_uid=self.meta["node"],vdie_id=str(self.meta["slot"])),2000))
        self.assertFalse(results.module_events(self.inv,facts))
        rows[-1]["end_ms"]=1000
        self.assertEqual(results.module_events(self.inv,facts),[self.module])
