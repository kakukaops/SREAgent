"""Smoke tests that don't start a simulator or contact a real datasource."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch
import unittest

from modules.cluster_inspection.src import joint, service, workflow
from modules.cluster_view.src import attachment, sampling
from modules.simulation.src import inspection_data as sim, assistant_registry

END = 1790000000000


class SampledScope(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.die = sim.fabric.HOSTS[-1]+"/npu-7/die-1"
        self.inv = sampling.inventory()
        self.edge = self.inv.dual.dies[self.die]["ub"][7]

    def test_assignment_and_conflicts(self):
        item, = sim.registry(END,target=self.die)["plans"]
        membership = joint.Membership(item)
        labels = dict(node_uid=sim.NODES[-1],vdie_id="d15")
        self.assertEqual(membership.resolve(labels,END-1,END),"allocated")
        self.assertEqual(membership.resolve(dict(labels,physical_npu="replaced"),END-1,END),"unknown")
        assigned = membership.allocation.resolve(dict(labels=labels,timestamp_ms=END,
                                              interval_start_ms=END-1,query_status="complete"))
        self.assertEqual(assigned["rank"],len(sim.NODES)*8-1)
        self.assertEqual(assigned["port"],self.inv.dual.links[self.inv.dual.dies[self.die]["roce"]]["right"]["port"])
        self.assertEqual(membership.resolve(labels,item["plan"]["start_ms"]-1,END),"unknown")
        member=item["workload"]["segments"][0]["members"][-1]
        member.pop("die_ids")
        self.assertEqual(joint.Membership(item).resolve(labels,END-1,END),"unknown")
        for ids in (["d15","d15"],["7"],["unregistered"]):
            member["die_ids"]=ids
            with self.assertRaises(ValueError):
                joint.Membership(item)

    def test_sample_window_and_revision(self):
        sampling.record(self.root,END-2000,self.die)
        sampling.record(self.root,END-1000,self.edge)
        self.assertEqual(sampling.window(self.root,END-2000,END-1001),(self.die,))
        self.assertEqual(sampling.window(self.root,END,END),())
        with patch.object(self.inv,"version","other"):
            with self.assertRaises(ValueError):
                sampling.window(self.root,END-1000,END)

    def test_card_window_frozen_for_report(self):
        sampling.record(self.root,END-5000,self.die)
        sampling.record(self.root,END-3000,self.edge)
        file=self.root/"registered"
        file.write_text(json.dumps(assistant_registry.build()))
        def fetch(source,path,fields,timeout):
            if source=="es":
                raise OSError
            query=fields["query"]
            rows=[]
            if query.startswith("npu_chip_info_network_status{") and "d15" in query:
                rows.append(dict(metric=dict(cluster_id=sim.CLUSTER,source="synthetic",
                    __name__="npu_chip_info_network_status",node_uid=sim.NODES[-1],vdie_id="d15"),
                    values=[[END//1000, "0"]]))
            return dict(status="success",data=dict(resultType="matrix",result=rows))
        with patch.dict(os.environ, SRE_DEMO_SAMPLING_DIR=str(self.root)),patch.object(
                service.nightingale,"reader",return_value=fetch):
            api=service.Inspections(self.root/"tasks",sim.NAMESPACE,file,
                                     attachment=attachment,clock=lambda: END/1000)
            try:
                args=dict(plan_id="a3-inspection",start_ms=END-600000,end_ms=END)
                task=api.call(service.START,args,"root")["task_id"]
                self.assertEqual(api.call(service.START,args,"root")["task_id"],task)
            finally:
                api.close()
            (self.root/sampling.FILE).unlink()
            with closing(api.connect()) as db:
                row,registration=api._authorized(db,task,"root")
                self.assertEqual(row["state"],"completed")
                self.assertEqual(row["finished"],registration[2])
                self.assertEqual(joint.Membership(registration[0]).resolve(
                    dict(node_uid=sim.NODES[-1],vdie_id="d15"),END,END),"allocated")
                self.assertTrue(any(g["relation"]=="allocated" for _,g in joint.stored_groups(db,task)))
            brief=api.call(service.BRIEF,dict(task_id=task),"root")
            self.assertEqual(brief["device_scope"]["registered_dies"],4)
            self.assertIn(b"<!--sre-demo-view-v1:",api.report(task,"root"))
            with self.assertRaises(service.ToolError):
                api.report(task,"bob")

    def test_optical_and_step_direction(self):
        from modules.simulation.src import targets
        edge=self.inv.dual.dies[self.die]["roce"]
        def changed(scene):
            return {n for n,_,_,hits in sim.selected(edge).values() if targets.token(scene,edge) in hits}
        self.assertIn("npu_chip_optical_tx_power_X",changed("optics"))
        self.assertIn("sre_sim_a3_live_optical_rx_power_dbm",changed("optics"))
        for scene in ("optics","fiber-loss","rx-low"):
            self.assertNotIn("sre_sim_a3_live_optical_tx_power_dbm",changed(scene))
            self.assertFalse(any(n.startswith("sre_training_") for n in changed(scene)))
        self.assertNotIn("npu_chip_optical_tx_power_X",changed("fiber-loss"))
        self.assertEqual(changed("rx-low"),{"npu_chip_optical_rx_power_X"})
        self.assertNotIn("sre_training_phase_duration_seconds",changed("roce-link"))

    def test_sio_one_direction(self):
        from modules.simulation.src import targets, inspection_live
        edge=self.inv.dual.dies[self.die]["sio"]
        runtime=inspection_live.InspectionSimulation(self.root)
        runtime.update("sim-inject",dict(target=edge,version=self.inv.version,fault="sio-crc"))
        self.assertEqual({(name,tags["vdie_id"]) for name,_,tags,hits in sim.selected(edge).values()
                          if targets.token("sio-crc",edge) in hits},
                         {(sim.BY_KEY["sio_tx_total"].official,"d14"),(sim.BY_KEY["sio_rx_total"].official,"d15")})
        item=sim.registry(END,target=edge)["plans"][0]
        self.assertEqual(joint.Membership(item).allocation.die_coverage()["registered_dies"],2)
        with self.assertRaises(ValueError):
            runtime.update("sim-inject",dict(fault="sio-crc"))

    def test_rated_capacity_and_history(self):
        from modules.cluster_inspection.src import catalog_checks as cc, batch
        name="sre_sim_a3_electrical_lane_width"
        pts=[dict(timestamp_ms=END-10000*i,value=4) for i in (2,1,0)]
        base=cc.evaluate(name,pts,END,12000)
        self.assertEqual(cc.sustained_link(None,name,pts,base),base)
        self.assertEqual(cc.sustained_link(dict(width=8),name,pts,base)["status"],"candidate")
        self.assertEqual(cc.sustained_link(dict(width=4),name,pts,base)["status"],"not_met")
        self.assertEqual(cc.sustained_link(dict(width=8),name,pts[:2],base)["status"],"unknown")
        name="npu_chip_optical_tx_power_X"
        labels=dict(cluster_id=sim.CLUSTER,node_uid=sim.NODES[-1],vdie_id="d15",lane="1")
        plan=dict(metrics=[name],source="synthetic",cluster_id=sim.CLUSTER,start_ms=END-150000,
                  end_ms=END,max_gap_ms=12000,network_inventory=dict(revision="dual-sim"))
        def fetch(source,path,fields,timeout):
            self.assertIn("[390001ms]",fields["query"])
            return dict(status="success",data=dict(resultType="matrix",result=[dict(
                metric=dict(labels,__name__=name[:-1]+"1"),values=[
                    [(END-i*10000)/1000, ".66" if i>3 else ".12"] for i in range(35,-1,-1)])]))
        rows=batch.read_metrics(plan,list(labels),[labels],fetch,True,time.monotonic()+5)
        resource=rows[0]["resources"][0]
        self.assertEqual(resource["review"]["reason"],"window_shift_low")
        self.assertGreaterEqual(resource["review"]["start_ms"],plan["start_ms"])
        self.assertGreaterEqual(resource["first_sample_ms"],plan["start_ms"])

    def test_rail_requires_all_sides(self):
        from modules.cluster_inspection.src.domains.roce import rail
        item=sim.registry(END,target=self.die)["plans"][0]
        plan=item["plan"]
        membership=joint.Membership(item)
        a,b,c,d=plan["network_inventory"]["rail_pairs"][0]
        link=membership.allocation.links[tuple(a)]["right"]
        logs=[dict(source="network",rule="hccl-rail-switch",decision="signal",start_ms=END-1,
                   count=1,target=dict(uid=link["device_uid"],port=link["port"]))]
        rows=[]
        for index,(uid,label) in enumerate((a,b,c,d)):
            for name,state in ((rail.TX,"increased" if index%2 else "drained"),
                               (rail.rules.NETWORK,"healthy" if index else "down")):
                rows.append(dict(labels=dict(node_uid=uid,vdie_id=label),metric=name,rail_samples=[[END-2,END,state]]))
        def annotate(events):
            groups=[dict(evidence=[dict(ref="metric-checks",position=i)]) for i in range(8)]
            count=rail.correlate(plan,membership,events,groups,[(0,rows)])
            return count,[r["evidence"][0].get("rail_role") for r in groups]
        self.assertEqual(annotate([])[0],0)
        count,roles=annotate(logs)
        self.assertEqual((count,roles.count("source"),roles.count("migrated")),(4,1,3))
        rows[-1]["rail_samples"]=[[END-2,END,"down"]]
        self.assertEqual(annotate(logs)[0],0)

    def test_sio_reset_and_gap(self):
        from modules.cluster_inspection.src import rules
        name=sim.BY_KEY["sio_rx_total"].official
        def verdict(values):
            samples=[dict(metric=name,labels=dict(node_uid=sim.NODES[-1],vdie_id="d15",cluster_id=sim.CLUSTER),
                          timestamp_ms=END-10000*(len(values)-i-1),value=v) for i,v in enumerate(values)]
            return list(rules.evaluate({name:samples},END-20000,END,max_gap_ms=12000))
        self.assertEqual(verdict([0,1])[0]["status"],"signal")
        self.assertEqual(verdict([2,0])[0]["reason"],"counter_decreased")
        self.assertEqual(verdict([2])[0]["status"],"unknown")
        self.assertEqual(verdict([0,0])[0]["status"],"observed")
        self.assertEqual(verdict([]),[])

    def test_logged_pair_and_guarded_registration(self):
        from modules.simulation.src import inspection_live
        from datetime import datetime, timezone
        events=[dict(event_id="evt",previous_fault="healthy",fault="roce-link",target=self.die,
                     **{"@timestamp":datetime.fromtimestamp(END/1000,timezone.utc).isoformat()})]
        logs=[doc for _,doc in inspection_live.documents(END,"roce-link",events,target=self.die)
              if doc.get("template")=="hccl-rail-switch"]
        self.assertEqual(len(logs),1)
        self.assertEqual(logs[0]["port"],self.inv.dual.links[self.inv.dual.dies[self.die]["roce"]]["right"]["port"])
        with patch.dict(os.environ,SRE_DEMO_SAMPLING_DIR=str(self.root)):
            sampling.record(self.root,END,self.die)
            data=assistant_registry.build()
            data["plans"][0]["plan"]["progress_limit_ms"]=30000
            item=service.validate_registry(data,sim.NAMESPACE)["a3-inspection"][0]
            request=dict(start_ms=END-900000,end_ms=END)
            selected=attachment.expand(item,request)
            self.assertEqual(joint.Membership(workflow.materialize(selected[0],request)).allocation.die_coverage()["registered_dies"],4)
            with self.assertRaises(ValueError):
                attachment.expand(dict(item,users=["other"]),request)
