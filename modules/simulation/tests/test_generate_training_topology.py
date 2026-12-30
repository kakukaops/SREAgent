import json
import tempfile
import unittest
from pathlib import Path

from modules.step_trace.src.isolation.fault_isolation import analyze_window
from modules.simulation.src.generate_training_topology import CASES, devices, generate, project, scenario, topology


class TrainingTopologyTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = topology()

    def test_scale_and_connectivity(self):
        self.assertEqual(len(self.snapshot["pods"]), 4)
        self.assertEqual(sum(len(pod["lingqu_switches"]) for pod in self.snapshot["pods"]), 16)
        self.assertEqual(sum(len(pod["switches"]) for pod in self.snapshot["pods"]), 32)
        placement = list(devices(self.snapshot))
        self.assertEqual({part[3]["rank"] for part in placement}, set(range(1536)))
        self.assertEqual(len({part[2]["id"] for part in placement}), 192)
        self.assertEqual(len({part[3]["id"] for part in placement}), 1536)
        for pod in self.snapshot["pods"]:
            self.assertEqual(sum(1 for part in placement if part[0] == pod), 384)
            for switch in pod["switches"]:
                self.assertEqual(set(switch["uplinks"]), set(self.snapshot["spines"]))

    def test_switch_impact_and_unknown_path(self):
        window, _ = scenario(self.snapshot, "switch-fault")
        state = project(self.snapshot, analyze_window(window))
        self.assertEqual(state["candidate_switches"], ["A3-02-leaf-03"])
        self.assertEqual(len(state["exposed_ranks"]), 48)
        self.assertEqual(len(state["affected_ranks"]), 16)
        self.assertLess(set(state["affected_ranks"]), set(state["exposed_ranks"]))
        window, _ = scenario(self.snapshot, "unknown-path")
        state = project(self.snapshot, analyze_window(window))
        self.assertTrue(state["unresolved"])
        self.assertEqual(state["candidate_switches"], [])
        self.assertEqual(state["exposed_ranks"], [])
        self.assertEqual(len(state["affected_ranks"]), 16)

    def test_lingqu_path_marks_only_its_own_fabric_group(self):
        window, _ = scenario(self.snapshot, "lingqu-fault")
        state = project(self.snapshot, analyze_window(window))
        self.assertEqual(state["candidate_switches"], ["A3-02-lingqu-02"])
        self.assertEqual(len(state["exposed_ranks"]), 96)
        self.assertEqual(len(state["affected_ranks"]), 16)
        self.assertLess(set(state["affected_ranks"]), set(state["exposed_ranks"]))

    def test_card_does_not_mark_its_parent_as_candidate_switch(self):
        window, _ = scenario(self.snapshot, "card-slow")
        state = project(self.snapshot, analyze_window(window))
        self.assertEqual(state["candidate_ranks"], [488])
        self.assertEqual(state["candidate_switches"], [])
        self.assertEqual(len(state["affected_ranks"]), 15)
        window["topology"]["488"]["physical_npu"] = "stale-binding"
        invalid = project(self.snapshot, analyze_window(window))
        self.assertTrue(invalid["unresolved"])
        self.assertEqual(invalid["candidate_ranks"], [])

    def test_fixture_artifacts_share_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "release"
            page = generate(root)
            self.assertNotIn("/* INLINE_", page.read_text())
            for case in CASES:
                folder = root / case
                report = json.loads((folder / "diagnosis-report.json").read_text())
                events = (folder / "elasticsearch.bulk.ndjson").read_text().splitlines()[1::2]
                rows = [json.loads(event) for event in events]
                self.assertEqual(sum(row["kind"] == "placement" for row in rows), 1536)
                self.assertEqual({row["run_id"] for row in rows}, {case})
                self.assertEqual({row["step_id"] for row in rows if row["kind"] == "step"},
                                 {str(step) for step in range(1, 9)})
                self.assertEqual(report["identity"]["run_id"], case)
                self.assertEqual((folder / "prometheus.prom").read_text().count("\nsre_sim_"), 56)
            manifest = json.loads((root / "observability-manifest.json").read_text())
            self.assertEqual(set(manifest["event_counts"]), set(CASES))
            for case in CASES:
                events = [json.loads(line) for line in (root / case / "device-events.ndjson").read_text().splitlines()]
                evidence = [json.loads(line) for line in
                            (root / case / "device-metric-evidence.ndjson").read_text().splitlines()]
                self.assertEqual(len(events), manifest["event_counts"][case])
                by_event = {row["event_id"]: row for row in evidence}
                for event in events:
                    if "metric_name" in event:
                        matched = by_event[event["event_id"]]
                        self.assertEqual(matched["samples"][1]["@timestamp"], event["@timestamp"])
                        self.assertEqual(matched["labels"]["device"], event["device"])
                        if "link_id" in event:
                            self.assertEqual(matched["labels"]["link_id"], event["link_id"])
            npu_snapshots = (root / "npu-snapshot.prom").read_text().splitlines()
            self.assertEqual(sum(line.startswith("sre_sim_npu_a3_health{") for line in npu_snapshots), 1536)
            self.assertFalse(any(line.startswith("sre_sim_npu_a3_error_code{") for line in npu_snapshots))
            trends = json.loads((root / "npu-trends.json").read_text())
            self.assertEqual(len({(seed["labels"]["run_id"], seed["labels"]["device"]) for seed in trends}), 12)
            self.assertTrue(any(seed["metric"].endswith("_ecc_double_total") and seed["counter"]
                                and seed["incident"] > seed["baseline"] for seed in trends))
            self.assertTrue(any(seed["metric"].endswith("_error_code") and seed["baseline"] is None
                                and seed["discrete"] for seed in trends))
            state = json.loads((root / "healthy/topology-state.json").read_text())
            self.assertEqual(state["report"]["baseline"]["status"], "normal")
            self.assertFalse(state["candidate_switches"] or state["affected_ranks"] or state["unresolved"])
