"""Exercise the admin, topology, physical bindings and emitted data together."""
from pathlib import Path
import tempfile
import unittest

from modules.simulation.src import inspection_data as data, inspection_live, targets
from modules.cluster_view.src import api
from modules.cluster_view.src.inventory import inventory, Inventory
from modules.cluster_view.src.paths import paths
from modules.topology.src.a3_wiring import topology, devices

class Targeted(unittest.TestCase):
    def setUp(self):
        self.inv=inventory()
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runtime=inspection_live.InspectionSimulation(Path(directory.name))

    def apply(self,target,scene):
        request=dict(fault=scene,target=target,version=self.inv.version)
        self.runtime.update("sim-inject",request)
        return api.query("state",dict(mode="live",version=self.inv.version),self.runtime,None)[1]

    def test_ranks_and_logical_domains(self):
        plan=data.registry(1800000000000)["plans"][0]
        ranks={card["id"]:card["rank"] for *_,card in devices(topology(4))}
        for m in plan["workload"]["segments"][0]["members"]:
            self.assertEqual(ranks[m["physical_npu"]],m["rank"])
        self.assertEqual(topology(4)["spines"],self.inv.overview["spines"])
        for pod in topology(4)["pods"]:
            self.assertEqual([r["plane"] for r in pod["ub_planes"]], list(range(1, 8)))
        f=data.fabric
        split=Inventory(f.links(),f.ports(),f.NODES,f.HOSTS,logical_hosts=2)
        a,b=f.HOSTS[0]+"/npu-0",f.HOSTS[2]+"/npu-1"
        self.assertEqual(len(split.links),len(self.inv.links))
        self.assertNotEqual(split.version,self.inv.version)
        self.assertFalse(paths(split,a,b,"ub",2)["paths"])
        self.assertTrue(paths(split,a,b,"roce",2)["paths"])

    def test_unsupported_and_stale_are_rejected(self):
        for request in [dict(target="elsewhere",fault="cpu",version=self.inv.version),
                        dict(target="sim-node-01",fault="ecc",version=self.inv.version),
                        dict(target="sim-node-01",fault="cpu",version="old")]:
            with self.assertRaises(ValueError):
                self.runtime.update("sim-inject",request)
        self.assertEqual(self.runtime.control.status()["fault"],"healthy")

    def test_specific_card_switch_and_restore(self):
        card=data.fabric.HOSTS[-1]+"/npu-7"
        self.apply(card,"healthy")
        self.assertEqual(self.apply(card,"ecc")["items"][0]["obj"],card)
        def snapshot():
            elapsed,scene,durations,events=self.runtime.control.live_state()
            state=self.runtime.control.read()
            result=data.render(elapsed,scene,durations,state["occurrences"],1800000000000,state["target"])
            pairs=[r.split() for r in result.splitlines()]
            self.assertEqual(len(set(k for k,v in pairs)),len(pairs))
            return {k:float(v) for k,v in pairs if k.startswith(data.rules.CHIP+"{")}
        abnormal=[k for k,v in snapshot().items() if v==0]
        self.assertEqual(len(abnormal),1)
        self.assertIn('vdie_id="7"',abnormal[0])
        self.assertIn(data.NODES[-1],abnormal[0])
        self.apply(data.fabric.HOSTS[0]+"/npu-2","ecc")
        self.assertEqual(len([v for v in snapshot().values() if v==0]),1)
        self.apply(None,"healthy")
        self.assertTrue(all(snapshot().values()))

    def test_dynamic_port_metrics_logs_and_plan(self):
        key=next(k for k,e in reversed(self.inv.links.items()) if e["segment"]=="hccs_optical" and e["right"]["chip"]==16)
        port=targets.resolve(key).affected[0]
        self.assertNotIn(port.identity,self.inv.sample)
        state=self.apply(key,"lingqu-fault")
        self.assertEqual(state["items"][0]["endpoint"],list(port.identity))
        self.assertEqual(len(state["extra_ports"]),2)
        cfg=data.registry(1800000000000,target=key)
        groups=cfg["plans"][0]["plan"]["groups"]
        self.assertTrue(any(t.get("port")==port.port and t.get("switch_uid")==port.device
                           for g in groups for t in g["inventory"]))
        events=self.runtime.control.read()["events"]
        docs=inspection_live.documents(1800000000000,"lingqu-fault",events,target=key)
        ports=[(d["switch_uid"],d["port"]) for _,d in docs if d["kind"]=="log" and "port" in d]
        self.assertEqual(ports,[port.identity])
        keys=data.selected(key)
        self.assertTrue(any("optical_rx_alarm" in k and hits for k,(_,_,_,hits) in keys.items()))
        self.assertTrue(any("live_port_tx_bytes" in k and hits for k,(_,_,_,hits) in keys.items()))
        self.assertFalse(self.apply(key,"healthy")["items"])
        self.assertFalse(self.apply(None,"healthy")["extra_ports"])

    def test_all_target_types(self):
        objects=[data.NODES[-1],data.fabric.HOSTS[-1]+"/npu-4",self.inv.overview["spines"][1],
                 next(iter(self.inv.uplinks)),list(self.inv.chips)[-1]]
        objects+=[next(k for k,e in reversed(self.inv.links.items()) if e["segment"]==kind)
                  for kind in targets.LINK_SCENES]
        for obj in objects:
            for scene in targets.resolve(obj).scenes:
                with self.subTest(obj=obj,scene=scene):
                    state=self.apply(obj,scene)
                    self.assertTrue(state["items"])
                    self.assertTrue(any(targets.token(scene,obj) in hits for *_,hits in data.selected(obj).values()))
                    if scene=="ub-shared":
                        self.assertEqual(len(state["items"]),6)
                        self.assertFalse(any("device_state" in k and hits for k,(*_,hits) in data.selected(obj).items()))
                    self.apply(None,"healthy")
