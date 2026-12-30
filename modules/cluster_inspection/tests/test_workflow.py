"""Local end-to-end trials for the three production entry points and partial delivery."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from unittest.mock import patch
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from modules.assistant.src.tools import Handler, Tools, ToolError
from modules.assistant.tests.test_tools import read_kubernetes
from modules.cluster_inspection.src import service, workflow
from modules.cluster_inspection.tests.test_events import backend
from modules.cluster_inspection.tests.test_site_mapping import backend as site_backend

EXAMPLE = Path(__file__).parents[1]/"examples/workflow-registry.json"
END = 1767225900000
MANUAL = dict(job_name="train-a", end_ms=END, symptom="训练耗时增加")
ALERT = dict(rule_id=42, event_id=999, trigger_time=END//1000)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.root = Path(state.name)
        self.path = self.root/"registry.json"
        self.config = json.loads(EXAMPLE.read_text())
        self.item, self.daily = self.config["plans"]
        self.item["verified_prom"] = True
        self.cfg = self.item["workflow"]
        self.now = END/1000

    def save(self):
        self.path.write_text(json.dumps(self.config))

    def open(self, fetch=None, selector=None):
        self.save()
        api = service.Inspections(self.root/"db", "training", self.path, fetch=fetch or backend(),
                                  selector=selector, clock=lambda: self.now)
        self.addCleanup(api.close)
        return api

    def manual(self, api, **opts):
        return api.call(workflow.MANUAL, dict(MANUAL, **opts), "operator")

    def finish(self, api, task):
        api.close()
        query = dict(task_id=task)
        result = api.call(service.DIAGNOSIS, query, "operator")
        self.assertEqual(result["state"], "completed")
        return result["diagnosis"], api.report(task, "operator").decode()

    def test_native_preset_windows(self):
        self.daily["plan"]["inspection_id"] = "a3-inspection"
        for key in ("plan", "snapshot"):
            self.daily[key]["cluster_id"] = "synthetic-a3-1024"
        self.now += 1800
        api = self.open()
        preset = dict(plan_id="a3-inspection", last_minutes=10)
        for override in (dict(last_minutes=30), dict(last_minutes=True), dict(plan_id="workload-demo"),
                         dict(end_ms=END)):
            with self.assertRaises(ToolError):
                api.call(service.START, dict(preset, **override), "operator")
        with self.assertRaises(ToolError):
            api.call(service.START, preset, "other")
        self.assertEqual(api.call(workflow.HISTORY, {}, "operator")["items"], [])
        for minutes in (10, 15):
            row = api.call(service.START, dict(preset, last_minutes=minutes), "operator")
            self.assertEqual(row["end_ms"], int(self.now*1000))
            self.assertEqual(row["end_ms"]-row["start_ms"], minutes*60000)
            self.assertEqual(row["cluster_id"], "synthetic-a3-1024")
        api.close()
        self.assertEqual(len(api.call(workflow.HISTORY, {}, "operator")["items"]), 2)

    def test_native_preset_rejects_other_cluster(self):
        self.daily["plan"]["inspection_id"] = "a3-inspection"
        api = self.open()
        with self.assertRaises(ToolError):
            api.call(service.START, dict(plan_id="a3-inspection", last_minutes=10), "operator")
        self.assertEqual(api.call(workflow.HISTORY, {}, "operator")["items"], [])

    def test_shortcuts_scope_window_and_history(self):
        api = self.open()
        catalog = api.call(service.PLANS, {}, "operator")
        self.assertEqual({p["plan_id"] for p in catalog["items"]}, {"daily", "workload-demo"})
        self.assertEqual(api.call(service.PLANS, {}, "other")["items"], [])
        self.assertEqual(api.call(workflow.HISTORY, {}, "operator")["items"], [])
        args = dict(plan_id="daily", start_ms=END-60000, end_ms=END)
        for change in (dict(end_ms=END+1), dict(start_ms=True), dict(start_ms=END-600000),
                       dict(start_ms=END), dict(plan_id="missing")):
            with self.assertRaises(ToolError):
                api.call(service.START, dict(args, **change), "operator")
        with self.assertRaises(ToolError):
            api.call(service.START, args, "other")
        with ThreadPoolExecutor(2) as pool:
            tasks = list(pool.map(lambda _: api.call(service.START, args, "operator"), range(2)))
        self.assertEqual(tasks[0]["task_id"], tasks[1]["task_id"])
        self.assertEqual(tasks[0]["start_ms"], args["start_ms"])
        self.finish(api, tasks[0]["task_id"])
        self.assertEqual(len(api.call(workflow.HISTORY, {}, "operator")["items"]), 1)
        self.assertEqual(api.call(workflow.HISTORY, {}, "other")["items"], [])

    def test_shortcut_uses_named_workload(self):
        api = self.open()
        args = dict(plan_id="workload-demo", start_ms=END-60000, end_ms=END)
        task = api.call(service.START, args, "operator")
        self.assertEqual(task["task_id"], self.manual(api, start_ms=args["start_ms"], symptom="训练变慢")["task_id"])
        self.finish(api, task["task_id"])

    def test_manual_named_window_and_scope(self):
        api = self.open()
        trial = self.manual(api, end_ms=END-1000, symptom="<script>unsafe</script>")
        self.assertEqual(trial["end_ms"], END-1000)
        self.assertEqual(self.manual(api, end_ms=END-1000, symptom="<script>unsafe</script>")["task_id"], trial["task_id"])
        d, html = self.finish(api, trial["task_id"])
        self.assertEqual((d["signal_nodes"], d["member_nodes"], d["node"]), (2, 1, "node-b"))
        self.assertIn("分配设备", html)
        self.assertNotIn("<script>unsafe</script>", html)
        with self.assertRaises(ToolError):
            api.call(workflow.MANUAL, MANUAL, "stranger")
        with self.assertRaises(ToolError):
            self.manual(api, end_ms=END+1)
        with self.assertRaises(ToolError):
            self.manual(api, datasource="other")
        self.assertFalse(api.call(workflow.HISTORY, {}, "stranger")["items"])

    def test_multiple_attempts_do_not_auto_submit(self):
        another = deepcopy(self.item)
        another["plan"]["inspection_id"] = "retry"
        for r in [another["workload"], *another["workload"]["segments"]]:
            r["attempt_id"] = "try-3"
        another["workflow"].pop("rule_id")
        self.config["plans"].append(another)
        api = self.open()
        candidates = self.manual(api)
        self.assertEqual(candidates["state"], "ambiguous")
        self.assertEqual(candidates["total"], 2)
        self.assertFalse(api.history("operator", {})["items"])
        selected = self.manual(api, plan_id="retry")
        self.assertEqual(selected["preflight"]["workload"]["attempt_id"], "try-3")

    def test_alert_http_requires_dedicated_token_and_deduplicates(self):
        api = self.open()
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as srv:
            srv.token, srv.inspection_alert_token = "tools", "listener"
            srv.tools = Tools(self.root/"tools", None, "training")
            srv.tools.inspections = api
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()

            def send(payload, token="listener"):
                req = Request(f"http://127.0.0.1:{srv.server_port}/inspections/alert",
                              data=json.dumps(payload).encode(), headers={"Authorization": "Bearer "+token})
                with urlopen(req, timeout=4) as res:
                    self.assertEqual(res.status, 200)
                    return json.load(res)["task_id"]
            try:
                for data, token, code in [(ALERT, "tools", 401), (dict(ALERT, owner="operator"), "listener", 400),
                                          (dict(ALERT, rule_id=55), "listener", 409)]:
                    with self.assertRaises(HTTPError) as err:
                        send(data, token)
                    self.assertEqual(err.exception.code, code)
                with ThreadPoolExecutor(max_workers=4) as threads:
                    ids = list(threads.map(send, [ALERT]*4))
                self.assertEqual(len(set(ids)), 1)
                self.assertNotEqual(send(dict(ALERT, event_id=1000)), ids[0])
            finally:
                srv.shutdown()
                thread.join()
        self.assertEqual(len(api.history("operator", {})["items"]), 2)

    def test_schedule_new_windows_restart_and_expiration(self):
        api = self.open(site_backend)
        first, = api.tick()
        self.assertEqual(api.tick(), [first])
        self.now += 300
        second, = api.tick()
        self.assertNotEqual(first, second)
        api.close()
        api = self.open(site_backend)
        self.assertEqual(api.tick(), [second])
        self.assertEqual(len(api.history("operator", {})["items"]), 2)
        self.assertNotEqual(api.report(first, "operator"), api.report(second, "operator"))
        self.now += 86400
        self.assertEqual(api.tick(), [])

    def test_parallel_queue_deadline_and_recovery(self):
        entered, release = threading.Event(), threading.Event()
        calls = set()
        lock = threading.Lock()

        def blocked(*args):
            with lock:
                calls.add(threading.get_ident())
                if len(calls) >= 6:
                    entered.set()
            release.wait(4)
            return backend()(*args)

        api = self.open(blocked)
        self.addCleanup(release.set)
        self.manual(api)
        api.submit_alert(ALERT)
        self.assertTrue(entered.wait(3))
        task = api.submit_alert(dict(ALERT, event_id=1002))["task_id"]
        self.now += 120
        release.set()
        d, html = self.finish(api, task)
        self.assertEqual(d["stop"], "deadline")
        self.assertEqual(d["coverage"], "partial")
        self.assertIn("总时限已到", html)
        with closing(api.connect()) as db, db:
            db.execute("UPDATE inspection_jobs SET state='running' WHERE id=?", (task,))
        api = self.open(lambda *_: self.fail("expired task retried"))
        d, _ = self.finish(api, task)
        self.assertEqual(d["stop"], "deadline")

    def test_recovery_resumes_frozen_window_without_duplicate_details(self):
        api = self.open()
        task = self.manual(api)["task_id"]
        api.close()
        with closing(api.connect()) as db, db:
            db.execute("UPDATE inspection_jobs SET state='running' WHERE id=?", (task,))
        api = self.open()
        d, html = self.finish(api, task)
        self.assertEqual(d["member_nodes"], 1)
        self.assertIn("pod-b", html)

    def test_job_revocation_and_access_audit(self):
        self.cfg["job_name"] = "demo-train"
        for row in [self.item["workload"], *self.item["workload"]["segments"]]:
            row["job_uid"] = "job-owner"
        api = self.open()
        tools = Tools(self.root/"tools", read_kubernetes, namespace="training")
        tools.inspections = api
        args = dict(job_name="demo-train", pod_uid="pod-failed")
        submitted = tools.call("start_faultdiag", args, owner="operator")
        task = self.manual(api, job_name="demo-train")["task_id"]
        api.close()
        self.item["users"] = ["second"]
        self.cfg["automation_user"] = "second"
        self.save()
        with self.assertRaises(ToolError):
            tools.call("get_faultdiag_result", {"task_id": submitted["task_id"]}, owner="operator")
        with self.assertRaises(ToolError):
            api.report(task, "operator")
        with closing(api.connect()) as db:
            self.assertGreaterEqual(db.execute("SELECT count(*) FROM inspection_audit WHERE status=404").fetchone()[0], 2)

    def test_budget_and_selector_failure_keep_report(self):
        self.cfg.update(model_selector=True, token_budget=1)
        api = self.open(selector=lambda *_: self.fail("budget bypass"))
        d, html = self.finish(api, self.manual(api)["task_id"])
        self.assertEqual(d["stop"], "token_budget")
        self.assertIn("补证预算不足", html)
        self.cfg["token_budget"] = 4096
        api = self.open(selector=lambda *_: ("not-allowed", 10))
        d, html = self.finish(api, self.manual(api)["task_id"])
        self.assertEqual(d["stop"], "selector_error")
        self.assertIn("node-b", html)

    def test_selector_bounded_and_stop(self):
        self.cfg["model_selector"] = True
        def choose(facts, cap, timeout):
            self.assertNotIn("node-b", str(facts))
            self.assertEqual(cap, 16)
            return ("stop" if facts["checked"] else "device", 80)
        api = self.open(selector=choose)
        d, _ = self.finish(api, self.manual(api)["task_id"])
        self.assertEqual((d["stop"], d["tokens"], len(d["steps"])), ("model_stop", 160, 1))

    def test_focused_requery_on_es_gap_has_no_duplicate_or_scope_expansion(self):
        calls = []
        def fetch(source, path, fields, timeout):
            if source == "es":
                calls.append(fields)
                if len(calls) <= 2:
                    raise TimeoutError()
            return backend()(source, path, fields, timeout)
        api = self.open(fetch)
        d, _ = self.finish(api, self.manual(api)["task_id"])
        self.assertEqual(d["stop"], "no_gain")
        self.assertEqual(len(calls), 3)
        self.assertIn({"terms":{"node_uid.keyword":["node-b"]}}, calls[-1]["query"]["bool"]["filter"])
        self.assertEqual(d["coverage"], "partial")

    def test_real_http_datasource_isolation_and_selector(self):
        from urllib.parse import parse_qs
        calls = []
        data = backend()

        class Local(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                calls.append((self.path, self.headers["Authorization"], raw))
                if self.path == "/selector":
                    response = dict(choices=[dict(message=dict(content="stop"))], usage=dict(total_tokens=99))
                elif self.path == "/api/v1/query":
                    fields = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
                    response = data("prom", self.path, fields, 2)
                else:
                    response = data("es", self.path, json.loads(raw), 2)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(response).encode())

            def log_message(self, *_):
                pass

        self.cfg["model_selector"] = True
        with ThreadingHTTPServer(("127.0.0.1", 0), Local) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{srv.server_port}"
            try:
                with patch.dict(os.environ, SRE_INSPECTION_TRAINING_PROM_URL=url,
                                SRE_INSPECTION_TRAINING_ES_URL=url, SRE_INSPECTION_TRAINING_PROM_TOKEN="metric",
                                SRE_INSPECTION_TRAINING_ES_TOKEN="logs", SRE_INSPECTION_MODEL_URL=url+"/selector",
                                SRE_INSPECTION_MODEL="test", SRE_INSPECTION_MODEL_TOKEN="model",
                                SRE_INSPECTION_PROM_URL="http://127.0.0.1:1"):
                    api = self.open(service.batch.post)
                    diagnosis, html = self.finish(api, self.manual(api)["task_id"])
            finally:
                srv.shutdown()
                thread.join()
        self.assertEqual(diagnosis["stop"], "model_stop")
        self.assertEqual(diagnosis["tokens"], 99)
        self.assertEqual(diagnosis["coverage"], "complete")
        self.assertEqual(len(calls), 8)
        for path, auth, raw in calls:
            key = {"/api/v1/query": "metric", "/selector": "model"}.get(path, "logs")
            self.assertEqual(auth, "Bearer "+key)
            if path == "/selector":
                self.assertNotIn(b"node-b", raw)
                self.assertNotIn(b"train-a", raw)
        self.assertNotIn("Bearer", html)

    def test_partial_reports_for_step_or_source_limits(self):
        self.cfg["max_steps"] = 0
        api = self.open()
        d, _ = self.finish(api, self.manual(api)["task_id"])
        self.assertEqual(d["stop"], "step_limit")
        self.cfg["max_steps"] = 4
        self.item["budget"] = dict(es_requests=1)
        api = self.open()
        d, _ = self.finish(api, self.manual(api)["task_id"])
        self.assertEqual(d["stop"], "source_budget")
        self.assertEqual(d["candidate"], "network_health")
        self.assertEqual(d["impact"], "unconfirmed")

    def test_single_nightingale_event_and_recovery(self):
        api = self.open()
        event = dict(rule_id=42, trigger_time=END//1000-20, first_trigger_time=END//1000-30,
                     tags_map=dict(cluster_id="lab-a3", attempt_id="try-2"), is_recovered=False, hash="abcd")
        first = api.submit_alert(event)
        self.assertEqual(api.submit_alert(dict(event, trigger_time=END//1000)), first)
        self.assertFalse(api.submit_alert(dict(event, is_recovered=True))["accepted"])
        with self.assertRaises(ToolError):
            api.submit_alert(dict(event, tags_map=dict(attempt_id="try-1")))
        self.assertEqual(len(api.history("operator", {})["items"]), 1)
