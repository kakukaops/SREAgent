import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from modules.topology.src import n9e_inspection_dashboard as board
from modules.simulation.src import inspection_results as results


def snapshot():
    event = dict(entity_type="node_uid", entity="sim-node-01", relation="host",alert="unknown",review="",
                 evidence=[dict(name="node_load1",decision="candidate")])
    return dict(end_ms=100000,coverage="complete",facts=[event,event],
                audit=dict(observed=12,expected=12,judged=10,outcomes=dict(candidate=2,support=2)),
                joint=dict(groups=2,related_nodes=1,cross_check_groups=0,alerts=dict(unknown=2),
                           gaps=dict(alerts="not_configured")),
                log_info=dict(coverage="partial",checked=1,decisions=dict(signal=1)),
                logs=[dict(entity="sim-node-01",source="kernel",rule="oom",count=1,decision="signal")])


class DashboardTests(unittest.TestCase):
    def test_no_duplicate_sequences_or_raw_labels(self):
        data=snapshot()
        text=results.render(data,True,102)
        keys=[row.rsplit(" ",1)[0] for row in text.splitlines()]
        self.assertEqual(len(keys),len(set(keys)))
        self.assertEqual(text.count("sre_patrol_evidence{"),1)
        self.assertIn('cross="—"} 2',text)
        self.assertIn('unmatched="未决"',text)
        self.assertNotIn('kind="unmatched"',text)
        self.assertIn('rule="oom"',text)
        self.assertEqual(text.count('sre_patrol_node_findings{'),6)
        data["joint"]["gaps"]={}
        data["joint"]["alerts"]={"unmatched":2}
        self.assertIn('kind="unmatched"} 2',results.render(data,True,102))

    def test_failed_and_stale_results_never_recount(self):
        for ok,now in ((False,100),(True,251),(True,97)):
            output=results.render(snapshot(),ok,now)
            self.assertIn("window_end_seconds",output)
            self.assertNotIn("sre_patrol_result{",output)
        with TemporaryDirectory() as tmp:
            cache=results.Results(Path(tmp))
            for i in range(8):
                cache.save(dict(snapshot(),end_ms=i),str(i).encode())
            cache=results.Results(Path(tmp))
            self.assertEqual(cache.data["end_ms"],7)
            self.assertIsNone(cache.report(1))
            self.assertEqual(cache.report(2),b"2")
            self.assertFalse(cache.ok)

    def test_native_panels_and_scope(self):
        overview,detail=board.dashboards(14,7,21,11,12)
        self.assertEqual(overview["var"],[])
        self.assertNotIn("$node",json.dumps(overview["panels"]))
        self.assertEqual(detail["var"][0]["datasource"]["value"],14)
        self.assertEqual(overview["links"][0]["url"],"/dashboards/12?node=sim-node-01")
        self.assertEqual(detail["links"][0]["url"],"/dashboards/11")
        self.assertIn("prom=21",overview["links"][-1]["url"])
        for config in (overview,detail):
            self.check_layout(config,config is detail)

    def check_layout(self,data,detail):
        keys=set()
        grid=set()
        for panel in data["panels"]:
            self.assertNotIn(panel["id"],keys)
            keys.add(panel["id"])
            row=panel["layout"]
            for x in range(row["x"],row["x"]+row["w"]):
                for y in range(row["y"],row["y"]+row["h"]):
                    self.assertNotIn((x,y),grid)
                    grid.add((x,y))
            if panel["type"]=="text":
                continue
            self.assertEqual(panel["datasourceValue"],14)
            if panel["type"]=="stat":
                self.assertEqual(panel["custom"]["colorMode"],"value")
            for t in panel["targets"]:
                self.assertEqual("$node" in t["expr"],detail)
                self.assertIn(board.SCOPE,t["expr"])
                self.assertNotIn("a3-live",t["expr"])

    def test_install_and_preserve_existing_overview(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
          CREATE TABLE busi_group(id);
          INSERT INTO busi_group VALUES(1),(2);
          CREATE TABLE board(id INTEGER PRIMARY KEY,group_id,name,ident,tags,public,create_at,update_at,create_by,update_by);
          CREATE TABLE board_payload(id PRIMARY KEY,payload);
          CREATE TABLE datasource(identifier,id,plugin_type);
          INSERT INTO datasource VALUES('sre-topology-replay',5,'prometheus'),('sre-demo-prometheus',2,'prometheus');
          INSERT INTO board(id,group_id,ident) VALUES(7,1,'sreagent-server-fleet');
          INSERT INTO board_payload VALUES(7,'{"panels":[{"name":"existing"}],"links":[{"title":"other"}]}');
        """)
        with TemporaryDirectory() as tmp:
            backup=Path(tmp)/"initial"
            route=board.provision(db,1,backup)
            self.assertEqual(route,board.provision(db,1,Path(tmp)/"again"))
            self.assertEqual(db.execute("SELECT count(*) FROM board").fetchone()[0],3)
            with self.assertRaises(ValueError):
                board.provision(db,2,Path(tmp)/"wrong")
            after=json.loads(db.execute("SELECT payload FROM board_payload WHERE id=7").fetchone()[0])
            self.assertEqual(len(after["links"]),2)
            self.assertEqual(after["panels"],json.loads(json.loads(backup.read_text())[board.FLEET][-1])["panels"])

    def test_no_evidence_is_not_healthy_without_coverage(self):
        data=snapshot()
        data.update(facts=[],by_node={"sim-node-01":{"expected":4,"judged":4},
                                     "sim-node-02":{"expected":4,"gap":1},
                                     "sim-node-03":{"expected":4,"log_gap":1}})
        result=results.render(data,True,101)
        states=[r for r in result.splitlines() if r.startswith("sre_patrol_node_state{")]
        self.assertEqual([r.split()[-1] for r in states[:4]],["1","0","0","0"])
        data["facts"]=snapshot()["facts"]
        data["facts"][0]["evidence"][0]["decision"]="signal"
        self.assertIn('node_uid="sim-node-01"} 3',results.render(data,True,101))
