"""Report integrity, evidence boundaries and completeness across the two storage paths."""
import json
import re
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from modules.cluster_inspection.lab import report_demo as demo
from modules.cluster_inspection.lab.fleet_budget import plan_for, fixture
from modules.cluster_inspection.src import batch, fleet, report, service


def records(plan=None, fetch=demo.fetch):
    rows = []
    fleet.inspect_fleet(plan or demo.plan(), trusted_prom=True, fetch=fetch, emit=rows.append)
    return rows


def tables(html):
    payload = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    return {key: rows for key, _, _, rows in json.loads(payload[1])}


class ReportTests(unittest.TestCase):
    def test_mixed_case(self):
        rows = records()
        html = report.render(rows)
        self.assertEqual(html, (demo.ROOT/"docs/report-example.html").read_text())
        grid = tables(html)
        self.assertEqual({r[0] for r in grid["signals"]}, {"node-a", "node-b"})
        self.assertEqual({r[1] for r in grid["baseline"]}, {"node-0000"})
        self.assertEqual({r[1] for r in grid["domains"]}, {"sw-1"})
        self.assertIn("node-c", grid["gap"][0][-1])
        self.assertEqual(len(grid["logs"]), 1)
        self.assertIn("合成回放", html)
        self.assertIn("36 / 37", html)

    def test_omitted_summary_does_not_hide_nodes(self):
        names = {f"node-{i:04d}" for i in range(128)}
        rows = records(plan_for(1024), fixture(names))
        self.assertGreater(rows[-1]["omitted_nodes"], 0)
        self.assertEqual({r[0] for r in tables(report.render(rows))["signals"]}, names)

    def test_incomplete_or_cross_scope_data(self):
        rows = records()
        for data in (rows[1:], rows[:-1], rows+[rows[-1]], rows[:2]+rows[1:],
                     [dict(rows[0], cluster_id="other")]+rows[1:],
                     [r for r in rows if r["kind"] != "log_context"],
                     [r for r in rows if r["kind"] != "domain_event"],
                     [r for r in rows if r["kind"] != "batch"]):
            with self.assertRaises(ValueError):
                report.render(data)

    def test_no_automatic_health_conclusion(self):
        text = report.render(records(plan_for(8), fixture(set())))
        self.assertIn("未见信号也不保证健康", text)
        self.assertNotIn("signals", tables(text))

    def test_inert_payload_and_file_permissions(self):
        rows = records()
        marker = '</script><img src=x onerror="alert(1)">'
        rows[0]["inspection_id"] = rows[-1]["inspection_id"] = marker
        next(r for r in rows if r["kind"] == "log_event")["evidence"][0]["code"] = marker
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            src, dest = p/"in.jsonl", p/"out.html"
            src.write_bytes(b"".join(batch.encode(row)+b"\n" for row in rows))
            with patch("sys.argv", ["report", str(src), str(dest)]):
                report.main()
                with self.assertRaises(FileExistsError):
                    report.main()
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
            html = dest.read_text()
            self.assertNotIn(marker, html)
            self.assertEqual(tables(html)["logs"][0][4], marker)

    def test_same_views_from_sqlite_and_stream(self):
        item = dict(plan=demo.plan(), users=["ops"], budget={}, verified_prom=True)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"registry.json"
            path.write_text(json.dumps(dict(namespace="training", plans=[item])))
            api = service.Inspections(Path(temp)/"db", "training", path, fetch=demo.fetch)
            try:
                task = api.call(service.START, dict(plan_id=item["plan"]["inspection_id"]), "ops")["task_id"]
            finally:
                api.close()
            persisted = tables(api.report(task, "ops").decode())
            # The service has a frozen per-domain ledger. Raw JSONL has only batches.
            self.assertGreaterEqual(len(persisted.pop("inspection_domains")), 8)
            self.assertEqual(persisted, tables(demo.render()))
            with closing(api.connect()) as db, db:
                db.execute("DELETE FROM inspection_details WHERE job=? AND ref LIKE 'prom-%'", (task,))
            with self.assertRaises(service.ToolError) as err:
                api.report(task, "ops")
            self.assertEqual(err.exception.status, 409)
