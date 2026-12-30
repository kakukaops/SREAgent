import unittest

from modules.step_trace.src.isolation.fault_isolation import analyze_window
from modules.simulation.src.generate_training_topology import CASES, scenario, topology
from modules.simulation.src.npu_telemetry import METRICS
from modules.topology.src.n9e_server_dashboard import CARD_SECTIONS, CARD_METRIC, HOST_METRIC, SWITCH_METRIC, card_dashboard, definitions, status_metrics


class ServerDashboardTests(unittest.TestCase):
    def test_counts_and_fault_precedence(self):
        snapshot = topology()
        reports = {case: analyze_window(scenario(snapshot, case)[0]) for case in CASES}
        samples = status_metrics(snapshot, reports).splitlines()
        hosts = [line for line in samples if line.startswith(HOST_METRIC + "{")]
        cards = [line for line in samples if line.startswith(CARD_METRIC + "{")]
        self.assertEqual(len(hosts), 192 * len(CASES))
        self.assertEqual(len(cards), 1536 * len(CASES))
        expected = {
            "card-slow": {0: 190, 2: 1, 3: 1},
            "switch-fault": {0: 186, 1: 4, 2: 2},
            "lingqu-fault": {0: 180, 1: 10, 2: 2},
            "unknown-path": {0: 190, 2: 2},
            "healthy": {0: 192},
        }
        for case, counts in expected.items():
            with self.subTest(case=case):
                states = [int(line.rsplit(" ", 1)[1]) for line in hosts if f'run_id="{case}"' in line]
                self.assertEqual({state: states.count(state) for state in set(states)}, counts)

    def test_switches_mark_only_verified_model_candidates(self):
        snapshot = topology()
        reports = {case: analyze_window(scenario(snapshot, case)[0]) for case in CASES}
        switches = [line for line in status_metrics(snapshot, reports).splitlines()
                    if line.startswith(SWITCH_METRIC + "{")]
        self.assertEqual(len(switches), 48 * len(CASES))
        self.assertEqual(sum('fabric="roce"' in line for line in switches), 32 * len(CASES))
        self.assertEqual(sum('fabric="lingqu"' in line for line in switches), 16 * len(CASES))
        red = [line for line in switches if line.endswith(" 3")]
        self.assertEqual(len(red), 2)
        self.assertTrue(any('run_id="switch-fault"' in line and 'switch="A3-02-leaf-03"' in line for line in red))
        self.assertTrue(any('run_id="lingqu-fault"' in line and 'switch="A3-02-lingqu-02"' in line for line in red))

    def test_native_hexbin_dashboard_definitions(self):
        overview, detail = definitions("/dashboards/1?prom=2", "/dashboards/7?prom=2")
        panels = overview["configs"]["panels"]
        self.assertEqual(len(panels), 6)
        self.assertEqual([p["id"] for p in panels[:2]], ["switch-roce", "switch-lingqu"])
        self.assertTrue(all(p["type"] == "hexbin" for p in panels))
        self.assertTrue(all("${__field.labels.node}" in p["custom"]["detailUrl"] for p in panels[2:]))
        self.assertEqual([p["id"] for p in detail["configs"]["panels"]], ["server-cards"])
        self.assertIn('node="$node"', detail["configs"]["panels"][0]["targets"][0]["expr"])
        self.assertIn("device=${__field.labels.device}", detail["configs"]["panels"][0]["custom"]["detailUrl"])
        card = card_dashboard()["configs"]
        self.assertEqual([v["name"] for v in card["var"]], ["prom", "node", "device"])
        self.assertTrue(all('device="$device"' in p["targets"][0]["expr"] for p in card["panels"] if p["type"] != "text"))
        self.assertTrue(all(not p["targets"][0]["instant"] for p in card["panels"] if p["type"] == "timeseries"))
        shown = {key for _, charts in CARD_SECTIONS for _, _, *keys in charts for key in keys}
        self.assertEqual(shown, {metric.key for metric in METRICS})
        self.assertEqual(len([p for p in card["panels"] if p["type"] == "text"]), 5)
        verified, _ = definitions(include_verification=True)
        headline, candidate_switches, steps, events, *_ = verified["configs"]["panels"]
        self.assertEqual(headline["id"], "fleet-conclusion")
        self.assertEqual(candidate_switches["id"], "fleet-switch-candidates")
        self.assertEqual(events["custom"]["sortOrder"], "descend")
        evidence = [p for p in card["panels"] if p["id"] in {"card-frequency_mhz", "card-hbm_used_mb"}]
        self.assertEqual([p["id"] for p in evidence], ["card-frequency_mhz", "card-hbm_used_mb"])
        self.assertIn("* 1000", steps["targets"][0]["expr"])
        self.assertEqual(steps["type"], "timeseries")
        self.assertIn('run_id="a3-live"', events["targets"][0]["expr"])
        self.assertIn("event_time", events["custom"]["columns"])
        with self.assertRaises(ValueError):
            definitions("https://external.example/path")
