"""Kubernetes and scheduler evidence through registry, execution and SRE report."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from modules.cluster_inspection.src import history, service
from modules.cluster_inspection.tests.test_events import backend
from modules.cluster_inspection.tests.test_workload import EXAMPLE

BASE = EXAMPLE.parent / "history"


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.raw = [history.load(BASE/f"snapshot-{n}.json") for n in "ab"]
        self.points = list(map(history.observe, self.raw))
        self.periods = history.load(BASE/"periods.json")

    def build(self):
        return history.build(BASE/"template.json", "training", "workload-demo", self.points, self.periods)

    def test_order_independence_and_registered_investigation(self):
        config, audit = self.build()
        self.assertEqual(config["plans"][0]["workload"]["segments"],
                         history.load(EXAMPLE)["plans"][0]["workload"]["segments"])
        self.points.reverse()
        self.periods.reverse()
        self.points.append(deepcopy(self.points[0]))
        self.assertEqual(self.build(), (config, audit))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"registry.json"
            config["plans"][0]["verified_prom"] = True
            history.publish(path, config)
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                history.publish(path, {})
            api = service.Inspections(Path(tmp)/"db", "training", path, fetch=backend())
            try:
                start = api.call(service.START, {"plan_id": "workload-demo"}, "operator")
            finally:
                api.close()
            task = start["task_id"]
            job = api.call(service.SUMMARY, {"task_id": task}, "operator")["summary"]["workload"]
            self.assertEqual(job["scope_id"], audit["workload"]["scope_id"])
            self.assertEqual(job["marks"], {"member": 1, "other_device": 1})
            self.assertIn("pod-b", api.report(task, "operator").decode())

    def test_no_interpolation_or_open_ended_binding(self):
        self.points.pop()
        config, result = self.build()
        self.assertEqual(result["periods_without_observation"], 1)
        self.assertEqual(result["workload"]["gaps"], 1)
        segments = config["plans"][0]["workload"]["segments"]
        self.assertEqual(segments[0]["end_ms"], self.periods[0]["end_ms"])
        self.assertEqual(len(segments), 1)
        self.periods.clear()
        config, result = self.build()
        self.assertEqual(config["plans"][0]["workload"]["segments"], [])
        self.assertEqual(result["workload"]["gaps"], 1)

    def test_capture_spanning_switch_or_conflicting_at_same_time(self):
        second = self.points[1]
        second["started_us"] = second["observed_us"] - 6000000
        with self.assertRaises(ValueError):
            self.build()
        second["started_us"] = second["observed_us"] = self.points[0]["observed_us"]
        with self.assertRaises(ValueError):
            self.build()

    def test_rejects_bad_history(self):
        for row, key, value in [
            (self.periods[1], "start_ms", self.periods[0]["end_ms"]),
            (self.periods[1], "table_version", "old"),
            (self.periods[1], "pod_uids", ["pod-a"]),
            (self.periods[0]["scope"], "attempt_id", "previous"),
            (self.periods[0]["scope"], "job_uid", "same-name"),
            (self.periods[0]["scope"], "inventory_revision", "stale"),
            (self.points[0], "roster_id", "edited"),
        ]:
            with self.subTest(key=key):
                old = row[key]
                row[key] = value
                with self.assertRaises(ValueError):
                    self.build()
                row[key] = old

    def test_same_host_multiple_pods_require_unique_allocation(self):
        raw = self.raw[0]
        pods = raw["pods"]["items"]
        other = deepcopy(pods[0])
        other["metadata"]["uid"] = "second"
        pods.append(other)
        with self.assertRaises(ValueError):
            history.observe(raw)
        other["metadata"]["annotations"] = {"huawei.com/AscendReal": "npu-1"}
        self.assertEqual(history.observe(raw), self.points[0])

    def test_ranktable_and_inventory_conflicts(self):
        raw = self.raw[0]
        pod = raw["pods"]["items"][0]
        for row, key, value in [
            (raw["inventory"][0], "allocation_token", ""),
            (raw["inventory"][0], "exporter_vdie_id", ""),
            (pod["metadata"], "annotations", {}),
            (pod["status"], "phase", "Failed"),
            (raw["rank_table"]["metadata"], "ownerReferences", []),
            (raw["rank_table"]["metadata"], "namespace", "other"),
            (raw, "expected_ranks", [0, 1]),
            (raw, "expected_ranks", [0, 0]),
            (raw["nodes"], "items", raw["nodes"]["items"] * 2),
        ]:
            with self.subTest(key=key):
                original = row[key]
                row[key] = value
                with self.assertRaises(ValueError):
                    history.observe(raw)
                row[key] = original

    def test_read_only_capture_uses_existing_kubectl_adapter(self):
        raw = self.raw[0]
        config = history.load(BASE/"capture.json")
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"inventory.json"
            history.publish(path, raw["inventory"])
            config["inventory_file"] = str(path)
            replies = [{"metadata": {"uid": raw["workload_uid"]}}, raw["pods"],
                       raw["nodes"]["items"][0], raw["rank_table"]]
            with patch("modules.topology.src.import_rank_snapshots.check_output",
                       side_effect=[json.dumps(v) for v in replies]) as read:
                result = history.collect(config)
            self.assertTrue(all("get" in call.args[0] for call in read.call_args_list))
            self.assertEqual(read.call_count, 4)
            self.assertEqual(result["roster"]["scope"]["source"], "customer_observed")
            self.assertNotIn("allocation_token", json.dumps(result))
            self.assertNotIn("annotations", json.dumps(result))
            self.assertLessEqual(result["started_us"], result["observed_us"])

    def test_capture_rejects_reused_name_and_unexpected_config(self):
        config = history.load(BASE/"capture.json")
        with patch.object(history, "capture", return_value=dict(workload_uid="replacement")) as capture:
            with self.assertRaises(ValueError):
                history.collect(config)
            with self.assertRaises(ValueError):
                history.collect(dict(config, rank_table_file="local"))
            self.assertEqual(capture.call_count, 1)
