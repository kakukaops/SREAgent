import json
import unittest
from pathlib import Path

from modules.step_trace.lab.xing.xing_dependency import example, trace


class DependencyTest(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((Path(__file__).parents[1] / "fixtures/xing/config.json").read_text())
        self.batch = example(self.config)
        windows = self.batch["windows"]
        self.consumer = windows[0]["steps"][5]["rows"][2]
        self.local, self.peer = windows[4]["steps"][5]["rows"]

    def first(self):
        return trace(self.config, self.batch)["paths"][0]

    def test_upstream(self):
        self.batch["windows"] = self.batch["windows"][:5]
        path = self.first()["path"]
        self.assertEqual([n["rank"] for n in path], [10,138])
        self.assertEqual(path[-1]["review"], ["compute_ms"])

    def test_clock(self):
        self.local["ready_ms"] = 99.9
        self.assertEqual(self.first()["stop"], "ambiguous_last_input")
        self.peer["clock_id"] = "different"
        self.assertEqual(self.first()["stop"], "unverified_dependency")

    def test_tail(self):
        self.peer["ready_ms"] = 81
        self.assertEqual(self.first()["stop"], "review_collective_or_clock")

    def test_missing(self):
        self.consumer.pop("producer_id")
        self.assertEqual(self.first()["stop"], "missing_link")

    def test_unmatched_work(self):
        self.peer["expert_tokens"] *= 2
        self.assertEqual(self.first()["stop"], "unmatched_window")

    def test_same_step_only(self):
        self.batch["windows"][4]["steps"].pop(5)
        self.assertEqual(len(self.first()["path"]), 1)

    def test_hidden(self):
        self.consumer["need_ms"] = 103
        self.assertEqual(self.first()["stop"], "blocking_not_proven")
