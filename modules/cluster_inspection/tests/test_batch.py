"""Local fixtures exercise the operator CLI and the actual HTTP client."""
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from modules.cluster_inspection.src import batch

EXAMPLE = Path(__file__).parents[1] / "examples/batch.json"


def plan():
    return json.loads(EXAMPLE.read_text())


def prom(name, n=2):
    p = plan()
    return dict(status="success", data=dict(resultType="matrix", result=[
        dict(metric=dict(__name__=name, cluster_id=p["cluster_id"], **labels),
             values=[[1767225600, "1"], [1767225900, str(i)]])
        for i, labels in enumerate(p["inventory"][:n])]))


def logs():
    event = {"@timestamp": "2026-01-01T00:00:01Z", "cluster_id": "lab-a3",
             "node_uid": "node-a", "source": "synthetic", "kind": "a3_resource_event",
             "raw": "private text"}
    return dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                hits=dict(total=dict(value=1, relation="eq"), hits=[{"_id": "event", "_source": event}]))


class BatchTests(unittest.TestCase):
    def check(self, response=None, es=None, trusted=True):
        p = plan()
        p["metrics"] = p["metrics"][:1]
        def fetch(source, path, fields, timeout):
            return (response if response is not None else prom(p["metrics"][0])) if source == "prom" else es or logs()
        return batch.run_batch(p, fetch=fetch, trusted_prom=trusted)

    def test_presence_is_not_health(self):
        report = self.check()
        self.assertEqual(report["coverage"], "complete")
        self.assertEqual(batch.compact(report)["signal_pairs"], 1)
        self.assertNotIn("private text", str(report))

    def test_partial_or_missing(self):
        name = plan()["metrics"][0]
        body = prom(name, 1)
        self.assertEqual(self.check(body)["metrics"][0]["counts"]["missing"], 1)
        self.assertEqual(self.check(body, trusted=False)["metrics"][0]["counts"]["unknown"], 1)
        for change in (dict(warnings=["partial"]), dict(isPartial=True), dict(infos=["incomplete"])):
            report = self.check(dict(body, **change))
            self.assertEqual(report["metrics"][0]["counts"]["unknown"], 1)
        self.assertEqual(self.check({"status": "error"})["metrics"][0]["query_status"], "failed")
        self.assertEqual(self.check({})["metrics"][0]["query_status"], "unknown")

    def test_bad_points_and_scope(self):
        for value in ("NaN", "-1", "Inf", "invalid", "wrong_time", "wrong_cluster", "wrong_source", "duplicate"):
            body = prom(plan()["metrics"][0], 1)
            series = body["data"]["result"][0]
            series["values"] = [[1767225900, "0"]]
            if value == "wrong_cluster":
                series["metric"]["cluster_id"] = "another"
            elif value == "wrong_source":
                series["metric"]["source"] = "customer_observed"
            elif value == "wrong_time":
                series["values"][0][0] += 1
            elif value == "duplicate":
                body["data"]["result"].append(series)
            else:
                series["values"][0][1] = value
            result = self.check(body)["metrics"][0]
            self.assertEqual(result["counts"], {"unknown": 2})
            self.assertFalse(result["signals"])

    def test_log_integrity(self):
        for failure in ("wrong_time", "wrong_node", "inexact", "timeout", "shards", "more"):
            body = logs()
            event = body["hits"]["hits"][0]["_source"]
            if failure == "wrong_time":
                event["@timestamp"] = "2026-01-02T00:00:00Z"
            elif failure == "wrong_node":
                event["node_uid"] = "node-c"
            elif failure == "inexact":
                body["hits"]["total"]["relation"] = "gte"
            elif failure == "timeout":
                body["timed_out"] = True
            elif failure == "shards":
                body["_shards"]["failed"] = 1
            else:
                body["hits"]["total"]["value"] = 201
            result = self.check(es=body)
            self.assertEqual(result["coverage"], "partial")
            self.assertEqual(result["logs"]["query_status"], "truncated" if failure == "more" else "unknown")

    def test_failures_and_budget(self):
        for exc, status in [(TimeoutError, "failed"), (batch.TooLarge, "truncated")]:
            def broken(*args):
                raise exc
            report = batch.run_batch(plan(), fetch=broken)
            self.assertEqual(report["logs"]["query_status"], status)
            self.assertEqual(report["metrics"][0]["counts"], {status: 2})
        with patch.object(batch.time, "monotonic", side_effect=[0, 31, 32, 33]):
            report = batch.run_batch(plan(), fetch=lambda *args: self.fail("over budget"))
        self.assertEqual(report["logs"]["query_status"], "not_queried")

    def test_recovered_signal_and_sparse_code(self):
        p = plan()
        p["metrics"][1] = "npu_chip_info_error_code"
        def fetch(source, path, fields, timeout):
            if source == "es":
                return logs()
            if "error_code" in fields["query"]:
                return prom(p["metrics"][1], 0)
            body = prom(p["metrics"][0])
            body["data"]["result"][0]["values"] = [[1767225600, "0"], [1767225900, "1"]]
            return body
        report = batch.run_batch(p, fetch=fetch, trusted_prom=True)
        health, codes = report["metrics"]
        self.assertEqual(health["resources"][0]["last_value"], 1)
        self.assertEqual(health["resources"][0]["minimum"], 0)
        self.assertEqual(health["signals"][0]["timestamp_ms"], p["start_ms"])
        self.assertEqual(codes["counts"], {"no_event_series": 2})

    def test_invalid_plan_never_queries(self):
        for change in (dict(inventory=[]), dict(inventory=plan()["inventory"]*2),
                       dict(inventory=[dict(node_uid='a"', vdie_id="0")]),
                       dict(inventory=[dict(node_uid="a", vdie_id="1"), dict(node_uid="b", vdie_id="2")]),
                       dict(metrics=["up"]), dict(end_ms=1), dict(url="x")):
            with self.assertRaises(ValueError):
                batch.run_batch(dict(plan(), **change), fetch=lambda *args: self.fail("invalid request"))

    def test_summary_size_and_omissions(self):
        p = plan()
        p["inventory"] = [dict(node_uid=f"node-{i}", vdie_id="0") for i in range(128)]
        def fetch(src, path, fields, timeout):
            if src == "es":
                return logs()
            name = fields["query"].split("{")[0]
            return dict(status="success", data=dict(resultType="matrix", result=[
                dict(metric=dict(__name__=name, cluster_id=p["cluster_id"], **labels),
                     values=[[1767225900, "0"]]) for labels in p["inventory"]]))
        summary = batch.compact(batch.run_batch(p, fetch=fetch))
        self.assertLessEqual(len(batch.encode(summary)), 3200)
        self.assertEqual(summary["signal_pairs"], 256)
        self.assertEqual(summary["omitted"], 256-len(summary["examples"]))

    def test_loopback_http_cli(self):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/api/v1/query":
                    args = parse_qs(payload.decode())
                    result = prom(args["query"][0].split("{")[0])
                else:
                    args, result = json.loads(payload), logs()
                calls.append((self.path, args))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(batch.encode(result))

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory() as tmp:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            out = Path(tmp) / "report.json"
            buf = StringIO()
            try:
                with patch.dict(os.environ, SRE_INSPECTION_PROM_URL=url, SRE_INSPECTION_ES_URL=url,
                                SRE_INSPECTION_PROM_TOKEN="", SRE_INSPECTION_ES_TOKEN=""), redirect_stdout(buf), \
                        patch("sys.argv", ["batch", str(EXAMPLE), str(out), "--verified-prom-completeness"]):
                    batch.main()
            finally:
                server.shutdown()
                thread.join()
            self.assertEqual(json.loads(buf.getvalue())["coverage"], "complete")
            self.assertEqual(json.loads(out.read_text())["logs"]["events"][0]["id"], "event")
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(calls), 3)
            for _, fields in calls[:2]:
                self.assertEqual(fields["time"], ["1767225900.000"])
                self.assertIn('[300001ms]', fields["query"][0])
                self.assertIn('node_uid=~"node-a|node-b"', fields["query"][0])
            path, fields = calls[-1]
            self.assertIn("allow_partial_search_results=false", path)
            self.assertIn({"terms": {"node_uid.keyword": ["node-a", "node-b"]}}, fields["query"]["bool"]["filter"])
