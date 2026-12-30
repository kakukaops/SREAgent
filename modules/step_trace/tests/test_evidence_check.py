import json
import unittest

from modules.step_trace.lab.evidence_check import audit, group, render, sample, unique


class EvidenceChecks(unittest.TestCase):
    def test_reference_and_missing_points(self):
        x = sample()
        self.assertEqual(audit(x)["values"]["gain"], 20)
        del x["points"]["S"]
        result = audit(x)
        self.assertEqual(result["missing"], ["S"])
        self.assertIsNone(result["values"]["transfer"])
        self.assertEqual(result["values"]["tail"], 5)
        self.assertIsNone(result["values"]["gain"])

    def test_aggregates_require_all_siblings(self):
        for field in ("tp_ready", "other_finish"):
            x = sample()
            x[field].popitem()
            self.assertIsNone(audit(x)["values"]["gain"])

    def test_clock_or_order(self):
        x = sample()
        x["points"]["E"] = 90
        self.assertIsNone(audit(x)["values"]["gain"])
        x = sample()
        x["clock_ref"] = ""
        out = audit(x)["values"]
        self.assertIsNone(out["late"])
        self.assertEqual(out["wait"], 27)

    def test_summary_without_raw_times(self):
        op = dict(members=[10,138],ready_ms={"10":80,"138":100}, clock_error_ms=.1,
                  clock_alignment_ref="lab", group_id="shard", sequence_id="8",
                  same_operation_and_bytes=True, transfer_ms=5)
        self.assertEqual(group(op)["latest"],138)
        self.assertIsNone(group(dict(op,clock_error_ms=10))["latest"])
        self.assertIsNone(group(dict(op,ready_ms={"138":100}))["latest"])
        with self.assertRaises(ValueError):
            group(dict(op,members=[10,10]))

    def test_ambiguous_json_and_html(self):
        with self.assertRaises(ValueError):
            json.loads('{"B":1,"B":2}',object_pairs_hook=unique)
        doc = render([audit(dict(sample(), run="<script>"))])
        self.assertNotIn("<script>",doc)
