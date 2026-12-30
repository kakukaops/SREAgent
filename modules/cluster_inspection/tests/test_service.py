import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from modules.assistant.src.tools import Handler, Tools
from modules.cluster_inspection.lab.fleet_budget import fixture, plan_for
from modules.cluster_inspection.src import service as jobs
from modules.common.tool_contract import ToolError

EXAMPLE = Path(__file__).parents[1] / "examples/registry.json"


class ToolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "registry.json"
        self.database = self.root / "state.sqlite"
        self.config = json.loads(EXAMPLE.read_text())
        self.reg = self.config["plans"][0]
        self.reg["users"].append("second")
        self.start = dict(plan_id=self.reg["plan"]["inspection_id"])

    def open(self, fetch=None):
        self.path.write_text(json.dumps(self.config))
        api = jobs.Inspections(self.database, "training", self.path, fetch=fetch or fixture({"node-a"}))
        self.addCleanup(api.close)
        return api

    def test_report_reserves_writer_before_reading_evidence(self):
        api = self.open()
        save = jobs.metric_audit.save
        transactions = []

        def checked(db, *args):
            transactions.append(db.in_transaction)
            return save(db, *args)

        with patch.object(jobs.metric_audit, "save", checked):
            row = api.call(jobs.START, self.start, "operator")
            api.close()
        self.assertEqual(transactions, [True])
        result = api.call(jobs.STATUS, {"task_id": row["task_id"]}, "operator")
        self.assertEqual(result["state"], "completed")

    def test_owner_scope_evidence_and_reuse(self):
        api = self.open()
        with ThreadPoolExecutor(4) as pool:
            requests = list(pool.map(lambda _: api.call(jobs.START, self.start, "operator"), range(4)))
        self.assertEqual(len({r["task_id"] for r in requests}), 1)
        self.assertEqual(requests[0]["planned_queries"], {"prom": 5, "es": 2})
        api.close()
        task = dict(task_id=requests[0]["task_id"])
        report = api.call(jobs.SUMMARY, task, "operator")
        self.assertEqual(report["processed_batches"], report["planned_batches"])
        status = api.call(jobs.STATUS, task, "operator")
        self.assertEqual(status["incomplete_batches"], 3)
        self.assertTrue(status["first_gap_ref"].startswith("prom-"))
        summary = report["summary"]
        self.assertEqual(summary["coverage"], "partial")
        self.assertEqual(summary["health_signal_nodes"], 1)
        uid = summary["examples"][0]["node_uid"]
        lookup = dict(task, node_uid=uid, ref=summary["examples"][0]["ref"])
        evidence = api.call(jobs.EVIDENCE, lookup, "operator")
        self.assertEqual(evidence["evidence"]["labels"]["node_uid"], uid)
        for tool in (jobs.SUMMARY, jobs.STATUS, jobs.EVIDENCE):
            with self.assertRaises(ToolError) as error:
                api.call(tool, lookup if tool == jobs.EVIDENCE else task, "second")
            self.assertEqual(error.exception.status, 404)
        reopened = self.open()
        self.assertEqual(reopened.call(jobs.START, self.start, "operator")["task_id"], task["task_id"])
        self.reg["plan"]["end_ms"] += 1
        revised = self.open()
        with self.assertRaises(ToolError):
            revised.call(jobs.STATUS, task, "operator")

    def test_scope_and_request_validation(self):
        api = self.open()
        for user, fields in [("", {}), ("other", {}), ("operator", {"url": "https://example.invalid"}),
                             ("operator", {"owner": "second"}), ("operator", {"budget": 99}),
                             ("operator", {"plan_id": "../x"})]:
            with self.assertRaises(ToolError):
                api.call(jobs.START, dict(self.start, **fields), user)
        with self.assertRaises(ValueError):
            jobs.registry(self.path, "different")
        with closing(api.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM inspection_jobs").fetchone()[0], 0)

    def test_report_bound_and_unique_ids(self):
        self.reg["plan"] = plan_for(1024)
        self.reg["budget"]["prom_requests"] = 64
        api = self.open(fixture({f"node-{i:04d}" for i in range(128)}))
        result = api.call(jobs.START, dict(plan_id="fleet-001"), "operator")
        api.close()
        report = api.call(jobs.SUMMARY, dict(task_id=result["task_id"]), "operator")
        self.assertLess(len(jobs.batch.encode(report)), 4000)
        self.assertGreater(report["summary"]["omitted_nodes"], 0)
        self.reg["plan"] = plan_for(1024)
        for i, row in enumerate(self.reg["plan"]["groups"][0]["inventory"]):
            row["vdie_id"] = str(i)
        api = self.open()
        result = api.call(jobs.START, dict(plan_id="fleet-001"), "operator")
        self.assertEqual(result["planned_queries"]["prom"], 1024)
        self.assertEqual(result["request_caps"]["prom"], 64)

    def test_in_flight_and_queue_bound(self):
        waiting, release = threading.Event(), threading.Event()
        def fetch(*args):
            waiting.set()
            release.wait(5)
            return fixture(set())(*args)
        api = self.open(fetch)
        self.addCleanup(release.set)
        result = api.call(jobs.START, self.start, "operator")
        self.assertTrue(waiting.wait(3))
        progress = api.call(jobs.SUMMARY, dict(task_id=result["task_id"]), "operator")
        with self.assertRaises(ToolError) as error:
            api.report(result["task_id"], "operator")
        self.assertEqual(error.exception.status, 409)
        self.assertNotIn("summary", progress)
        self.assertEqual(progress["state"], "running")
        with patch.object(jobs, "MAX_ACTIVE", 1), self.assertRaises(ToolError) as err:
            api.call(jobs.START, self.start, "second")
        self.assertEqual(err.exception.status, 429)
        release.set()

    def test_http_dispatch(self):
        api = self.open()
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.token = "local-test"
            server.tools = Tools(self.root / "tools.sqlite", None, "training")
            server.tools.inspections = api
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def call(tool, args, owner="operator", auth="local-test"):
                url = f"http://127.0.0.1:{server.server_port}/tools/{tool}"
                req = Request(url, data=json.dumps(args).encode(),
                              headers={"Authorization": "Bearer " + auth, "X-SRE-N9E-User": owner.encode().hex()})
                with urlopen(req, timeout=4) as reply:
                    return json.load(reply)
            try:
                for owner, token, status in [("operator", "wrong", 401), ("", "local-test", 403)]:
                    with self.assertRaises(HTTPError) as err:
                        call(jobs.START, self.start, owner, token)
                    self.assertEqual(err.exception.code, status)
                task = dict(task_id=call(jobs.START, self.start)["task_id"])
                api.close()
                self.assertEqual(call(jobs.STATUS, task)["state"], "completed")
                response = call(jobs.SUMMARY, task)
                self.assertEqual(response["report_path"], f"/api/n9e/sre-inspections/{task['task_id']}/report")
                def download(owner):
                    req = Request(f"http://127.0.0.1:{server.server_port}/inspections/report",
                                  data=json.dumps(task).encode(), headers={"Authorization": "Bearer local-test",
                                  "X-SRE-N9E-User": owner.encode().hex()})
                    with urlopen(req, timeout=4) as reply:
                        self.assertEqual(reply.headers["Cache-Control"], "no-store")
                        self.assertEqual(reply.headers.get_content_type(), "text/html")
                        return reply.read().decode()
                self.assertIn('node-a', download("operator"))
                with self.assertRaises(HTTPError) as err:
                    download("second")
                self.assertEqual(err.exception.code, 404)
                sample = response["summary"]["examples"][0]
                self.assertIn("evidence", call(jobs.EVIDENCE, dict(task, ref=sample["ref"], node_uid="node-a")))
                with self.assertRaises(HTTPError) as err:
                    call(jobs.SUMMARY, task, "second")
                self.assertEqual(err.exception.code, 404)
            finally:
                server.shutdown()
                thread.join()
