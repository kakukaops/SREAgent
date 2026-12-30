import json
import tempfile
import sqlite3
from contextlib import closing
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from modules.cluster_inspection.src.clusterops import ClusterOps
from modules.assistant.src.tools import ToolError, Tools


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.payloads = []
        self.release = threading.Event()
        self.received = threading.Event()
        self.response = {"diag_report": {"summary": "test report"}, "incomplete_nodes": ["node-b"]}
        case = self

        class Fixture(BaseHTTPRequestHandler):
            def do_POST(self):
                case.payloads.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                case.received.set()
                case.release.wait(5)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(case.response).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(self.release.set)
        database = Path(state.name) / "tools.db"
        self.backend = ClusterOps(database, f"http://127.0.0.1:{server.server_port}", 5)
        self.tools = Tools(database, self.read, "training", "ascendjob", self.backend)

    def read(self, resource, name=None, *, labels=None):
        if resource == "ascendjobs.mindxdl.gitee.com":
            return {"apiVersion": "mindxdl.gitee.com/v1", "kind": "AscendJob", "metadata": {"uid": name}}
        if resource == "configmaps":
            return {"metadata": {"ownerReferences": [{"uid": name.removeprefix("rings-config-")}]},
                    "data": {"hccl.json": json.dumps({"server_list": [
                        {"host_ip": "10.0.0.2", "device": [{"device_id": "5", "rank_id": "1"}]},
                    ]})}}
        self.assertEqual(resource, "pods")
        return {"items": [
            {"metadata": {"name": name, "uid": name, "creationTimestamp": timestamp,
                          "ownerReferences": [{"uid": "train-a"}], "annotations": {"ascend/job-rank": "1"}},
             "status": {"hostIP": "10.0.0.2", "phase": phase,
                        "containerStatuses": [{"name": "trainer", "state": termination}]}}
            for name, timestamp, phase, termination in [
                ("old-pod", "2026-01-01T00:00:00Z", "Failed", {"terminated": {"exitCode": 42}}),
                ("new-pod", "2026-01-01T00:01:00Z", "Running", {}),
            ]
        ]}

    def wait_for_result(self, task_id):
        for _ in range(100):
            result = self.tools.call("get_faultdiag_result", {"task_id": task_id}, owner="operator")
            if result["status"] != "running":
                return result
            time.sleep(0.01)
        self.fail("diagnostic did not complete")

    def test_mindcluster_context_keeps_current_ranktable_out_of_failed_pod(self):
        context = self.tools.call("get_training_context", {"job_name": "train-a"})
        old, new = context["pods"]
        self.assertEqual(context["job_kind"], "AscendJob")
        self.assertEqual(old["npu_rank_candidates"], [])
        self.assertEqual(new["npu_rank_candidates"][0]["device_id"], "5")
        self.assertEqual(context["historical_npu_mapping"], "unavailable")

    def test_read_only_mindcluster_without_clusterops(self):
        self.tools.clusterops = None
        result = self.tools.call("get_training_context", {"job_name": "train-a"})
        self.assertEqual(result["job_kind"], "AscendJob")
        with self.assertRaises(ToolError) as error:
            self.tools.call("start_faultdiag", {"job_name": "train-a", "pod_uid": "old-pod"}, owner="operator")
        self.assertEqual(error.exception.status, 503)
        self.assertEqual(self.payloads, [])

    def test_owner_namespace_and_busy_task_isolation(self):
        args = {"job_name": "train-a", "pod_uid": "old-pod"}
        for owner in (None, "", " "):
            with self.assertRaises(ToolError) as denied:
                self.tools.call("start_faultdiag", args, owner=owner)
            self.assertEqual(denied.exception.status, 403)
        task = self.tools.call("start_faultdiag", args, owner="operator")
        query = {"task_id": task["task_id"]}
        with self.assertRaises(ToolError) as busy:
            self.tools.call("start_faultdiag", args, owner="second")
        self.assertEqual(busy.exception.status, 429)
        for completed in (False, True):
            if completed:
                self.release.set()
                self.wait_for_result(task["task_id"])
            for owner, code in ((None, 403), ("second", 404)):
                with self.assertRaises(ToolError) as denied:
                    self.tools.call("get_faultdiag_result", query, owner=owner)
                self.assertEqual(denied.exception.status, code)
            self.assertIsNone(self.backend.get(task["task_id"], owner="operator", namespace="other"))
        with self.assertRaises(ToolError) as denied:
            self.tools.call("get_faultdiag_result", dict(query, owner="operator"), owner="second")
        self.assertEqual(denied.exception.status, 400)
        self.assertEqual(len(self.payloads), 1)

    def test_old_task_without_owner_stays_private(self):
        path = Path(self.backend.database).with_name("old.db")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE clusterops_task (id TEXT PRIMARY KEY,status TEXT,target TEXT,result TEXT,job_uid TEXT,pod_uid TEXT)")
            db.execute("INSERT INTO clusterops_task VALUES ('legacy','completed','{}',NULL,'j','p')")
        migrated = ClusterOps(path, "http://localhost")
        self.assertIsNone(migrated.get("legacy", owner="operator", namespace="training"))
        with closing(migrated.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM clusterops_task").fetchone()[0], 1)

    def test_async_clusterops_partial_and_unverified_pod(self):
        args = {"job_name": "train-a", "pod_uid": "old-pod"}
        task = self.tools.call("start_faultdiag", args, owner="operator")
        self.assertEqual(task["status"], "running")
        self.assertTrue(self.received.wait(2))
        self.assertEqual(self.tools.call("start_faultdiag", args, owner="operator")["task_id"], task["task_id"])
        self.release.set()
        result = self.wait_for_result(task["task_id"])
        self.assertEqual(self.payloads, [("/diag", {"job": "train-a", "namespace": "training", "refresh": True})])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["source"], "clusterops")
        self.assertEqual(result["requested_pod_attribution"], "unverified")

    def test_business_failure_and_healthy_pod_rejection(self):
        self.response = {"error": "no logs"}
        self.release.set()
        with self.assertRaises(ToolError):
            self.tools.call("start_faultdiag", {"job_name": "train-a", "pod_uid": "new-pod"}, owner="operator")
        task = self.tools.call("start_faultdiag", {"job_name": "train-a", "pod_uid": "old-pod"}, owner="operator")
        self.assertEqual(self.wait_for_result(task["task_id"])["status"], "failed")
