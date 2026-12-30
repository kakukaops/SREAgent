import json
import unittest
from pathlib import Path

from modules.step_trace.lab.xing.xing_macro import demo, diagnose


class MacroTest(unittest.TestCase):
    def setUp(self):
        self.c = json.loads((Path(__file__).parents[1] / "fixtures/xing/config.json").read_text())
        self.batch = demo(self.c)

    def change(self, **values):
        for w in self.batch["windows"]:
            for step in w["steps"][5:]:
                for row in step["rows"]:
                    if row["rank"] == 10:
                        row.update(values)
        return diagnose(self.c, self.batch)

    def test_compute(self):
        result = self.change()
        self.assertEqual(len(result["groups"]), 4)
        hit, = result["candidates"]
        self.assertEqual((hit["rank"], hit["overlap_steps"]), (10,2))
        self.assertEqual(hit["evidence"][6]["tp"][0]["hint"], "review_compute")

    def test_wait(self):
        hit, = self.change(upstream_wait_ms=20, compute_ms=70)["candidates"]
        self.assertEqual(hit["evidence"][7]["shard"][0]["hint"], "trace_upstream")
        self.assertFalse(self.change(progress_ms=100)["candidates"])

    def test_load(self):
        result = self.change(expert_tokens=256)
        self.assertFalse(result["candidates"])
        self.assertEqual(len(result["skipped"]), 16)

    def test_common(self):
        for w in self.batch["windows"]:
            for step in w["steps"][5:]:
                for row in step["rows"]:
                    row["progress_ms"] = 120
        result = self.change()
        self.assertEqual(len(result["common_shift"]), 8)
        self.assertFalse(result["groups"])

    def test_incomplete(self):
        self.batch["windows"] = self.batch["windows"][:4]
        self.batch["windows"][0]["steps"][-1]["rows"].pop()
        self.assertEqual(self.change()["compared_windows"], 0)
        self.batch["version"] = "wrong"
        with self.assertRaises(ValueError):
            self.change()
