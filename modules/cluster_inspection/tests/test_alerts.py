"""Nightingale 9.4 active/history contracts, delivery paths and degraded evidence."""
import json
import os
import threading
import time
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from modules.cluster_inspection.src import alerts, service, workflow
from modules.cluster_inspection.tests.test_events import backend
from modules.cluster_inspection.tests.test_workflow import EXAMPLE, END, MANUAL

START = END//1000 - 300
NOW = END//1000+100
SPEC = dict(sources=[dict(endpoint="TRAINING", group_id=7, datasource_id=9, verified=True,
                          rules=True, labels={"node_uid":"host"})],
            page_size=2, max_pages=5, seconds=4, history_seconds=3600)


def event(i, first, recovery=0, **extra):
    r = dict(id=i, hash="same", group_id=7, datasource_id=9, first_trigger_time=first,
             trigger_time=first, last_eval_time=recovery or first, is_recovered=int(bool(recovery)),
             recover_time=recovery, rule_id=42, severity=2, rule_name="device", tags=["cluster_id=lab-a3", "host=node-b"])
    return dict(r, **extra)


def fixture(active=None, past=None, *, fail=None, calls=None):
    if active is None:
        active = [event(10, START+20, tags_map={"host":"node-b"}), event(9, START-300, hash="before")]
    if past is None:
        past = [event(32, END//1000+1, NOW), event(31, START-20, NOW-1, hash="slow", severity=1),
                event(30, START+20, last_eval_time=NOW-2), event(29, START+1, START+10),
                event(28, START-15, START, hash="boundary")]
    def query(endpoint, path, params, timeout):
        if calls is not None:
            calls.append((path, params))
        if path == fail:
            raise TimeoutError()
        if path == alerts.PATHS["rules"]:
            return dict(err="", dat=[dict(group_id=7, id=42, disabled=1)])
        rows = active if path == alerts.PATHS["active"] else past
        offset = (params["p"]-1)*params["limit"]
        return dict(dat=dict(list=rows[offset:offset+params["limit"]], total=len(rows)), err="")
    return query


class AlertTests(TestCase):
    def setUp(self):
        self.cfg = json.loads(EXAMPLE.read_text())
        self.item = self.cfg["plans"][0]
        self.item.update(verified_prom=True, alert_scan=deepcopy(SPEC))
        self.spec = self.item["alert_scan"]
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)/"reg.json"

    def scan(self, fetch):
        alerts.validate(self.spec)
        return alerts.scan(self.item, "training", {}, NOW, time.monotonic()+5, fetch)

    def open(self, fetch, query=None):
        self.path.write_text(json.dumps(self.cfg))
        api = service.Inspections(self.path.with_suffix(".sqlite"), "training", self.path, fetch=fetch,
                                  clock=lambda: END/1000+1, alert_fetch=query or fixture())
        self.addCleanup(api.close)
        return api

    def test_window_crossing_recovery_pages_and_repetition(self):
        calls = []
        data = self.scan(fixture(calls=calls))
        self.assertEqual(data["summary"]["coverage"], "complete")
        self.assertEqual(data["summary"]["states"], {"active":2, "recovered":3})
        self.assertEqual(data["events"][0]["recover_ms"], (NOW-1)*1000)
        self.assertEqual(data["events"][0]["rule_now"], "disabled")
        self.assertEqual([e["records"] for e in data["events"] if e["status"]=="active" and e["fingerprint"]=="same"],
                         [{"active":10, "history":30}])
        active = next(p for path,p in calls if path == alerts.PATHS["active"])
        self.assertNotIn("stime", active)
        history = [p for path,p in calls if path == alerts.PATHS["history"]]
        self.assertEqual(history[0]["etime"], NOW)
        self.assertEqual(history[1]["cursor_id"], 31)
        self.assertTrue(all(p["bgid"]==7 and p["datasource_ids"]==9 and "rid" not in p for p in history))

    def test_unknown_labels_scope_exclusion_and_no_raw_logs(self):
        wrong = [event(11, START, tags=["cluster_id=other"]), event(10, START, tags=["cluster_id=lab-a3","namespace=other"]),
                 event(9, START, tags=[]), event(8, START, group_id=99), event(7, START, datasource_id=77),
                 event(6, START, tags=["cluster_id=lab-a3","job_uid=other"], annotations={"secret":"private"})]
        data = self.scan(fixture(wrong, []))
        self.assertEqual(data["summary"]["count"], 1)
        self.assertEqual(data["events"][0]["relation"], "different_job")
        self.assertEqual(data["summary"]["coverage"], "partial")
        self.assertNotIn("private", json.dumps(data))

    def test_failures_cannot_claim_no_alerts(self):
        self.assertEqual(self.scan(fixture([], []))["summary"]["coverage"], "complete")
        self.assertEqual(self.scan(fixture([], [], fail=alerts.PATHS["active"]))["summary"]["coverage"], "partial")
        self.spec["history_seconds"] = 2
        self.assertIn("history_limit", self.scan(fixture([], []))["streams"][1]["issues"])
        self.spec["max_pages"] = 1
        self.assertIn("incomplete_pages", self.scan(fixture())["streams"][1]["issues"])
        self.spec["sources"][0]["verified"] = False
        self.assertIn("unverified_scope", self.scan(fixture())["streams"][0]["issues"])

    def test_missing_callback_and_failed_rule_read_do_not_invent_facts(self):
        trigger = dict(trigger="alert", rule_id="42", event_id="not-found")
        s = alerts.scan(self.item, "training", trigger, NOW, time.monotonic()+3, fixture([], []))["summary"]
        self.assertEqual((s["count"], s["coverage"], s["callback"]), (0, "partial", "unconfirmed"))
        event_list = self.scan(fixture(fail=alerts.PATHS["rules"]))["events"]
        self.assertTrue(all(e["rule_now"] == "unknown" for e in event_list))

    def test_repeated_and_changing_pages_preserve_first_evidence(self):
        for drift in (True, False):
            def read(endpoint, path, params, timeout):
                if path != alerts.PATHS["active"]:
                    return fixture([], [])(endpoint, path, params, timeout)
                total = 3 if drift and params["p"] > 1 else 2
                return dict(err="", dat=dict(total=total, list=[event(1, START)]))
            s = self.scan(read)
            self.assertEqual((s["summary"]["coverage"], s["summary"]["count"]), ("partial", 1))
            self.assertIn("changing_total" if drift else "repeated_record", s["streams"][0]["issues"])

    def test_config_rejects_ambiguous_or_unbounded_grants(self):
        for spec in (dict(SPEC, max_pages=0), dict(SPEC, url="http://example.org"),
                     dict(SPEC, sources=SPEC["sources"]*2),dict(SPEC, sources=[dict(SPEC["sources"][0], group_id=0)])):
            with self.assertRaises(ValueError):
                alerts.validate(spec)

    def test_concurrent_sources_and_early_status(self):
        waiting, release = threading.Event(), threading.Event()
        def slow(*args):
            waiting.set()
            release.wait(4)
            return backend()(*args)
        api = self.open(slow)
        self.addCleanup(release.set)
        task = api.call(workflow.MANUAL, MANUAL, "operator")["task_id"]
        self.assertTrue(waiting.wait(2))
        deadline = time.monotonic()+2
        while time.monotonic()<deadline:
            status = api.call(service.STATUS, {"task_id":task}, "operator")
            if status["alerts"]["coverage"] != "pending":
                break
            time.sleep(.02)
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["alerts"]["count"], 5)
        release.set()

    def test_three_paths_same_window_and_report(self):
        self.item["workflow"]["interval_seconds"] = 300
        # Scheduler ends at the final millisecond of a period; no event lies in that 1 ms difference.
        clock = END//1000
        api = self.open(backend())
        api.clock = lambda:clock
        manual = api.call(workflow.MANUAL, MANUAL, "operator")["task_id"]
        callback = dict(rule_id=42, trigger_time=clock, first_trigger_time=START+20, tags_map={"cluster_id":"lab-a3"},
                        hash="same", is_recovered=False)
        incident = api.submit_alert(callback)["task_id"]
        scheduled = api.tick()[0]
        api.close()
        for task in (manual, incident, scheduled):
            info = api.call(service.SUMMARY, dict(task_id=task), "operator")
            self.assertEqual(info["alerts"]["count"],5)
            self.assertEqual(info["summary"]["signal_nodes"],2)
            self.assertIn("事故窗口告警",api.report(task,"operator").decode())
            if task == incident:
                self.assertEqual(info["alerts"]["callback"], "matched")
            with self.assertRaises(service.ToolError):
                api.call(service.EVIDENCE, dict(task_id=task, ref="alerts"), "other")
            first = api.call(service.EVIDENCE, dict(task_id=task, ref="alerts"), "operator")
            self.assertEqual(first["evidence"]["severity"], 1)

    def test_real_http_headers_and_degraded_source(self):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                url = urlsplit(self.path)
                calls.append((url.path, self.headers.get("X-User-Token"),parse_qs(url.query)))
                if url.path == alerts.PATHS["history"]:
                    self.send_error(503)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(dict(err="",dat=[] if url.path==alerts.PATHS["rules"] else
                                                 dict(list=[event(1,START)], total=1))).encode())
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as srv:
            thread = threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ,SRE_INSPECTION_TRAINING_N9E_URL=f"http://127.0.0.1:{srv.server_port}",
                                SRE_INSPECTION_TRAINING_N9E_TOKEN="local-test"):
                    api = self.open(backend(),alerts.get)
                    task = api.call(workflow.MANUAL,MANUAL,"operator")["task_id"]
                    api.close()
            finally:
                srv.shutdown()
                thread.join()
        info=api.call(service.SUMMARY,dict(task_id=task),"operator")
        self.assertEqual(info["alerts"]["coverage"],"partial")
        self.assertEqual(info["alerts"]["count"],1)
        self.assertEqual(info["summary"]["coverage"],"complete")
        self.assertIn("http_503",api.report(task,"operator").decode())
        self.assertTrue(all(c[1]=="local-test" for c in calls))
