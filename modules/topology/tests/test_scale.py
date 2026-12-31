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
        boards=scale.build(2)
        self.assertTrue(all(p["datasourceValue"]==2 for p in boards[8]["panels"]))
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
                if p["id"] in ("sampling","report-status"):
                    self.assertTrue(all("$" not in t["expr"] for t in p["targets"]))
                    continue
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

    def test_dashboard_granularity(self):
        boards = scale.build(2)
        index = {i:{p["id"]:p for p in b["panels"]} for i,b in boards.items()}
        for i,b in boards.items():
            self.assertEqual(len(index[i]),len(b["panels"]))
            self.assertTrue(any("cluster-view.html" in link["url"] for link in b["links"]))
            for p in b["panels"]:
                for t in p.get("targets",[]):
                    if "[1m]" in t["expr"] or "[3m]" in t["expr"]:
                        for token in ("[1m]","[3m]","sre_patrol_scrape_interval_seconds","== 5","unless on()"):
                            self.assertIn(token,t["expr"])
        for i,key in ((11,"clock"),(11,"retry"),(11,"extreme"),(12,"node-current")):
            for t in index[i][key]["targets"]:
                if "npu_chip_" in t["expr"]:
                    self.assertIn('vdie_id=~"[0-7]"',t["expr"])
                    self.assertNotRegex(t["expr"],r"sre_patrol_host_info\{[^}]*vdie_id")
        self.assertIn("die=\"\"",index[7]["card-identity"]["targets"][0]["expr"])
        self.assertIn("&die=",index[12]["die-jump"]["custom"]["detailUrl"])
        for key in ("RoCE-jump","L1-jump"):
            url=index[7][key]["custom"]["detailUrl"]
            for tag in ("node=","switch=","port="):
                self.assertIn(tag,url)
        for key in ("optical-in","optical-out"):
            x=index[6][key]["targets"][1]["expr"]
            self.assertIn("log10(",x)
            self.assertIn(" > 0",x)
            self.assertIn("on(node_uid,card,die)",x)
        self.assertIn("resets(",index[4]["host-sio"]["targets"][0]["expr"])


class AvailabilityTests(TestCase):
    def test_inventory_is_independent_of_reports(self):
        items={p["id"]:p for p in scale.build(2)[11]["panels"]}
        for i in range(1,5):
            expr=items[f"domain-{i}"]["targets"][0]["expr"]
            for term in ("node_load1","sre_patrol_host_info","sre_patrol_saved_node_state","<= 150","or on(node_uid)"):
                self.assertIn(term,expr)
        self.assertIn("sre_patrol_saved_result",items["outcome"]["targets"][0]["expr"])

    def test_baseline_is_display_only(self):
        subprocess.run([sys.executable,"-B","-c",'''
from modules.simulation.src import inspection_data as sim
from modules.cluster_view.src.inventory import inventory
from collections import Counter
lines=sim.basic_die_metrics(100,"healthy",None).splitlines()
assert len({r.split(" ",1)[0] for r in lines})==len(lines)==20480
counts=Counter(r.split("{")[0] for r in lines)
assert counts["sre_base_die_binding"]==counts["sre_base_die_health"]==2048
assert counts["sre_base_roce_module_available_gbps"]==1024
assert all(k.startswith("sre_base_") for k in counts)
optic=next(iter(inventory().dual.optics))
down=sim.basic_die_metrics(101,"module-down",optic).splitlines()
assert sum(r.startswith("sre_base_die_link_up{") and r.endswith(" 0") for r in down)==2
assert sum(r.startswith("sre_base_roce_module_available_gbps{") and r.endswith(" 0") for r in down)==1
'''],env=dict(os.environ,SRE_SIM_SCALE="1024"),check=True)
