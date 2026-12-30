"""Nightingale transport contract with local HTTP responses, no production traffic."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from modules.cluster_inspection.src import batch, nightingale, service, workflow
from modules.cluster_inspection.tests.test_site_mapping import backend
from modules.cluster_inspection.tests.test_events import backend as event_backend

EXAMPLES = Path(__file__).parents[1] / "examples"
TOKEN = "a" * 48
IDS = {"prom": 7, "es": 9}


class NightingaleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = json.loads((EXAMPLES/"site-registry.json").read_text())
        self.item = self.config["plans"][0]
        self.item.update(nightingale=IDS, verified_prom=True)
        self.calls = []
        self.reply = backend
        self.status = 200
        test = self

        class Endpoint(BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                test.calls.append((self.path, self.headers, data))
                self.send_response(test.status)
                if test.status == 302:
                    self.send_header("Location", "/not-allowed")
                self.end_headers()
                if test.status != 200:
                    return
                prefix, _, path = self.path.partition("/api/n9e/proxy/")
                if prefix or not path:
                    raise AssertionError(self.path)
                identity, tail = path.split("/", 1)
                if identity == "7":
                    fields = {k: v[0] for k, v in parse_qs(data.decode()).items()}
                    result = test.reply("prom", "/"+tail, fields, 5)
                else:
                    result = test.reply("es", "/"+tail, json.loads(data), 5)
                self.wfile.write(json.dumps(result).encode())

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        env = patch.dict(os.environ, SRE_INSPECTION_QUERY_URL=f"http://127.0.0.1:{server.server_port}",
                         SRE_INSPECTION_N9E_TOKEN=TOKEN,
                         SRE_TOOLS_TOKEN="tools", SRE_INSPECTION_PROM_TOKEN="never-forward")
        env.start()
        self.addCleanup(env.stop)

    def open(self):
        path = self.root/"registry.json"
        path.write_text(json.dumps(self.config))
        api = service.Inspections(self.root/"db", "training", path, clock=lambda: 1767225900)
        self.addCleanup(api.close)
        return api

    def test_fixed_wire_and_report(self):
        api = self.open()
        task = api.call(service.START, {"plan_id": "site-demo"}, "operator")["task_id"]
        api.close()
        result = api.call(service.SUMMARY, {"task_id": task}, "operator")
        self.assertEqual(result["summary"]["coverage"], "complete")
        self.assertEqual(len(self.calls), 3)
        self.assertEqual({c[0] for c in self.calls}, {"/api/n9e/proxy/7/api/v1/query",
            "/api/n9e/proxy/9/demo-device-events/_search?allow_partial_search_results=false"})
        for path, headers, data in self.calls:
            self.assertEqual(headers["X-User-Token"], TOKEN)
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("X-SRE-Owner", headers)
            self.assertNotIn("X-SRE-Group", headers)
            if path.endswith("/query"):
                self.assertEqual(parse_qs(data.decode())["time"], ["1767225900.000"])
            else:
                self.assertTrue(json.loads(data)["track_total_hits"])
        self.assertNotIn(TOKEN.encode(), api.report(task, "operator"))

    def test_workflow_entry_points(self):
        self.config = json.loads((EXAMPLES/"workflow-registry.json").read_text())
        self.reply = event_backend()
        for item in self.config["plans"]:
            item["workflow"].pop("datasource")
            item.update(nightingale=IDS, verified_prom=True)
        api = self.open()
        manual = api.call(workflow.MANUAL, dict(job_name="train-a", end_ms=1767225900000), "operator")
        alert = api.submit_alert(dict(rule_id=42, event_id=999, trigger_time=1767225900))
        daily, = api.tick()
        api.close()
        tasks = {daily, manual["task_id"], alert["task_id"]}
        self.assertEqual(len(tasks), 3)
        for task in tasks:
            status = api.call(service.SUMMARY, {"task_id": task}, "operator")
            self.assertEqual(status["state"], "completed")
            self.assertIn("report_path", status)
        self.assertGreaterEqual(len(self.calls), 9)
        self.assertTrue(all(h["X-User-Token"] == TOKEN for _, h, _ in self.calls))

    def test_prom_only_no_es_requests(self):
        self.item["nightingale"] = {"prom": 7}
        api = self.open()
        task = api.call(service.START, {"plan_id": "site-demo"}, "operator")["task_id"]
        api.close()
        data = api.call(service.BRIEF, dict(task_id=task), "operator")
        self.assertEqual(data["state"], "completed")
        self.assertEqual(data["batch_coverage"], "partial")
        self.assertEqual(data["logs"]["coverage"], "not_configured")
        self.assertGreater(data["metrics"]["observed"], 0)
        self.assertTrue(self.calls)
        self.assertTrue(all("/proxy/7/" in path for path, *_ in self.calls))
        self.assertIn("分领域覆盖与判定", api.report(task, "operator").decode())

    def test_anonymous_and_registration(self):
        original = service.fingerprint(self.item)
        self.item["nightingale"] = dict(IDS, es=11)
        self.assertNotEqual(original, service.fingerprint(self.item))
        for ids in [dict(IDS, prom=True), dict(IDS, es=7), dict(IDS, prom=0), {"es": 9}, "TRAINING"]:
            self.item["nightingale"] = ids
            with self.assertRaises(ValueError):
                service.validate_registry(self.config, "training")
        self.item["nightingale"] = IDS
        with patch.dict(os.environ, SRE_INSPECTION_QUERY_URL="http://remote"), self.assertRaises(ValueError):
            service.validate_registry(self.config, "training")
        with patch.dict(os.environ, SRE_INSPECTION_N9E_TOKEN=""):
            query = nightingale.reader(self.item)
            query("prom", "/api/v1/query", {"query": "site_chip_fault"}, 5)
        headers = self.calls[-1][1]
        self.assertNotIn("X-User-Token", headers)
        self.assertNotIn("Authorization", headers)

    def test_rejection_no_direct_retry(self):
        query = nightingale.reader(self.item)
        for source, path in [("es", "/a/_bulk"), ("prom", "/api/v1/write"), ("es", "/../_search")]:
            with self.assertRaises(ValueError):
                query(source, path, {}, 1)
        for code in [302, 403, 429, 502]:
            self.status = code
            with patch.object(batch, "post", side_effect=AssertionError("direct connection")):
                self.assertEqual(batch.request(query, "prom", "/api/v1/query", {}, time.monotonic()+3),
                                 (None, "failed", f"http_{code}"))
        self.assertEqual(len(self.calls), 4)

    def test_parallel_large_response_and_incomplete_metadata(self):
        query = nightingale.reader(self.item)
        payload = dict(warnings=["partial"], data="a"*70000)
        self.reply = lambda *_: payload
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda _: query("prom", "/api/v1/query", {"query": "up"}, 4), range(16)))
        self.assertEqual(replies, [payload]*16)
        self.reply = lambda *_: {"timed_out": True, "_shards": {"failed": 1}}
        self.assertEqual(query("es", "/events/_search?allow_partial_search_results=false", {}, 4), self.reply())

    def test_same_window_direct_and_proxy_diagnostics(self):
        def inspect(fetch):
            rows = []
            result = service.fleet.inspect_fleet(self.item["plan"], site=self.item["site_mapping"],
                trusted_prom=True, namespace="training", fetch=fetch, emit=rows.append)
            return result, sorted(json.dumps(row, sort_keys=True) for row in rows)

        query = nightingale.reader(self.item)
        self.assertEqual(inspect(backend), inspect(query))

        def partial(source, *args):
            response = backend(source, *args)
            if source == "prom":
                response["warnings"] = ["partial"]
            else:
                response["timed_out"] = True
            return response

        self.reply = partial
        direct = inspect(partial)
        self.assertEqual(direct[0]["coverage"], "partial")
        self.assertEqual(direct, inspect(query))
        self.status = 403
        self.assertEqual(inspect(query)[0]["coverage"], "partial")
