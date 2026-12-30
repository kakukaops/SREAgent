"""Two loopback services: the real task/attachment handlers and synthetic telemetry endpoints."""
import json
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs
from urllib.request import Request, urlopen

from modules.assistant.src.tools import Handler, Tools
from modules.cluster_inspection.lab import report_demo as demo
from modules.cluster_inspection.src import batch, service
from .test_report import tables


class Backend(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        source = "prom" if self.path == "/api/v1/query" else "es"
        fields = {k: v[0] for k, v in parse_qs(raw.decode()).items()} if source == "prom" else json.loads(raw)
        if not self.headers.get("Authorization") == "Bearer local-" + source:
            self.send_error(401)
            return
        try:
            data = demo.fetch(source, self.path, fields, 5)
        except TimeoutError:
            self.send_error(503)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(batch.encode(data))


def serve(stack, handler):
    server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), handler))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    stack.callback(thread.join)
    stack.callback(server.shutdown)
    return server, f"http://127.0.0.1:{server.server_port}"


class ReportHttpTests(unittest.TestCase):
    def test_authorized_investigation_download_and_lookup(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            registered = root / "registry.json"
            plan = demo.plan()
            item = dict(plan=plan, users=["ops"], budget={}, verified_prom=True)
            registered.write_text(json.dumps(dict(namespace="training", plans=[item])))
            _, backend = serve(stack, Backend)
            stack.enter_context(patch.dict("os.environ", SRE_DIAGNOSIS_MODULES="cluster_inspection",
                                           SRE_INSPECTION_PROM_URL=backend, SRE_INSPECTION_ES_URL=backend,
                                           SRE_INSPECTION_PROM_TOKEN="local-prom", SRE_INSPECTION_ES_TOKEN="local-es"))
            server, url = serve(stack, Handler)
            server.token = "local-service"
            server.tools = Tools(root/"tools.db", None, "training")
            api = service.Inspections(root/"jobs.db", "training", registered)
            stack.callback(api.close)
            server.tools.inspections = api

            def call(tool, args):
                path = "/inspections/report" if tool == "download" else "/tools/" + tool
                req = Request(url + path, data=batch.encode(args), headers={
                    "Authorization": "Bearer local-service", "X-SRE-N9E-User": "ops".encode().hex()})
                with urlopen(req, timeout=5) as stream:
                    if tool == "download":
                        return stream.read().decode()
                    return json.load(stream)

            task = dict(task_id=call(service.START, dict(plan_id=plan["inspection_id"]))["task_id"])
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = call(service.STATUS, task)
                if state["state"] not in ("queued", "running"):
                    break
                time.sleep(.05)
            self.assertEqual(state["state"], "completed")
            response = call(service.SUMMARY, task)
            self.assertLess(len(batch.encode(response)), 4000)
            self.assertEqual(response["summary"]["issues"], {"http_503": 1})
            grid = tables(call("download", task))
            self.assertEqual({r[0] for r in grid["signals"]}, {"node-a", "node-b"})
            self.assertEqual({r[1] for r in grid["baseline"]}, {"node-0000"})
            self.assertIn("node-c", grid["gap"][0][-1])
            domain = call(service.EVIDENCE, dict(task, ref=grid["domains"][0][0]))
            self.assertEqual(domain["event"]["supporting_nodes"], 2)
            event = call(service.EVIDENCE, dict(task, ref=domain["evidence"]["event_ref"]))
            context = call(service.EVIDENCE, dict(task, ref=event["event"]["log_lookup"]["ref"]))
            log = call(service.EVIDENCE, dict(task, ref=context["evidence"]["ref"]))
            self.assertEqual(log["evidence"]["id"], "synthetic-ref")
