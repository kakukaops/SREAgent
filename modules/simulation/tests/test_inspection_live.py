import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from modules.cluster_inspection.src import service, workflow, log_scan
from modules.simulation.src import inspection_data as sim, inspection_live as live

STAMP = 1767225900000


def sample(elapsed, fault, durations, counts):
    data = sim.render(elapsed, fault, durations, counts, STAMP)
    lines = [line.rsplit(" ", 1) for line in data.splitlines()]
    assert len(set(k for k, v in lines)) == len(lines)
    return {(name,i):float(v) for (name,i,_,_),(_,v) in zip(sim.layout(),lines,strict=True)}


class TestInspectionReplay(TestCase):
    def test_inventory_and_registration(self):
        self.assertEqual(set(sim.metric_samples.SHAPES),{field.name for field in sim.FIELDS})
        self.assertFalse(set().union(*sim.AFFECTED.values())-set(sim.metric_samples.SHAPES))
        config=sim.registry(STAMP)
        item,_,_,cost,coverage=service.validate_registry(config,sim.NAMESPACE)["a3-inspection"]
        self.assertEqual(coverage["expected_pairs"],len(sim.layout()))
        self.assertEqual(coverage["planned_pairs"],9538)
        self.assertEqual(coverage["log_targets_rules"],258)
        self.assertLessEqual(cost["es"],item["budget"]["es_requests"])
        current=workflow.materialize(item,dict(start_ms=STAMP-150000,end_ms=STAMP))
        for step in range(4):
            end=STAMP-step*150001
            self.assertEqual(len(log_scan.bound_pods(item["workload"],end-150000,end)),6)
        self.assertEqual(current["plan"]["source"],"synthetic")
        self.assertEqual(current["plan"]["cluster_id"],sim.CLUSTER)

    def test_counter_continuity_and_mixed_fault(self):
        before=sample(100,"healthy",{"healthy":100},{})
        fault=sample(130,"mixed",{"healthy":100,"mixed":30},{"mixed":1})
        after=sample(150,"healthy",{"healthy":120,"mixed":30},{"mixed":1})
        for k,v in before.items():
            unit,base,bad,mode=sim.metric_samples.SHAPES[k[0]]
            if mode in ("window","delta","event"):
                self.assertLessEqual(v,fault[k],k)
                self.assertLessEqual(fault[k],after[k],k)
            if unit=="0/1":
                self.assertIn(fault[k],(0,1))
        for name in ("node_vmstat_oom_kill","container_oom_events_total"):
            self.assertEqual(fault[name,0],0)
            self.assertEqual(fault[name,1],1)
            self.assertEqual(after[name,1],1)
        delay="node_disk_read_time_seconds_total"
        count="node_disk_reads_completed_total"
        for i,expected in enumerate((.05,.002,.002)):
            self.assertAlmostEqual((fault[delay,i]-before[delay,i])/(fault[count,i]-before[count,i]),expected)
        self.assertAlmostEqual((after[delay,0]-fault[delay,0])/(after[count,0]-fault[count,0]),.002)

    def test_all_log_templates_and_recovery(self):
        emitted=set()
        for fault in sim.SCENES:
            event={"@timestamp":"2026-01-01T00:05:00+00:00","fault":fault,"event_id":"one",
                   "previous_fault":"roce-link" if fault=="healthy" else "healthy"}
            docs=list(live.documents(STAMP,fault,[event]))
            self.assertEqual(len(dict(docs)),len(docs))
            for _,doc in docs:
                self.assertEqual(doc["source"],"synthetic")
                if doc["kind"]!="log":
                    continue
                for src in sim.sources():
                    if src["name"]!=doc["log_source"]:
                        continue
                    for rule in src["rules"]:
                        if all((v in doc.get("body","") if k=="message" else doc.get(k)==v)
                               for k,v in rule["match"].items()):
                            emitted.add(rule["id"])
        self.assertEqual(set(sim.EVENTS["ecc"].split()),{"device-reset","runtime-code"})
        self.assertFalse(any("bmc" in name.lower() for name in emitted))
        self.assertEqual(len(emitted),33)
        self.assertEqual(emitted,{r["id"] for s in sim.sources() for r in s["rules"]})

    def test_counter_survives_restart_and_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=live.Control(Path(tmp))
            c.status(True)
            c.inject("memory")
            c.inject("memory")
            c.inject("healthy")
            c.status(False)
            self.assertIsNone(c.live_state())
            c=live.Control(Path(tmp))
            c.status(True)
            c.inject("memory")
            self.assertEqual(c.read()["occurrences"]["memory"],2)

    def test_delivery_retries_without_recounting(self):
        publisher=live.Publisher()
        with patch.object(live,"initialize"),patch.object(live,"send",side_effect=[{"errors":True},{"errors":False}]) as send:
            with self.assertRaises(ValueError):
                publisher.write(STAMP,"healthy",[])
            publisher.write(STAMP,"healthy",[])
            publisher.write(STAMP,"healthy",[])
            self.assertEqual(send.call_count,2)
            self.assertEqual(send.call_args_list[0],send.call_args_list[1])

    def test_all_scenarios_have_valid_telemetry(self):
        import math
        previous=sample(120,"healthy",{}, {})
        for fault in sim.SCENES:
            with self.subTest(fault=fault):
                counts={fault:1}
                current=sample(150,fault,{"healthy":120,fault:30},counts)
                restored=sample(190,"healthy",{fault:30,"healthy":160},counts)
                self.assertEqual(current.keys(),previous.keys())
                self.assertTrue(all(math.isfinite(v) for v in current.values()))
                for k,(name,i,key,_) in enumerate(sim.layout()):
                    unit,_,_,shape=sim.metric_samples.SHAPES[name]
                    point=name,i
                    if shape in ("delta","window","event"):
                        self.assertLessEqual(previous[point],current[point],point)
                        self.assertLessEqual(current[point],restored[point],point)
                    if shape=="bit":
                        self.assertEqual(restored[point],previous[point],point)
                    if unit=="0/1":
                        self.assertIn(current[point],(0,1))
                self.assertGreaterEqual(current["container_cpu_cfs_periods_total",0],
                                        current["container_cpu_cfs_throttled_periods_total",0])
                for i in range(len(sim.NODES)):
                    self.assertLessEqual(current[sim.rules.HBM_USED,i],current[sim.rules.HBM_TOTAL,i])
                    self.assertEqual(current["machine_npu_nums",i],
                                     sum(current[f"machine_{key}_npu_nums",i] for key in ("healthy","unhealthy","unknown")))


