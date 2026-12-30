import unittest

from modules.cluster_inspection.src.coverage_check import check_coverage
from modules.observability.src.a3_switch_telemetry import switch_samples
from modules.observability.src.metric_names import SWITCH_COUNTER
from modules.observability.src.npu_metric_catalog import BY_KEY


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.inventory = [dict(cluster_id="a", node_uid=node, vdie_id="0") for node in ("n1", "n2")]
        self.metric = BY_KEY["health"].official
        self.rows = [dict(metric=self.metric, labels=labels, timestamp_ms=100, value=0)
                     for labels in self.inventory]

    def run_check(self, rows, status="complete"):
        return check_coverage(self.inventory, rows, metric=self.metric,
                              identity=("cluster_id", "node_uid", "vdie_id"),
                              start_ms=90, end_ms=100, query_status=status)

    def test_zero_is_present_duplicates_do_not_inflate_counts(self):
        report = self.run_check(self.rows + self.rows)
        self.assertTrue(report["complete"])
        self.assertEqual(report["counts"], {"observed": 2})

    def test_absence_depends_on_backend_status(self):
        for status in ("complete", "truncated", "unknown"):
            result = self.run_check(self.rows[:1], status)
            self.assertFalse(result["complete"])
            self.assertEqual(result["counts"], {"observed": 1, "missing" if status == "complete" else status: 1})
        for status in ("failed", "not_queried"):
            self.assertEqual(self.run_check([], status)["counts"], {status: 2})
        self.assertFalse(self.run_check(self.rows, "truncated")["complete"])

    def test_misaligned_data_does_not_fill_gaps(self):
        row = self.rows[0]
        report = self.run_check([dict(row, labels=dict(row["labels"], cluster_id="b")),
                                 dict(row, timestamp_ms=89), dict(row, timestamp_ms=101),
                                 dict(row, metric="other"), dict(row, value=float("nan"))])
        self.assertEqual(report["counts"], {"missing": 2})
        self.assertEqual(report["rejected"], dict(other_metric=1, outside_inventory=1, outside_window=2, invalid=1))

    def test_reject_ambiguous_inventory(self):
        for inventory in ([], self.inventory * 2, [dict(node_uid="n1")]):
            self.inventory = inventory
            with self.assertRaises(ValueError):
                self.run_check([])

    def test_existing_switch_adapter(self):
        record = dict(cluster_id="a", switch_uid="sw", port="p1", model="x", firmware="1",
                      event_time="2026-01-01T00:00:00Z", data={"drops": 0})
        samples = switch_samples(record, dict(model="x", firmware="1", fields={"rx_discards": ["drops"]}))
        stamp = samples[0]["timestamp_ms"]
        result = check_coverage([record, dict(record, port="p2")], samples, metric=SWITCH_COUNTER,
                                identity=("cluster_id", "switch_uid", "port"),
                                start_ms=stamp-1000, end_ms=stamp, query_status="complete")
        self.assertEqual(result["counts"], {"observed": 1, "missing": 1})
