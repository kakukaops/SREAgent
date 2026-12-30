import json
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from modules.step_trace.src.isolation.fault_isolation import analyze_window
from modules.simulation.src.generate_training_topology import generate, project, topology
from modules.simulation.src.topology_backend_replay import METRIC_DIMENSIONS, attach_metrics, joined_window, scope


class TopologyBackendJoinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name) / "replay"
        generate(cls.root)
        cls.snapshot = topology()
        rows = (cls.root / "fabric-inventory/links.ndjson").read_text().splitlines()
        cls.inventory = {row["link_id"]: row for row in map(json.loads, rows)}

    def samples(self, case):
        folder = self.root / case
        rows = [json.loads(line) for line in (folder / "elasticsearch.bulk.ndjson").read_text().splitlines()[1::2]]
        metrics = defaultdict(dict)
        for line in (folder / "prometheus.prom").read_text().splitlines():
            if line.startswith("#"):
                continue
            name, rest = line.split("{", 1)
            name = name.removeprefix("sre_sim_")
            labels, value = rest.rsplit("}", 1)
            fields = {key: json.loads(item) for key, item in (label.split("=", 1) for label in labels.split(","))}
            metrics[name][fields[METRIC_DIMENSIONS[name]]] = float(value)
        for line in (self.root / "npu-snapshot.prom").read_text().splitlines():
            if line.startswith("sre_sim_npu_a3_frequency_mhz{"):
                key, scale = "npu_clock_hertz", 1e6
            elif line.startswith("sre_sim_npu_a3_core_util{"):
                key, scale = "npu_compute_active_ratio", .01
            else:
                continue
            device = line.split('device="', 1)[1].split('"', 1)[0]
            metrics[key][device] = float(line.rsplit(" ", 1)[1]) * scale
        return rows, metrics

    def test_join_uses_prometheus_for_baseline_and_current_steps(self):
        rows, metrics = self.samples("switch-fault")
        window = joined_window(self.snapshot, scope("switch-fault"), rows, metrics, self.inventory)
        report = analyze_window(window)
        self.assertEqual(report["baseline"]["status"], "confirmed")
        state = attach_metrics(self.snapshot, project(self.snapshot, report), metrics, len(rows))
        self.assertEqual(state["candidate_switches"], ["A3-02-leaf-03"])
        candidate = report["diagnosis"]["candidates"][0]
        self.assertEqual(candidate["path_association"], "collective_matched")
        self.assertEqual(candidate["physical_link_rank_count"], 16)
        self.assertEqual(state["switch_metrics"]["A3-02-leaf-03"]["roce_retransmits"], 123)
        self.assertEqual(len(state["card_metrics"]), 1536)
        metrics["training_step_duration_seconds"]["8"] = .100
        updated = joined_window(self.snapshot, scope("switch-fault"), rows, metrics, self.inventory)
        self.assertEqual(analyze_window(updated)["baseline"]["status"], "normal")

    def test_missing_metric_or_stale_binding_rejected(self):
        rows, metrics = self.samples("lingqu-fault")
        bad = [dict(row, physical_npu="wrong") if row["kind"] == "placement" and row["rank"] == 488 else row
               for row in rows]
        with self.assertRaisesRegex(ValueError, "binding"):
            joined_window(self.snapshot, scope("lingqu-fault"), bad, metrics)
        del metrics["training_step_duration_seconds"]["8"]
        with self.assertRaisesRegex(ValueError, "Step join"):
            joined_window(self.snapshot, scope("lingqu-fault"), rows, metrics)

    def test_unknown_path_uses_logs_and_preserves_unresolved(self):
        rows, metrics = self.samples("unknown-path")
        window = joined_window(self.snapshot, scope("unknown-path"), rows, metrics, self.inventory)
        report = analyze_window(window)
        self.assertEqual(report["diagnosis"]["candidates"][0]["path_association"], "physical_adjacency_only")
        state = project(self.snapshot, report)
        self.assertTrue(state["unresolved"])
        self.assertEqual(state["candidate_switches"], [])
        self.assertEqual(len(state["affected_ranks"]), 16)

    def test_missing_fabric_link_does_not_verify_lingqu_path(self):
        rows, metrics = self.samples("lingqu-fault")
        placement = next(row for row in rows if row.get("fabric_link_ids"))
        missing = placement["fabric_link_ids"][0]
        inventory = {key: row for key, row in self.inventory.items() if key != missing}
        window = joined_window(self.snapshot, scope("lingqu-fault"), rows, metrics, inventory)
        candidate = analyze_window(window)["diagnosis"]["candidates"][0]
        self.assertEqual(candidate["path_association"], "physical_adjacency_only")
        self.assertEqual(candidate["verified_shared_paths"], [])
