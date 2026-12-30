import unittest

from modules.cluster_inspection.src import fleet, report, rules
from modules.cluster_inspection.tests.test_log_evidence import engine, plan, row, lab, normalize_line
from modules.cluster_inspection.lab.fleet_budget import fixture


def storage_plan():
    targets = [dict(node_uid=node, device="disk0") for node in ("n1", "n2")]
    p = plan()
    p["groups"] = [dict(metrics=[m], inventory=targets) for m in (rules.READ_TIME, rules.READS)]
    p.update(max_gap_ms=1000, policy=dict(revision="test-v1", thresholds={
        rules.READ_TIME: dict(op="ge", limit=.25, consecutive=1)},
        storage=[dict(**t, backend="pool-a", source_ref="mapping-1") for t in targets]))
    return p


def disks(source, path, fields, timeout):
    body = fixture(set())(source, path, fields, timeout)
    for series in body.get("data", {}).get("result", []):
        times = [lab.START/1000+i for i in range(3)]
        values = [0, 1, 2] if series["metric"]["__name__"] == rules.READ_TIME else [0, 4, 8]
        series["values"] = [[t, str(v)] for t, v in zip(times, values)]
    return body


class PolicyTests(unittest.TestCase):
    def inspect(self, p, fetch, **kwargs):
        rows = []
        summary = fleet.inspect_fleet(p, fetch=fetch, trusted_prom=True, emit=rows.append, **kwargs)
        return summary, report.render(rows)

    def test_storage_requires_aligned_independent_hosts(self):
        p = storage_plan()
        s, html = self.inspect(p, disks)
        self.assertEqual(s["policy"]["counts"], {"candidate": 2})
        self.assertEqual(s["policy"]["shared_storage_windows"], 1)
        self.assertEqual(s["signal_nodes"], 0)
        self.assertIn("pool-a", html)
        p["policy"]["storage"][0]["backend"] = "pool-b"
        self.assertEqual(self.inspect(p, disks)[0]["policy"]["shared_storage_windows"], 0)
        p["policy"]["thresholds"][rules.READ_TIME]["op"] = "gt"
        self.assertEqual(self.inspect(p, disks)[0]["policy"]["counts"], {"not_met": 2})

    def test_stale_and_bad_denominator_never_signal(self):
        def fetch(*args):
            data = disks(*args)
            for r in data.get("data", {}).get("result", []):
                if r["metric"]["__name__"] == rules.READS:
                    r["values"] = [[t, "0"] for t, _ in r["values"]]
            return data
        p = storage_plan()
        self.assertEqual(self.inspect(p, fetch)[0]["policy"]["counts"], {"unknown": 2})
        p["end_ms"] += 1001
        self.assertEqual(self.inspect(p, disks)[0]["policy"]["counts"], {"unknown": 2})
        p["policy"]["storage"][0]["device"] = "other"
        with self.assertRaises(ValueError):
            self.inspect(p, lambda *_: self.fail("unvalidated fetch"))

    def test_gauge_tail_and_gap(self):
        p = plan()
        m = "npu_chip_info_temperature"
        p["groups"][0]["metrics"] = [m]
        p.update(max_gap_ms=1000, policy=dict(revision="temp-v1", thresholds={
            m: dict(op="ge", limit=70, consecutive=2)}))
        def fetch(*args):
            data = disks(*args)
            for r in data.get("data", {}).get("result", []):
                r["values"] = [[t, str(v)] for (t, _), v in zip(r["values"], (40, 70, 75))]
            return data
        self.assertEqual(self.inspect(p, fetch)[0]["policy"]["counts"], {"candidate": 1})
        p["max_gap_ms"] = 500
        self.assertEqual(self.inspect(p, fetch)[0]["policy"]["counts"], {"unknown": 1})

    def test_multi_code_one_event_versioned_knowledge(self):
        p = plan()
        p["policy"] = dict(revision="site-v1", knowledge=[dict(code_family="cann.error_code", code="EI9999",
                                                               product_version="v1", check="verify component")])
        r = normalize_line(lab.RUNTIME+"event_id=0x0000002A error code=EI9999 error code=EI9999",
                           dict(lab.CHIP, product_version="v1"), 1)
        self.assertEqual(len(r["codes"]), 2)
        s, html = self.inspect(p, engine([r, r]))
        self.assertEqual(s["log_evidence"]["groups"], 1)
        self.assertIn("EI9999", html)
        self.assertIn("verify component", html)
        r["product_version"] = "v2"
        self.assertNotIn("verify component", self.inspect(p, engine([r]))[1])

    def test_log_pagination_rejects_drift_and_respects_quota(self):
        for cap, drift, expected in ((1, False, "truncated"), (2, False, "complete"), (2, True, "unknown")):
            calls = []
            def fetch(source, path, fields, timeout):
                body = engine([])(source, path, fields, timeout)
                if source == "es":
                    i = len(calls)
                    calls.append(fields)
                    if i:
                        self.assertEqual(fields["search_after"], [lab.START, "0"*64])
                    code = str(i)*64
                    body["hits"] = dict(total=dict(value=2+int(drift and i), relation="eq"),
                                        hits=[dict(_id=str(i), _source=dict(row(), event_id=code), sort=[lab.START,code])])
                return body
            s, _ = self.inspect(plan(), fetch, budget=fleet.Budget(es_requests=cap, log_pages=2))
            self.assertEqual(s["queries"]["es"], {expected: 1})
            self.assertEqual(len(calls), cap)
            self.assertEqual(s["additional_log_pages"], cap-1)
