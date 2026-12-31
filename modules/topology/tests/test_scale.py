import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from modules.topology.src import n9e_scale as scale
from modules.topology.src.a3_wiring import topology,devices,fabric_inventory


class ScaleTests(TestCase):
    def test_four_domains(self):
        t=topology(4)
        self.assertEqual([sum(len(h["devices"]) for l in p["switches"] for h in l["hosts"]) for p in t["pods"]],[256]*4)
        self.assertEqual({c["rank"] for _,_,_,c in devices(t)},set(range(1024)))
        ends=set()
        for link in fabric_inventory(4):
            for side in ("left","right"):
                uid=link[side]["device"],link[side]["port"]
                self.assertNotIn(uid,ends)
                ends.add(uid)
        self.assertEqual(len(ends),2*(128*(56+112+8)+64))

    def test_runtime_scope(self):
        subprocess.run([sys.executable,"-B","-c",'''
from modules.simulation.src import inspection_data as sim
from modules.cluster_inspection.src import service
assert len(sim.NODES)==128 and len(sim.fabric.access())==1024
assert len(sim.fabric.ports())==3840
data=sim.registry(1798542600000)
item,_,_,cost,preview=service.validate_registry(data,sim.NAMESPACE)["a3-inspection"]
assert preview["planned_pairs"]==len(sim.layout())==62836
assert preview["log_targets_rules"]==1784
assert cost["prom"]<=item["budget"]["prom_requests"] and cost["es"]<=item["budget"]["es_requests"]
assert len(set(k for _,_,k,_ in sim.layout()))==len(sim.layout())
assert len(set(m["physical_npu"] for m in item["workload"]["segments"][0]["members"]))==1024
'''],env=dict(os.environ,SRE_SIM_SCALE="1024"),check=True)

    def test_round_trip(self):
        c=sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.executescript("""create table board(id integer primary key,name,ident,hide,group_id,update_at,update_by);
            create table board_payload(id integer primary key,payload);
            create table board_busigroup(board_id);
            create table chart_group(dashboard_id);
            create table dash_annotation(dashboard_id);
            create table datasource(id,identifier);
            insert into datasource values(2,'sre-demo-prometheus');""")
        for i,key in scale.IDENTS.items():
            c.execute("insert into board values(?,?,?,0,1,0,'x')",(i,key,key))
            c.execute("insert into board_payload values(?,?)",(i,json.dumps(dict(id=i))))
        c.commit()
        def read():
            return dict(c.execute("select id,payload from board_payload"))
        before=read()
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"original"
            scale.install(c,path,True)
            self.assertEqual(set(read()),{4,6,7,8,11,12})
            scale.install(c,Path(tmp)/"again",True)
            scale.rollback(c,path)
            self.assertEqual(before,read())

    def test_review_scope_and_layout(self):
        from modules.topology.src.n9e_rank_dashboard import dashboard
        boards=scale.build(2)
        boards[8]=dashboard(5)
        for i,board in boards.items():
            grid=set()
            for p in board["panels"]:
                pos=p["layout"]
                area={(x,y) for x in range(pos["x"],pos["x"]+pos["w"])
                      for y in range(pos["y"],pos["y"]+pos["h"])}
                self.assertFalse(grid & area,(i,p["id"]))
                grid.update(area)
        for i in (4,6):
            detail=True
            for p in boards[i]["panels"]:
                if p["id"]=="context":
                    detail=False
                for t in p.get("targets",[]):
                    self.assertEqual(("$switch" in t["expr"] and "$port" in t["expr"]),detail)
        self.assertFalse(boards[11]["var"])
        single={p["id"]:p for p in boards[7]["panels"]}
        self.assertEqual(len(single["compute"]["targets"]),4)
        self.assertIn("==7",single["clock"]["targets"][1]["expr"])
        self.assertIn("> 0",single["ratio"]["targets"][0]["expr"])
        self.assertEqual(boards[8]["panels"][1]["id"],"rank-coverage")

    def test_optical_peer_variables(self):
        import re
        boards=scale.build(2)
        for i in (4,6):
            panels={p["id"]:p for p in boards[i]["panels"]}
            for key,direction in (("optical-in","tx"),("optical-out","rx")):
                expr=panels[key]["targets"][1]["expr"]
                self.assertEqual(set(re.findall(r"\$(\w+)",expr)),{"node","switch","port"})
                self.assertIn(f"live_optical_{direction}_power_dbm",expr)
                self.assertIn('on(peer,peer_port)',expr)
                self.assertIn('"peer","","switch_uid"',expr)
                self.assertIn('"peer_port","","port"',expr)
