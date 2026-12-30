"""Two wire formats for one incident. No customer data, network or model required."""
import json
import tempfile
import unittest
from pathlib import Path

from modules.cluster_inspection.src import fleet, report, rules, service
from modules.cluster_inspection.tests.test_batch import logs, prom

EXAMPLE = Path(__file__).parents[1] / "examples/site-registry.json"


def backend(source, path, fields, timeout):
    if source == "prom":
        name = rules.CHIP if "chip" in fields["query"] and "network" not in fields["query"] else rules.NETWORK
        data = prom(name)
        if fields["query"].startswith("site_"):
            for row in data["data"]["result"]:
                key = row["metric"]
                row["metric"] = dict(__name__="site_chip_fault" if name == rules.CHIP else "site_network_ok",
                                     cluster=key["cluster_id"], host_uid=key["node_uid"], die=key["vdie_id"],
                                     origin="synthetic")
                if name == rules.CHIP:
                    for point in row["values"]:
                        point[1] = str(1 - int(point[1]))
        return data
    body = logs()
    hit = body["hits"]["hits"][0]
    hit["_source"]["component"] = "driver"
    if path.startswith("/demo-device-events/"):
        hit.update(_index="demo-device-events", _source=dict(
            cluster="lab-a3", origin="synthetic", host_uid="node-a", event_kind="a3_resource_event",
            event_time="2026-01-01T08:00:01+08:00", ns="training", module="driver"))
    else:
        hit["_source"]["namespace"] = "training"
        hit["_source"]["@timestamp"] = "2026-01-01T08:00:01+08:00"
    return body


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(EXAMPLE.read_text())
        self.item = self.config["plans"][0]
        self.plan = self.item["plan"]
        self.site = self.item["site_mapping"]

    def inspect(self, fetch=backend, **opts):
        rows = []
        summary = fleet.inspect_fleet(self.plan, site=self.site, fetch=fetch, trusted_prom=True,
                                      namespace="training", emit=rows.append, **opts)
        return summary, rows

    def test_query_and_response_equivalence(self):
        calls = {}

        def fetch(source, path, fields, timeout):
            calls.setdefault(source, []).append((path, fields))
            return backend(source, path, fields, timeout)

        mapped, rows = self.inspect(fetch)
        self.assertEqual(mapped["coverage"], "complete")
        self.assertEqual(mapped["examples"][0]["node_uid"], "node-a")
        self.assertEqual(mapped["correlated_targets"], 1)
        self.assertIn('site_chip_fault{cluster="lab-a3",host_uid=~"node-a|node-b",die="0"}', calls["prom"][0][1]["query"])
        path, fields = calls["es"][0]
        self.assertTrue(path.startswith("/demo-device-events/_search"))
        self.assertIn({"terms": {"host_uid": ["node-a", "node-b"]}}, fields["query"]["bool"]["filter"])
        self.assertIn({"term": {"ns": "training"}}, fields["query"]["bool"]["filter"][-1]["bool"]["should"])
        self.assertEqual(fields["sort"], [{"event_time": "asc"}])
        self.assertIn("module", fields["_source"])
        self.assertNotIn("site_chip_fault", json.dumps(rows))
        self.assertIn("demo-v1", report.render(rows))
        self.site = None
        standard, original = self.inspect()
        self.assertEqual(mapped.pop("mapping_revision"), "demo-v1")
        self.assertEqual(mapped, standard)
        for stream in (original, rows):
            stream.sort(key=lambda r: r.get("ref", ""))
        for row in rows:
            row.pop("mapping_revision", None)
        self.assertEqual(original, rows)

    def test_missing_mappings_never_issue_fallback_requests(self):
        del self.site["metrics"][rules.CHIP]
        self.site["logs"] = None
        calls = []

        def fetch(*args):
            calls.append(args)
            return backend(*args)

        summary, rows = self.inspect(fetch, budget=fleet.Budget(prom_requests=1))
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][2]["query"].startswith("site_network_ok"))
        self.assertEqual(summary["target_metric_pairs"], {"observed": 2, "not_queried": 2})
        self.assertEqual(summary["issues"], {"unmapped_metric": 1, "unmapped_logs": 1})
        self.assertEqual(summary["coverage"], "partial")
        self.assertIn("unmapped_metric", report.render(rows))
        rows[-1]["coverage"] = "complete"
        with self.assertRaises(ValueError):
            report.render(rows)

    def test_bad_config_fails_before_queries(self):
        for section, key, value in [
            ("labels", "node_uid", "die"), ("labels", "source", "__name__"),
            ("metrics", rules.CHIP, {"name": "missing_polarity"}),
            ("metrics", rules.CHIP, {"name": "site_network_ok", "healthy": 1}),
            ("metrics", rules.CHIP, {"name": "bad{}", "healthy": 1}),
            ("logs", "index", "any*"), ("logs", "fields", {}),
        ]:
            with self.subTest(section=section, key=key):
                original = self.site[section][key]
                self.site[section][key] = value
                with self.assertRaises(ValueError):
                    self.inspect(lambda *args: self.fail("unexpected request"))
                self.site[section][key] = original

    def test_wrong_origin_index_namespace_and_unknown_enum(self):
        def fetch(*args):
            data = backend(*args)
            if args[0] == "es":
                hit = data["hits"]["hits"][0]
                hit["_index"] = index
                hit["_source"]["ns"] = namespace
            else:
                for row in data["data"]["result"]:
                    row["values"][-1][1] = "9"
                    row["metric"]["origin"] = origin
            return data

        for index, namespace, origin, reason in [
            ("wrong", "training", "synthetic", "invalid_or_unknown_value"),
            ("demo-device-events", "wrong", "other", "wrong_source"),
        ]:
            summary, _ = self.inspect(fetch)
            self.assertEqual(summary["signal_nodes"], 0)
            self.assertIn(reason, summary["issues"])
            self.assertIn("invalid_event", summary["issues"])

    def test_time_scale(self):
        self.plan["groups"] = [dict(inventory=[dict(node_uid="node-a", device="sda")], metrics=[rules.READ_TIME])]
        self.site["labels"].pop("vdie_id")
        self.site["labels"]["device"] = "disk"
        self.site["metrics"] = {rules.READ_TIME: dict(name="read_ms", scale=0.001)}

        def fetch(*args):
            if args[0] == "es":
                return backend(*args)
            data = prom("read_ms", 1)
            data["data"]["result"][0].update(metric=dict(__name__="read_ms", host_uid="node-a", disk="sda",
                                                          cluster="lab-a3", origin="synthetic"),
                                               values=[[1767225600, "500"], [1767225900, "1500"]])
            return data

        _, rows = self.inspect(fetch)
        metric = next(r for r in rows if r.get("metrics"))["metrics"][0]
        self.assertEqual(metric["resources"][0]["last_value"], 1.5)

    def test_registry_rejects_duplicate_polarity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            path.write_text(EXAMPLE.read_text().replace('"healthy": 0', '"healthy": 1, "healthy": 0'))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                service.registry(path, "training")

    def test_conflicting_summary_or_revision_is_rejected(self):
        _, rows = self.inspect()
        rows[-1]["mapping_revision"] = "other"
        with self.assertRaises(ValueError):
            report.render(rows)
        self.site["logs"] = None
        _, rows = self.inspect()
        rows[-1]["coverage"] = "complete"
        rows[-1]["issues"] = {}
        with self.assertRaises(ValueError):
            report.render(rows)

    def test_registered_job_and_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "db"
            api = service.Inspections(store, "training", EXAMPLE, fetch=backend)
            try:
                started = api.call(service.START, {"plan_id": "site-demo"}, "operator")
            finally:
                api.close()
            self.assertEqual(started["mapping_revision"], "demo-v1")
            self.assertEqual(started["missing_metric_mappings"], 0)
            self.assertEqual(started["planned_queries"], {"prom": 2, "es": 1})
            task = started["task_id"]
            self.assertIn("demo-v1", api.report(task, "operator").decode())
            query = {"task_id": task}
            self.assertEqual(api.call(service.SUMMARY, query, "operator")["summary"]["coverage"], "partial")
            self.site["revision"] = "demo-v2"
            path = Path(tmp) / "updated.json"
            path.write_text(json.dumps(self.config))
            api = service.Inspections(store, "training", path, fetch=backend)
            try:
                with self.assertRaises(service.ToolError) as denied:
                    api.report(task, "operator")
                self.assertEqual(denied.exception.status, 404)
            finally:
                api.close()
