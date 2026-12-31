from collections import Counter, defaultdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.simulation.src.a3_fabric_exporter import (
    ReplayControl, event_metrics, live_ports, live_seeds, live_value, render_trends, trend_seeds, trend_value,
)
from modules.simulation.src.a3_fabric_telemetry import (
    COUNTERS, dashboard, detail_dashboard, fabric_inventory, live_port_inventory, metric_rows,
    representative_rows, sample_links, state_rows,
)


class A3FabricTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inventory = list(fabric_inventory())
        cls.selected = sample_links(cls.inventory)

    def test_live_event_metric_preserves_chinese_label_text(self):
        row = {"run_id": "a3-live", "event_id": "example", "event_time": "2026-01-01T00:00:00Z",
               "severity": "warning", "fault": "card-slow", "message": '健康 → NPU 降频 "演示"',
               "source": "synthetic"}
        rendered = event_metrics([row])
        self.assertIn('message="健康 → NPU 降频 \\"演示\\""',
                      rendered)
        self.assertNotIn(r"\u5065", rendered)

    def test_ports_unique_and_l1_l2_subplane_rules(self):
        counts = Counter(link["segment"] for link in self.inventory)
        self.assertEqual(counts, {"hccs_electrical": 10752, "hccs_optical": 21504,
                                  "roce_access": 1536, "roce_uplink": 64})
        ports = [(link[side]["device"], link[side]["port"]) for link in self.inventory for side in ("left", "right")]
        self.assertEqual(len(ports), len(set(ports)))
        l1_fanout, l2_chips, physical_ports = defaultdict(set), defaultdict(set), defaultdict(set)
        for link in self.inventory:
            if link["segment"] != "hccs_optical":
                continue
            left, right = link["left"], link["right"]
            plane = link["plane"]
            self.assertTrue(left["device"].endswith(f"l1-p{plane}"))
            self.assertIn(f"/l2-p{plane}-", right["device"])
            self.assertEqual(left["channel"], right["channel"])
            l1_fanout[left["device"]].add(right["chip"])
            l2_chips[(right["device"], right["chip"])].add(right["port"])
            physical_ports[(right["device"], right["cage"])].add(right["channel"])
        self.assertEqual(len(l1_fanout), 4 * 48 * 7)
        self.assertTrue(all(chips == set(range(1, 17)) for chips in l1_fanout.values()))
        self.assertEqual(len(l2_chips), 4 * 7 * 16)
        self.assertTrue(all(len(ports) == 48 for ports in l2_chips.values()))
        self.assertTrue(all(channels == {"a", "b"} for channels in physical_ports.values()))

    def test_optical_electrical_and_roce_have_distinct_observations(self):
        by_endpoint = defaultdict(dict)
        for metric, labels, value in metric_rows(self.selected):
            keyed = (labels["scenario"], labels["segment"], labels["device"], labels["port"], labels.get("lane"))
            by_endpoint[keyed][metric, labels["phase"]] = value
            if labels["segment"] == "hccs_electrical":
                self.assertFalse(metric.startswith("optical"))
            if labels["segment"].startswith("hccs"):
                self.assertNotIn(metric, {"ecn_marks_total", "pfc_pause_total"})
        left, right = (self.selected["hccs_optical"][0][key] for key in ("left", "right"))
        optical = by_endpoint["lingqu-optical-degrade", "hccs_optical", right["device"], right["port"], None]
        peer = by_endpoint["lingqu-optical-degrade", "hccs_optical", left["device"], left["port"], None]
        self.assertLess(optical["optical_rx_power_dbm", "incident"], optical["optical_rx_power_dbm", "baseline"])
        self.assertEqual(peer["optical_tx_power_dbm", "incident"], peer["optical_tx_power_dbm", "baseline"])
        self.assertGreater(optical["fec_uncorrectable_total", "incident"], optical["fec_uncorrectable_total", "baseline"])
        roce = self.selected["roce_uplink"][0]["left"]
        congested = by_endpoint["roce-congestion", "roce_uplink", roce["device"], roce["port"], None]
        self.assertEqual(congested["optical_rx_power_dbm", "incident"], congested["optical_rx_power_dbm", "baseline"])
        self.assertGreater(congested["ecn_marks_total", "incident"], congested["ecn_marks_total", "baseline"])
        self.assertGreater(congested["pfc_pause_total", "incident"], congested["pfc_pause_total", "baseline"])

    def test_details_use_instant_tables_and_range_charts(self):
        for role in ("l1", "l2", "roce"):
            config = detail_dashboard(role)["configs"]
            count, status, *panels = config["panels"]
            trends = [item for item in panels if item["type"] == "timeseries"]
            self.assertEqual([item["id"] for item in panels if item["type"] == "table"],
                             ["a3-system-status", "a3-port-inventory"])
            self.assertEqual(trends[0]["custom"]["drawStyle"], "bars")
            self.assertEqual(panels[-1]["id"], "a3-port-inventory")
            self.assertIn('port="$port"', status["targets"][0]["expr"])
            self.assertNotIn('port="$port"', panels[-1]["targets"][0]["expr"])
            self.assertNotIn("scenario", [var["name"] for var in config["var"]])
            self.assertEqual(count["type"], "stat")
            coverage, selected_crc = count["targets"][2:]
            self.assertIn("trend_crc_errors_total", coverage["expr"])
            self.assertIn("and on(port) sre_sim_a3_live_port_link_up", coverage["expr"])
            self.assertNotIn('port="$port"', coverage["expr"])
            self.assertIn('port="$port"', selected_crc["expr"])
            self.assertIn("[30s]", selected_crc["expr"])
            self.assertEqual(status["type"], "table")
            self.assertTrue(all(target["instant"] for target in status["targets"]))
            self.assertIn("live_port_link_up", status["targets"][0]["expr"])
            self.assertIn("peer_port", status["custom"]["columns"])
            for panel in trends:
                self.assertEqual(panel["type"], "timeseries")
                for target in panel["targets"]:
                    self.assertFalse(target["instant"])
                    self.assertIn('device="$device"', target["expr"])
                    if 'trend_' in target["expr"]:
                        self.assertIn('scenario="a3-live"', target["expr"])
                        self.assertIn('port="$port"', target["expr"])
                        self.assertIn("{{port}}", target["legend"])
                    if panel["custom"]["drawStyle"] == "bars":
                        self.assertIn("increase(sre_sim_a3_trend_", target["expr"])
                        self.assertIn("[30s]", target["expr"])
                    else:
                        self.assertNotIn("increase(", target["expr"])
            self.assertEqual(any("HiLink" in panel["name"] for panel in trends), role == "l1")
            self.assertEqual(any("出口队列" in panel["name"] for panel in trends), role == "roce")
            self.assertEqual(any("拥塞反馈" in panel["name"] for panel in trends), role == "roce")

    def test_replay_gauges_recover_and_counters_keep_increasing(self):
        seeds = trend_seeds(metric_rows(self.selected), COUNTERS)
        self.assertTrue(all("phase" not in seed["labels"] for seed in seeds))
        changed = [seed for seed in seeds if seed["baseline"] != seed["incident"]]
        for gauge in (seed for seed in changed if not seed["counter"]):
            self.assertEqual(trend_value(gauge, 0), gauge["baseline"])
            self.assertEqual(trend_value(gauge, 40), gauge["incident"])
            self.assertEqual(trend_value(gauge, 110), gauge["baseline"])
        for counter in (seed for seed in changed if seed["counter"]):
            values = [trend_value(counter, time) for time in range(250)]
            self.assertEqual(values, sorted(values))
            self.assertGreater(values[-1], counter["incident"])
        rendered = render_trends(seeds, 35)
        self.assertIn("# TYPE sre_sim_a3_trend_ecn_marks_total counter", rendered)
        self.assertIn("# TYPE sre_sim_a3_trend_optical_rx_power_dbm gauge", rendered)

    def test_packet_counters_integrate_traffic_and_bits_remain_binary(self):
        seeds = trend_seeds(metric_rows(self.selected), COUNTERS)
        packets = next(s for s in seeds if "packet_rates" in s and s["packet_rates"]["baseline"]>s["packet_rates"]["incident"])
        bit = next(s for s in seeds if s["metric"].endswith("_alarm") and s["incident"])
        self.assertEqual({trend_value(bit,t) for t in range(120)},{0,1})
        delta = lambda t: trend_value(packets,t+1)-trend_value(packets,t)
        self.assertGreater(delta(40),0)
        self.assertGreater(delta(10),delta(40))
        self.assertAlmostEqual(delta(110),delta(10),delta=1)
        self.assertGreater(delta(119),0)

    def test_live_inventory_includes_all_leaf_ports_and_fault_changes_same_series(self):
        ports = [row for row in live_port_inventory(self.inventory) if row["device"] == "A3-02-leaf-03"]
        self.assertEqual(len(ports), 50)
        self.assertEqual(len({row["port"] for row in ports}), 50)
        self.assertEqual(live_ports(ports, 10).count("sre_sim_a3_live_port_link_up{"), 50)
        seeds = live_seeds(trend_seeds(metric_rows(self.selected), COUNTERS))
        counter = next(seed for seed in seeds if seed["metric"].endswith("ecn_marks_total")
                       and seed["variants"]["roce-congestion"] > seed["baseline"])
        self.assertEqual(counter["labels"]["scenario"], "a3-live")
        pre = live_value(counter, 20, "healthy", {"healthy": 20})
        fault = live_value(counter, 40, "switch-fault", {"switch-fault": 20})
        recovered = live_value(counter, 45, "healthy", {"switch-fault": 20, "healthy": 25})
        self.assertGreater(fault, pre)
        self.assertEqual(fault, recovered)

    def test_pc_rank_evidence_respects_pause(self):
        from modules.simulation.src.generate_training_topology import write_scrape_config
        with TemporaryDirectory() as directory:
            root = Path(directory)
            write_scrape_config(root)
            config = (root/"prometheus.yaml").read_text()
            rank = config.split("job_name: a3-rank-diagnostic-evidence")[1].split("job_name:")[0]
            self.assertIn("scrape_interval: 120s", rank)
            self.assertIn("/replay-control/targets.json", rank)
            self.assertNotIn("static_configs:", rank)

    def test_replay_switch_persists_and_removes_scrape_targets(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            control = ReplayControl(root)
            control.initialize()
            targets = root / "targets.json"
            self.assertEqual(json.loads(targets.read_text()), [])
            self.assertIsNone(control.active_elapsed())
            self.assertTrue(control.status(True)["running"])
            self.assertEqual(json.loads(targets.read_text()), [{"targets": ["exporter:8000"]}])
            restored = ReplayControl(root)
            self.assertTrue(restored.status()["running"])
            self.assertFalse(restored.status(False)["running"])
            self.assertEqual(json.loads(targets.read_text()), [])
            self.assertIsNone(ReplayControl(root).active_elapsed())

    def test_representative_metrics_cover_every_inventory_switch(self):
        overview = {(labels["superpod"], labels["device"]) for metric, labels, _ in
                    state_rows(self.inventory, []) if metric == "device_state"}
        representatives = list(representative_rows(self.inventory))
        coverage = {(labels["superpod"], labels["device"]) for metric, labels, _ in representatives
                    if metric == "port_link_up"}
        self.assertEqual(overview, coverage)
        self.assertTrue(all("lane" not in labels for _, labels, _ in representatives))
        self.assertTrue(all(value == 0 for name, _, value in representatives if name.endswith("_delta")))

    def test_overview_distinguishes_healthy_sampled_unsampled_and_flagged(self):
        summary = [(labels, value) for metric, labels, value in
                   state_rows(self.inventory, list(metric_rows(self.selected))) if metric == "device_state"]
        for scenario, role in (("electrical-degrade", "l1"), ("lingqu-optical-degrade", "l2"),
                               ("roce-congestion", "roce")):
            active = [(labels, value) for labels, value in summary if labels["scenario"] == scenario]
            self.assertEqual([label["role"] for label, value in active if value == 3], [role])
            self.assertEqual({value for _, value in active}, {0, 1, 3})
        panels = dashboard({"l1": "/dashboards/4?prom=5"})["configs"]["panels"]
        self.assertEqual(len(panels), 3)
        self.assertIn("${__field.labels.device}", panels[0]["custom"]["detailUrl"])
        self.assertIn('plane="$plane"', panels[1]["targets"][0]["expr"])
