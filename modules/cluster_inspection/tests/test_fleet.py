import json
import tempfile
import threading
import time
import unittest
from collections import Counter
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from urllib.parse import parse_qs
from pathlib import Path
from unittest.mock import patch

from modules.cluster_inspection.lab.fleet_budget import fixture, plan_for
from modules.cluster_inspection.src import batch, fleet

EXAMPLE = Path(__file__).parents[1] / "examples/fleet.json"


class FleetTests(unittest.TestCase):
    def test_all_groups_validated_before_access(self):
        for reason in ("duplicate", "cluster", "metrics", "unknown"):
            plan = plan_for(20)
            group = dict(plan["groups"][0])
            if reason == "cluster":
                group["cluster_id"] = "foreign"
            if reason == "metrics":
                group["metrics"] = ["up"]
            if reason == "unknown":
                group["inventory"] = [dict(node_uid="n1", vdie_id="0", extra="unexpected")]
            plan["groups"].append(group)
            with self.assertRaises(ValueError):
                fleet.inspect_fleet(plan, fetch=lambda *a: self.fail("invalid plan reached backend"))

    def test_non_rectangular_inventory_and_many_metrics(self):
        plan = plan_for(1025)
        group = plan["groups"][0]
        group["metrics"] = group["metrics"] + ["npu_chip_info_utilization"]
        rows = []
        result = fleet.inspect_fleet(plan, fetch=fixture({"node-0000"}), trusted_prom=True, emit=rows.append)
        self.assertEqual(result["targets"], 1025)
        self.assertEqual(result["target_metric_pairs"], {"observed": 1025*9})
        self.assertEqual(result["batches"], {"prom": 18, "es": 2})
        self.assertEqual(result["queries"]["prom"], {"complete": 81})
        self.assertEqual(result["health_signal_nodes"], 1)
        self.assertEqual(len(next(r for r in rows if r["kind"] == "node")["evidence"]), 8)
        self.assertEqual(rows[-1]["kind"], "summary")
        self.assertEqual(result["coverage"], "complete")

    def test_signal_nodes_and_log_dedup_across_groups(self):
        plan = json.loads(EXAMPLE.read_text())
        plan["groups"].append(dict(inventory=[{"node_uid": "node-a"}],
                                   metrics=["node_pressure_cpu_waiting_seconds_total"]))
        calls = []
        def fetch(source, path, fields, timeout):
            if source == "es":
                calls.append(fields["query"]["bool"]["filter"])
            return fixture({"node-a"})(source, path, fields, timeout)
        result = fleet.inspect_fleet(plan, fetch=fetch, trusted_prom=True)
        self.assertEqual(result["entities"], {"node_uid": 2, "switch_uid": 1})
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["health_signal_nodes"], 1)
        self.assertEqual(result["examples"][0]["pairs"], 2)
        self.assertEqual(result["targets"], 7)
        self.assertEqual(result["coverage"], "complete")

    def test_query_caps_and_previous_signal_survive(self):
        calls = Counter()
        def fetch(source, path, fields, timeout):
            calls[source] += 1
            if source == "prom" and calls[source] == 2:
                raise TimeoutError
            return fixture({"node-0000"})(source, path, fields, timeout)
        result = fleet.inspect_fleet(plan_for(1024), fetch=fetch, trusted_prom=True,
                                    budget=fleet.Budget(size=64, prom_workers=1, prom_requests=2, es_requests=1))
        self.assertEqual(calls, {"prom": 2, "es": 1})
        self.assertEqual(result["coverage"], "partial")
        self.assertEqual(result["health_signal_nodes"], 1)
        self.assertEqual(result["queries"]["es"]["not_queried"], 1)
        self.assertEqual(result["target_metric_pairs"], {"observed": 64, "failed": 64, "not_queried": 8064})

    def test_one_deadline_for_all_batches(self):
        now = [20.0]
        calls = []
        def fetch(source, path, fields, timeout):
            calls.append((source, timeout))
            now[0] += 2
            return fixture(set())(source, path, fields, timeout)
        with patch.object(batch.time, "monotonic", side_effect=lambda: now[0]):
            result = fleet.inspect_fleet(plan_for(1024), fetch=fetch, budget=fleet.Budget(seconds=1, prom_workers=1))
        self.assertTrue(calls)
        self.assertTrue(all(0 < t <= 1 for _, t in calls))
        self.assertEqual(result["issues"]["deadline"], len(calls))
        self.assertEqual(result["issues"]["budget_exhausted"], 65-len(calls))
        self.assertEqual(result["coverage"], "partial")

    def test_bounded_concurrency_and_frozen_window(self):
        active, peak = Counter(), Counter()
        lock = threading.Lock()
        def fetch(source, path, fields, timeout):
            with lock:
                active[source] += 1
                peak[source] = max(peak[source], active[source])
            if source == "prom":
                self.assertEqual(fields["time"], "1767225900.000")
            else:
                bounds = fields["query"]["bool"]["filter"][-1]["range"]["@timestamp"]
                self.assertEqual((bounds["gte"], bounds["lte"]), (1767225600000, 1767225900000))
            time.sleep(.002)
            with lock:
                active[source] -= 1
            return fixture(set())(source, path, fields, timeout)
        result = fleet.inspect_fleet(plan_for(128), fetch=fetch, budget=fleet.Budget(size=8))
        self.assertLessEqual(peak["prom"], 2)
        self.assertEqual(peak["es"], 1)
        self.assertEqual(result["coverage"], "partial")  # no independent Prometheus guarantee
        self.assertEqual(result["queries"]["prom"], {"unknown": 128})

    def test_8192_keeps_detail_outside_model_context(self):
        signals = {f"node-{i:04d}" for i in range(1024)}
        result = fleet.inspect_fleet(plan_for(8192), fetch=fixture(signals), trusted_prom=True)
        self.assertEqual(result["queries"], {"prom": {"complete": 512}, "es": {"complete": 8}})
        self.assertEqual(result["health_signal_nodes"], 1024)
        self.assertEqual(len(result["examples"])+result["omitted_nodes"], 1024)
        self.assertLessEqual(len(batch.encode(result)), batch.SUMMARY_BYTES)

    def test_loopback_preserves_results_and_avoids_duplicate_es_requests(self):
        hits = []
        backend = fixture({"node-a"})

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path.startswith("/api/v1/query"):
                    args = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
                    source = "prom"
                else:
                    args, source = json.loads(raw), "es"
                hits.append(source)
                if source == "prom" and "network_status" in args["query"]:
                    self.send_error(503)
                    return
                result = backend(source, self.path, args, 5)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(batch.encode(result))

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                with patch.dict("os.environ", SRE_INSPECTION_PROM_URL=url, SRE_INSPECTION_ES_URL=url,
                                SRE_INSPECTION_PROM_TOKEN="", SRE_INSPECTION_ES_TOKEN=""):
                    result = fleet.inspect_fleet(json.loads(EXAMPLE.read_text()), trusted_prom=True)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(Counter(hits), {"prom": 5, "es": 2})
        self.assertEqual(result["queries"]["prom"], {"complete": 3, "failed": 2})
        self.assertEqual(result["coverage"], "partial")
        self.assertEqual(result["issues"], {"http_503": 2})
        self.assertEqual(result["health_signal_nodes"], 1)

    def test_cli_emits_one_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.jsonl"
            buf = StringIO()
            with patch("sys.argv", ["fleet", str(EXAMPLE), str(path)]), \
                    patch.dict("os.environ", {"SRE_INSPECTION_PROM_URL": "", "SRE_INSPECTION_ES_URL": ""}), \
                    redirect_stdout(buf):
                fleet.main()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            summary = json.loads(buf.getvalue())
            self.assertEqual(summary["coverage"], "partial")
            self.assertEqual(json.loads(path.read_text().splitlines()[-1]), dict(summary, kind="summary"))