class FabricTests(TestCase):
    def test_shared_topology(self):
        from collections import Counter
        from modules.topology.src.fabric_links import link_id
        f=sim.fabric
        links=f.links()
        self.assertEqual(len(links),len({link_id(link) for link in links}))
        self.assertEqual(Counter(l["segment"] for l in links),
                         dict(hccs_electrical=336,hccs_optical=672,roce_access=48,roce_uplink=4))
        for host in f.HOSTS:
            for plane in f.PLANES:
                l1=f"{host}/l1-p{plane}"
                self.assertEqual(len([r for r in links if r["right"]["device"]==l1]),8)
                uplinks=[r for r in links if r["left"]["device"]==l1]
                self.assertEqual({r["right"]["chip"] for r in uplinks},set(range(1,17)))
                self.assertTrue(all(f"/l2-p{plane}-" in r["right"]["device"] for r in uplinks))
        self.assertEqual(len({p.identity for p in f.ports()}),182)
        for i in range(6):
            visible=[p for p in f.ports() if f.visible(p,i)]
            self.assertEqual(Counter(p.role for p in visible),dict(
                leaf_down=8,leaf_up=2,spine_down=2,l1_down=7,l1_up=7,l2_down=7))
            self.assertFalse(any(p.node!=i and not p.shared for p in visible))
        self.assertEqual(f.access()[0,0].device,f.access()[1,0].device)
        self.assertNotEqual(f.access()[0,0].port,f.access()[1,0].port)

    def test_isolation_and_recovery(self):
        from modules.simulation.src import inspection_fabric as f
        def rows(scene):
            return {k:float(v) for k,v in (line.split() for line in sim.render(
                150,scene,{"healthy":120,scene:30},{scene:1},STAMP).splitlines())}
        healthy=rows("healthy")
        for scene,count in (("lingqu-fault",1),("ub-shared",3),("switch-fault",0),("roce-link",0)):
            data=rows(scene)
            low=[k for k,v in data.items() if k.startswith("sre_sim_a3_live_optical_rx_power_dbm{") and v<-8]
            self.assertEqual(len(low),count)
            self.assertTrue(all("A3-01/l2-p4-cage03" in k for k in low))
            for k,v in data.items():
                if k.startswith("node_network_"):
                    self.assertEqual(v,healthy[k])
                if count and (k.startswith(("npu_chip_roce_","npu_chip_info_link_status","sre_sim_a3_live_optical_tx_power_dbm"))
                              or 'switch_uid="A3-01-leaf-01"' in k):
                    self.assertEqual(v,healthy[k],k)
        congested=rows("switch-fault")
        queues=[k for k,v in congested.items() if k.startswith("sre_sim_a3_egress_queue_bytes") and v>1e6]
        self.assertEqual(len(queues),1)
        self.assertIn('port="sim-up-a"',queues[0])
        self.assertIn('switch_uid="A3-01-leaf-01"',queues[0])
        link=rows("roce-link")
        down=[k for k,v in link.items() if k.startswith("sre_sim_a3_live_port_link_up") and v==0]
        self.assertEqual(len(down),1)
        self.assertIn(f.access()[0,0].port,down[0])


def test_full_scale_domain_admission():
    """Exercise the 4×256 inventory in a separate interpreter, without live reads."""
    import os
    import subprocess
    import sys
    subprocess.run([sys.executable, "-B", "-c", """
from modules.simulation.src import inspection_data as sim
from modules.cluster_inspection.src import service
cfg = sim.registry(1798552816116)
item = cfg["plans"][0]
for switches, training, missing in ((True, True, 0), (False, True, 12514),
                                     (True, False, 262), (False, False, 12776)):
    item["domains"] = {"roce":{"switch_metrics":switches}, "training":{"metrics":training}}
    _, _, _, requests, status = service.validate_registry(cfg,sim.NAMESPACE)["a3-inspection"]
    assert status["expected_pairs"] == 62836
    assert status.get("not_connected", 0) == missing
    assert requests["prom"] <= item["budget"]["prom_requests"]
item["nightingale"].pop("es")
_, _, _, requests, status = service.validate_registry(cfg,sim.NAMESPACE)["a3-inspection"]
assert requests["es"] == 0 and status["log_targets_rules"] == 1784
"""], check=True, cwd=Path(__file__).resolve().parents[3], env=dict(os.environ, SRE_SIM_SCALE="1024"))
