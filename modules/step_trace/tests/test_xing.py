from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from modules.profiling.src.msprof_audit import audit
from modules.step_trace.lab.xing.xing_window import analyze, example


class XingWindowTests(unittest.TestCase):
    def setUp(self):
        self.window = example()
        self.slow = self.window["steps"][-2:]

    def test_local_late_and_wait(self):
        result = analyze(self.window)
        self.assertEqual([r["node"] for r in result["shortlist"]], ["node-3"])
        self.assertEqual(result["verified_last_ready"][6], [3])
        self.assertEqual(result["wait_summary"][6]["median_ms"], 30)
        self.assertEqual(result["shortlist"][0]["observations"][6]["dependency_wait_ms"], 10)

    def test_inherited_delay(self):
        for s in self.slow:
            s["rows"][3].update(data_block_ms=4, upstream_wait_ms=20)
        hit = analyze(self.window)["shortlist"][0]
        self.assertEqual(hit["review"], ["upstream_wait_ms"])
        self.assertTrue(hit["upstream_check_required"])

    def test_wait_only(self):
        for s in self.slow:
            s["rows"][3].update(progress_ms=100, ready_ms=100, need_ms=105)
        result = analyze(self.window)
        self.assertFalse(result["shortlist"])
        self.assertEqual(result["wait_summary"][6]["max_ms"], 30)

    def test_workload_change(self):
        for key, value in (("expert_tokens", 240), ("muon_owner", "owner"),
                           ("dsa_bucket", "long"), ("recompute", "on"), ("valid_tokens", None)):
            window = example()
            for s in window["steps"][-2:]:
                s["rows"][3][key] = value
            report = analyze(window)
            self.assertEqual(report["status"], "insufficient_coverage")
            self.assertFalse(report["shortlist"])
            self.assertEqual(len(report["excluded"]), 2)

    def test_uncertain_clock_and_dependency(self):
        self.slow[0]["rows"][3].update(error_ms=19, single_dependency=False)
        report = analyze(self.window)
        self.assertEqual(report["verified_last_ready"][6], [])
        self.assertEqual(report["wait_summary"][6]["count"], 7)

    def test_gap(self):
        self.slow[0]["rows"].pop()
        self.assertEqual(analyze(self.window)["status"], "insufficient_coverage")

    def test_reject_duplicate_or_sink_average(self):
        self.slow[0]["updates"] = 10
        with self.assertRaises(ValueError):
            analyze(self.window)
        self.slow[0]["updates"] = 1
        self.slow[0]["rows"].append(self.slow[0]["rows"][0])
        with self.assertRaises(ValueError):
            analyze(self.window)


class ProfileTests(unittest.TestCase):
    def test_schema_and_collisions(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "msprof.db"
            with self.assertRaises(sqlite3.Error):
                audit(p)
            self.assertFalse(p.exists())
            with closing(sqlite3.connect(p)) as db:
                db.executescript("""
                CREATE TABLE COMMUNICATION_OP(opId,groupName,deviceId,startNs,endNs,connectionId,relay);
                INSERT INTO COMMUNICATION_OP VALUES(1,10,0,1,2000001,12,0);
                INSERT INTO COMMUNICATION_OP VALUES(2,10,0,0,0,13,0);
                CREATE TABLE COMMUNICATION_TASK_INFO(opId,groupName,globalTaskId,timestampNs,taskType);
                INSERT INTO COMMUNICATION_TASK_INFO VALUES(1,10,100,50,20);
                CREATE TABLE TASK(globalTaskId,deviceId,startNs,endNs);
                INSERT INTO TASK VALUES(100,0,50,60);
                """)
                report = audit(p)
                self.assertEqual(report["unique_task_matches"], 1)
                self.assertEqual(report["tables"]["COMMUNICATION_OP"]["mean_interval_ms"], 2)
                self.assertIn("connectionId", report["tables"]["CANN_API"]["missing"])
                db.executescript("INSERT INTO TASK VALUES(100,0,50,61);")
                self.assertEqual(audit(p)["unresolved_tasks"], 1)
