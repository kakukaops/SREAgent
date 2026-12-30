"""Offline observations, not a live Nightingale service."""
import json
import unittest

from modules.cluster_inspection.src.coverage_check import check_coverage
from modules.cluster_inspection.src.query_contract import assess_builtin


class QueryContractTests(unittest.TestCase):
    def test_log_limits_and_partial_shards(self):
        for count, total, expected in [(50, 501, "truncated"), (500, 501, "truncated"),
                                       (50, 50, "unknown"), (0, 0, "unknown")]:
            result = dict(total=total, count=count, items=[{}] * count or None)
            self.assertEqual(assess_builtin("query_log", json.dumps(result)).status, expected)
        for count in (True, -1, 2):
            result = dict(total=10, count=count, items=[{}])
            self.assertEqual(assess_builtin("query_log", json.dumps(result)).reason, "inconsistent_log_counts")

    def test_observation_projection(self):
        for tool in ("query_prometheus", "query_log"):
            for text, expected in [("Error: timeout", "failed"), ("(观测过长已截断：原始 ...", "truncated"),
                                   ("{...\n... (truncated)", "truncated"), ("{", "unknown"),
                                   ("(历史工具结果已因上下文长度限制清理；如需该数据请重新调用对应工具)", "unknown")]:
                self.assertEqual(assess_builtin(tool, text).status, expected)
        # A log message itself is not a tool error.
        text = json.dumps(dict(total=1, count=1, items=[{"message": "Error: timeout"}]))
        self.assertEqual(assess_builtin("query_log", text).status, "unknown")

    def test_inventory_gap_requires_independent_completion(self):
        inventory = [dict(cluster_id="lab", node_uid="A", vdie_id=str(i)) for i in range(2)]
        samples = [dict(metric="health", labels=inventory[0], value=1, timestamp_ms=99000)]
        def run(status):
            return check_coverage(inventory, samples, metric="health", identity=("cluster_id", "node_uid", "vdie_id"),
                                  start_ms=90000, end_ms=100000, query_status=status)
        result = dict(query_type="instant", result_type="matrix", query="health[10s]",
                      data=[dict(metric=inventory[0], values=[[99, "1"]])])
        for warnings in ([], ["partial response"]):
            status = assess_builtin("query_prometheus", json.dumps(dict(result, warnings=warnings)))
            self.assertEqual(run(status.status)["counts"], {"observed": 1, "unknown": 1})
        self.assertEqual(run("complete")["counts"], {"observed": 1, "missing": 1})
