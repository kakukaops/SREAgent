import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from modules.step_trace.src.isolation.fault_isolation import analyze_window, read_fault_window
from modules.step_trace.src.evidence.observed_window import LOOKBACK, build_window, fetch_device_events
from modules.step_trace.src.evidence.resource_evidence import compare_resources
from modules.observability.src.a3_switch_telemetry import switch_samples
from modules.simulation.src.diagnosis_acceptance import validate_report
from modules.simulation.src.generate_fault_telemetry import CASES, METRICS, generate
from modules.topology.src.import_rank_snapshots import import_snapshot
from modules.topology.src.training_topology import read_topology


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class FaultTelemetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name) / "all"
        generate(cls.root, CASES, 42)
        cls.manifest = json.loads((cls.root / "manifest.json").read_text())
        cls.cases = {case["case"]: case for case in cls.manifest["cases"]}

    def report(self, case):
        identity = self.cases[case]["identity"]
        result = read_fault_window(self.root / "input/fault-windows", "training", identity)
        self.assertEqual(result["status"], "available")
        return result["report"]

    def metrics(self, case, name, step="8"):
        return [row for row in lines(self.root / case / "metric-index.ndjson")
                if row["metric"] == "sre_sim_" + name and row["step_id"] == step]

    def test_sources_share_temporal_identity_and_catalog_is_complete(self):
        emitted = set()
        for case, manifest in self.cases.items():
            metrics = lines(self.root / case / "metric-index.ndjson")
            bulk = lines(self.root / case / "elasticsearch.bulk.ndjson")
            events = bulk[1::2]
            steps = {row["step_id"]: row for row in events if row["kind"] == "step"}
            self.assertEqual(len(bulk), 2 * manifest["es_documents"])
            self.assertEqual(len(metrics), manifest["prometheus_samples"])
            keys = set()
            for sample in metrics:
                self.assertEqual(sample["labels"]["run_id"], case)
                self.assertEqual(sample["labels"]["source"], "synthetic")
                self.assertNotIn("step_id", sample["labels"])
                step = steps[sample["step_id"]]
                self.assertEqual(sample["timestamp_ms"], int(datetime.fromisoformat(step["@timestamp"]).timestamp() * 1000))
                self.assertEqual({key: sample["labels"][key] for key in manifest["identity"] if key != "step_id"},
                                 {key: step[key] for key in manifest["identity"] if key != "step_id"})
                key = (sample["timestamp_ms"], sample["metric"], tuple(sample["labels"].items()))
                self.assertNotIn(key, keys)
                keys.add(key)
                emitted.add(sample["metric"])
            self.assertEqual(steps["8"]["@timestamp"], manifest["event_time"])
            for event in events:
                if event["kind"] != "rank_phase":
                    continue
                args = dict(manifest["identity"], step_id=event["step_id"], rank=str(event["rank"]),
                            event_time=event["@timestamp"])
                topology = read_topology(self.root / "input/topology", "training", args)
                self.assertEqual(topology["status"], "available")
                for field in ("node", "physical_npu", "pod_uid"):
                    self.assertEqual(topology["binding"][field], event[field])
        self.assertEqual(emitted, {"sre_sim_" + name for name in METRICS})

    def test_demo_namespace_matches_tool_registries_and_logs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "demo"
            generate(root, ("network-slow",), 42, namespace="sre-demo")
            case, = json.loads((root / "manifest.json").read_text())["cases"]
            identity = case["identity"]
            self.assertEqual(identity["namespace"], "sre-demo")
            self.assertEqual(read_fault_window(root / "input/fault-windows", "sre-demo", identity)["status"], "available")
            binding = read_topology(root / "input/topology", "sre-demo",
                                    dict(identity, rank="0", event_time=case["event_time"]))
            self.assertEqual(binding["status"], "available")
            bulk = lines(root / "network-slow/elasticsearch.bulk.ndjson")
            self.assertTrue(all(row["namespace"] == "sre-demo" for row in bulk[1::2]))
            invalid = Path(temporary) / "invalid"
            with self.assertRaises(ValueError):
                generate(invalid, ("network-slow",), 42, namespace="../invalid")
            self.assertFalse(invalid.exists())

    def test_npu_host_storage_and_network_signals_match_case(self):
        npu = self.report("npu-throttle")
        self.assertEqual(npu["diagnosis"]["candidates"][0]["rank"], 2)
        self.assertEqual(npu["diagnosis"]["candidates"][0]["physical_npu"], "b-0")
        clocks = {row["labels"]["device"]: row["value"]
                  for row in self.metrics("npu-throttle", "npu_clock_hertz")}
        self.assertLess(clocks["b-0"], clocks["b-1"])
        for case, metric in (("host-contention", "host_cpu_psi_ratio"), ("storage-slow", "storage_io_latency_seconds")):
            with self.subTest(case=case):
                self.assertEqual({row["rank"] for row in self.report(case)["diagnosis"]["candidates"]}, {2, 3})
                affected = {row["labels"]["node"]: row["value"] for row in self.metrics(case, metric)}
                self.assertGreater(affected["node-b"], affected["node-a"])
        self.assertEqual(self.report("network-slow")["diagnosis"]["candidates"][0]["verified_shared_paths"], ["fabric-a"])
        self.assertEqual(self.report("unknown-path")["diagnosis"]["candidates"][0]["verified_shared_paths"], [])
        counts = [self.metrics("network-slow", "network_ecn_marks_total", str(step))[0]["value"]
                  for step in range(1, 11)]
        self.assertEqual(counts, sorted(counts))
        self.assertGreater(counts[-1], 0)

    def test_node_scope_of_simulated_incidents(self):
        for case, expected in (("dual-npu-throttle", ["a", "b"]), ("host-contention", ["b"]),
                               ("npu-throttle", ["b"]), ("missing-clock", []),
                               ("network-slow", []), ("unknown-path", []), ("hccs-crc", [])):
            with self.subTest(case=case):
                scope = self.report(case)["diagnosis"]["node_scope"]
                self.assertEqual(scope["review_node_uids"], [f"sim-{case}-node-{node}" for node in expected])
                self.assertFalse(scope["eviction_authorized"])
                if case == "host-contention":
                    self.assertEqual(scope["nodes"][0]["ranks"], [2, 3])

    def test_native_exporter_joins_only_fresh_incident_device_samples(self):
        case = self.cases["npu-throttle"]
        case_dir = self.root / case["case"]
        identity = case["identity"]
        scope = {key: value for key, value in identity.items() if key != "step_id"}
        scope["source"] = "synthetic"
        end = datetime.fromisoformat(case["event_time"])
        events = [row for row in lines(case_dir / "elasticsearch.bulk.ndjson")[1::2]
                  if datetime.fromisoformat(row["@timestamp"]) <= end]
        metrics = lines(case_dir / "metric-index.ndjson")
        durations = {row["timestamp_ms"]: row["value"] * 1000 for row in metrics
                     if row["metric"] == "sre_sim_training_step_duration_seconds"}
        resources = [dict(row, metric=row["metric"].removeprefix("sre_sim_")) for row in metrics]
        native = lines(case_dir / "npu-exporter-index.ndjson")
        self.assertTrue(all("run_id" not in row["labels"] and "step_id" not in row["labels"] for row in native))
        lookup = lambda args: read_topology(self.root / "input/topology", "training", args)

        def build(native_lookup):
            window, _ = build_window(identity, scope, end - LOOKBACK, end, events, durations, lookup,
                                     resources, native_resources=native_lookup)
            return analyze_window(window)["diagnosis"]["candidates"][0]["resource_evidence"]

        evidence = build(lambda _: native)
        self.assertEqual(evidence["confidence"], "corroborated")
        clock = next(row for row in evidence["signals"] if row["metric"] == "npu_clock_hertz")
        self.assertEqual(clock["source_metric"], "npu_chip_info_aicore_current_freq")
        self.assertEqual(clock["sample_age_ms"], 250)
        self.assertEqual(clock["incident_value"], 1_050_000_000)
        self.assertEqual(clock["healthy_median"], 1_600_000_000)
        self.assertEqual(build(lambda _: [dict(row, labels=dict(row["labels"], node_uid="other-node"))
                                          for row in native])["confidence"], "timing_only")
        self.assertEqual(build(lambda _: [dict(row, timestamp_ms=row["timestamp_ms"] - 35_000)
                                          for row in native])["confidence"], "timing_only")
        narrowed = [row for row in native if row["timestamp_ms"] >= int(end.timestamp() * 1000) - 250]
        self.assertEqual(build(lambda _: narrowed)["confidence"], "timing_only")

    def test_native_host_storage_network_and_log_replay(self):
        expected = {
            "host-contention": ("host_cpu_psi_ratio", "host_cpu_throttled_ratio"),
            "storage-slow": ("storage_io_latency_seconds",),
            "network-slow": ("roce_tx_retransmits_per_second", "switch_rx_discards_per_second"),
            "hccs-crc": ("hccs_crc_errors_per_second", "optical_rx_power_dbm"),
        }
        for case, expected_metrics in expected.items():
            with self.subTest(case=case):
                manifest = self.cases[case]
                end = datetime.fromisoformat(manifest["event_time"])
                identity = manifest["identity"]
                scope = dict(identity, source="synthetic")
                del scope["step_id"]
                directory = self.root / case
                native = lines(directory / "native-resource-index.ndjson")
                metrics = lines(directory / "metric-index.ndjson")
                durations = {row["timestamp_ms"]: row["value"] * 1000 for row in metrics
                             if row["metric"] == "sre_sim_training_step_duration_seconds"}
                events = [row for row in lines(directory / "elasticsearch.bulk.ndjson")[1::2]
                          if datetime.fromisoformat(row["@timestamp"]) <= end]
                raw = directory / "native-events.bulk.ndjson"
                device_rows = lines(raw)[1::2] if raw.exists() else []

                def device_events(incident, bindings):
                    unrelated = [dict(row, node_uid="wrong-node", switch_uid="wrong-switch") for row in device_rows]
                    hits = {"hits": {"hits": [{"_source": row} for row in device_rows + unrelated]}}
                    with patch("modules.step_trace.src.evidence.observed_window.api", return_value=hits):
                        return fetch_device_events("http://example.invalid", "fixture", scope, incident, bindings)

                lookup = lambda args: read_topology(self.root / "input/topology", "training", args)
                window, _ = build_window(identity, scope, end - LOOKBACK, end, events, durations, lookup,
                                         native_resources=lambda _: native, device_events=device_events)
                report = analyze_window(window)
                validate_report(self.root, manifest, report,
                                lambda rank, observed: lookup(dict(identity, rank=str(rank), event_time=observed))["binding"])
                diagnosis = report["diagnosis"]
                evidence = diagnosis["candidates"][0]["resource_evidence"]
                self.assertEqual(evidence["confidence"], "corroborated")
                signals = {row["metric"]: row for row in evidence["signals"] if row["relation"] == "supports"}
                self.assertTrue(set(expected_metrics) <= signals.keys())
                if case == "hccs-crc":
                    self.assertEqual(signals["optical_rx_power_dbm"]["incident_value"], -12)
                    self.assertNotIn("roce_tx_retransmits_per_second", signals)
                    self.assertEqual(diagnosis["resource_events"][0]["local_rank_info"]["userRank"], "2")
                if case == "network-slow":
                    self.assertEqual(len(diagnosis["resource_events"]), 1)
                    self.assertEqual(diagnosis["resource_events"][0]["code"], "INBWRATEEXCEED")
                    candidates = diagnosis["candidates"][0]
                    self.assertEqual(candidates["path_association"], "collective_matched")
                    chain = candidates["physical_links_by_rank"]["2"]
                    self.assertEqual([row["segment"] for row in chain], ["roce_access", "roce_uplink"])
                    self.assertEqual(chain[-1]["link_id"], diagnosis["resource_events"][0]["link_id"])
                    signals = [row for row in candidates["resource_evidence"]["signals"]
                               if row["metric"] == "switch_rx_discards_per_second"]
                    self.assertIn(chain[-1]["link_id"], {row["link_id"] for row in signals})
                    window["steps"][-1]["collectives"][0]["path_links"]["fabric-a"]["2"] = ["wrong-link"]
                    mismatch = analyze_window(window)["diagnosis"]["candidates"][0]
                    self.assertEqual(mismatch["path_association"], "physical_adjacency_only")
                    self.assertEqual(mismatch["verified_shared_paths"], [])
                    with self.assertRaisesRegex(ValueError, "native signal did not reach"):
                        validate_report(self.root, manifest, analyze_window(window), lookup)

    def test_rank_snapshot_replay_is_idempotent_and_rejects_unowned_binding(self):
        snapshot_dir = self.root / "rescheduled/rank-snapshots"
        first = json.loads((snapshot_dir / "00.json").read_text())
        second = json.loads((snapshot_dir / "01.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(import_snapshot(root, first), 4)
            self.assertEqual(import_snapshot(root, second), 1)
            self.assertEqual(import_snapshot(root, first), 0)
            second["observed_at"] = "2026-01-01T00:00:25Z"
            second["pods"]["items"][2]["metadata"]["ownerReferences"] = [{"uid": "another-workload"}]
            with self.assertRaisesRegex(ValueError, "cannot verify allocation"):
                import_snapshot(root, second)
            identity = dict(self.cases["rescheduled"]["identity"], rank="2", event_time=second["observed_at"])
            self.assertEqual(read_topology(root, "training", identity)["binding"]["physical_npu"], "c-0")

    def test_switch_mapping_preserves_identity_and_negative_dbm(self):
        mapping = {"model": "sim-model", "firmware": "sim-firmware",
                   "fields": {"rx_discards": ["interface", "discard"], "rx_power_mw": ["optics", "rx"]}}
        record = dict(model="sim-model", firmware="sim-firmware", cluster_id="synthetic-a3", switch_uid="s1",
                      port="100GE1/0/1", lane="2", event_time="2026-01-01T00:00:00Z",
                      data={"interface": {"discard": 20}, "optics": {"rx": .1}})
        rows = switch_samples(record, mapping)
        self.assertEqual(rows[1]["value"], -10)
        self.assertEqual(rows[1]["labels"]["lane"], "2")
        self.assertNotIn("lane", rows[0]["labels"])
        with self.assertRaisesRegex(ValueError, "firmware mismatch"):
            switch_samples(dict(record, firmware="different-firmware"), mapping)

    def test_missing_telemetry_and_normal_controls(self):
        expected = {"healthy": "normal", "workload-change": "insufficient_baseline", "transient-slow": "pending",
                    "checkpoint": "excluded_stage", "stalled": "missing_telemetry",
                    "collection-gap": "missing_telemetry"}
        for case, status in expected.items():
            self.assertEqual(self.report(case)["baseline"]["status"], status)
        self.assertEqual(self.metrics("stalled", "training_collector_up")[0]["value"], 1)
        self.assertEqual(self.metrics("collection-gap", "training_collector_up")[0]["value"], 0)
        for case in ("missing-clock", "missing-rank"):
            self.assertEqual(self.metrics(case, "hccl_arrival_skew_seconds"), [])
            self.assertEqual(self.report(case)["diagnosis"]["collectives"][0]["status"], "insufficient_evidence")
        self.assertEqual(self.metrics("missing-clock", "hccl_clock_error_seconds"), [])
        self.assertTrue(self.metrics("missing-rank", "hccl_clock_error_seconds"))
        self.assertEqual(self.metrics("missing-transfer", "hccl_transfer_seconds"), [])
        self.assertTrue(self.metrics("missing-transfer", "hccl_arrival_skew_seconds"))
        diagnosis = self.report("missing-transfer")["diagnosis"]
        self.assertEqual(diagnosis["collectives"][0]["missing"], "comparable transfer measurement")
        self.assertEqual(diagnosis["status"], "insufficient_evidence")

    def test_resource_corroboration_matches_candidate_and_verified_network_port(self):
        for case, metric in (("npu-throttle", "npu_clock_hertz"),
                             ("host-contention", "host_cpu_psi_ratio"),
                             ("storage-slow", "storage_io_latency_seconds"),
                             ("network-slow", "network_retransmits_total")):
            with self.subTest(case=case):
                candidate = self.report(case)["diagnosis"]["candidates"][0]
                evidence = candidate["resource_evidence"]
                self.assertEqual(evidence["confidence"], "corroborated")
                signals = [signal for signal in evidence["signals"] if signal["metric"] == metric]
                self.assertTrue(signals)
                self.assertTrue(all(signal["relation"] == "supports" for signal in signals))
                if case == "network-slow":
                    self.assertEqual({signal["asset"]["switch"] for signal in signals}, {"leaf-1"})
                    self.assertEqual({signal["incident_value"] for signal in signals}, {2})
                    self.assertTrue(all(signal["measurement"] == "per_second" for signal in signals))
        unknown = self.report("unknown-path")["diagnosis"]["candidates"][0]["resource_evidence"]
        self.assertEqual(unknown, {"confidence": "timing_only", "matched_signals": 0, "signals": []})
        self.assertIsNone(self.report("graph-bad-fit")["diagnosis"]["unexplained_extra_ms"])
        network = self.report("network-slow")
        self.assertEqual(network["diagnosis"]["unexplained_extra_ms"], max(0, network["baseline"]["extra_ms"] - 40))

    def test_conflicting_telemetry_reorders_candidates_without_discarding_timing_evidence(self):
        identity = self.cases["dual-npu-throttle"]["identity"]
        window = json.loads((self.root / "input/fault-windows" / Path(*identity.values()))
                            .with_suffix(".json").read_text())
        target = next(step for step in window["steps"] if step["step_id"] == "8")
        samples = lines(self.root / "dual-npu-throttle/metric-index.ndjson")
        for sample in samples:
            sample["metric"] = sample["metric"].removeprefix("sre_sim_")
            if (sample["metric"] == "npu_temperature_celsius" and sample["labels"]["device"] == "a-0"
                    and sample["step_id"] == "8"):
                sample["value"] = 47
        timestamps = {int(sample["step_id"]): sample["timestamp_ms"] for sample in samples}
        target["resource_evidence"] = compare_resources(samples, timestamps, window["healthy"], target)
        candidates = analyze_window(window)["diagnosis"]["candidates"]
        self.assertEqual([candidate["rank"] for candidate in candidates], [2, 0])
        conflict = candidates[1]["resource_evidence"]
        self.assertEqual(conflict["confidence"], "conflicting_evidence")
        self.assertEqual({signal["relation"] for signal in conflict["signals"]}, {"supports", "contradicts"})

    def test_counter_reset_drops_only_affected_network_signal(self):
        samples = lines(self.root / "network-slow/metric-index.ndjson")
        for sample in samples:
            sample["metric"] = sample["metric"].removeprefix("sre_sim_")
            if (sample["metric"] == "network_retransmits_total" and sample["labels"]["port"] == "100GE1/0/1"
                    and sample["step_id"] == "8"):
                sample["value"] = 0
        timestamps = {int(sample["step_id"]): sample["timestamp_ms"] for sample in samples}
        target = {"step_id": "8", "stage": "train", "tokens": 100, "config": "a3-dp4"}
        healthy = [dict(target, step_id=str(step)) for step in range(1, 6)]
        evidence = compare_resources(samples, timestamps, healthy, target)
        retransmits = [row for row in evidence if row["metric"] == "network_retransmits_total"]
        self.assertEqual([(row["asset"]["port"], row["incident_value"]) for row in retransmits], [("100GE1/0/2", 2)])

    def test_execution_graph_matches_source_and_models_joint_recovery(self):
        for case in ("dual-npu-throttle", "graph-bad-fit", "network-slow"):
            with self.subTest(case=case):
                identity = self.cases[case]["identity"]
                window = json.loads((self.root / "input/fault-windows" / Path(*identity.values()))
                                    .with_suffix(".json").read_text())
                graph = next(step["execution_graph"] for step in window["steps"] if step["step_id"] == "8")
                events = lines(self.root / case / "elasticsearch.bulk.ndjson")[1::2]
                event = next(row for row in events if row["kind"] == "execution_graph" and row["step_id"] == "8")
                self.assertEqual(graph, {key: event[key] for key in graph})
        dual = self.report("dual-npu-throttle")["diagnosis"]
        self.assertEqual(dual["critical_path_attribution"], "modeled")
        self.assertEqual(dual["recovery_gain_estimate"]["scenarios"], [
            {"resources": ("physical_npu:a-0", "physical_npu:b-0"), "model_saved_ms": 40},
        ])
        bad_fit = self.report("graph-bad-fit")["diagnosis"]
        self.assertEqual(bad_fit["critical_path_attribution"], "unreliable_model_fit")
        self.assertIsNone(bad_fit["recovery_gain_estimate"])
        network = self.report("network-slow")["diagnosis"]
        self.assertEqual(network["recovery_gain_estimate"]["scenarios"], [
            {"resources": ("path:fabric-a",), "model_saved_ms": 40},
        ])

    def test_reschedule_keeps_old_binding_and_recovery_metric(self):
        case = self.cases["rescheduled"]
        args = dict(case["identity"], rank="2", event_time=case["event_time"])
        registry = self.root / "input/topology"
        self.assertEqual(read_topology(registry, "training", args)["binding"]["physical_npu"], "b-0")
        before = read_topology(registry, "training", args)["binding"]["physical_links"]
        args["event_time"] = "2026-01-01T00:00:18+00:00"
        self.assertEqual(read_topology(registry, "training", args)["binding"]["physical_npu"], "c-0")
        after = read_topology(registry, "training", args)["binding"]["physical_links"]
        self.assertNotEqual(before[0]["link_id"], after[0]["link_id"])
        recovery = self.report("rescheduled")["recovery"]
        self.assertGreater(recovery["observed_recovery_fraction"], .90)
        self.assertFalse(recovery["executed"])
        unverified = self.report("rescheduled-unverified")["recovery"]
        self.assertEqual(unverified["status"], "manual_review")
        self.assertEqual(unverified["missing_gates"], ["operator_approved"])
        self.assertNotIn("observed_recovery_fraction", unverified)
        self.assertFalse(unverified["executed"])
        self.assertEqual(self.metrics("rescheduled-unverified", "training_tokens", "9")[0]["value"], 200)

    def test_seed_reproduces_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            other = Path(directory) / "copy"
            generate(other, ["network-slow"], 42)
            for file in ("prometheus.prom", "metric-index.ndjson", "elasticsearch.bulk.ndjson"):
                self.assertEqual((self.root / "network-slow" / file).read_bytes(),
                                 (other / "network-slow" / file).read_bytes())

    def test_observed_health_reference_uses_existing_effective_token_counts(self):
        case = "network-slow"
        identity = self.cases[case]["identity"]
        scope = {key: val for key, val in identity.items() if key != "step_id"}
        scope["source"] = "customer_observed"
        end = datetime.fromisoformat(self.cases[case]["event_time"])
        events = [dict(row, source=scope["source"], valid_tokens=80)
                  for row in lines(self.root / case / "elasticsearch.bulk.ndjson")[1::2]
                  if row["kind"] == "step" and int(row["step_id"]) <= 8]
        durations = {row["timestamp_ms"]: row["value"] * 1000
                     for row in lines(self.root / case / "metric-index.ndjson")
                     if row["metric"] == "sre_sim_training_step_duration_seconds"}
        window, _ = build_window(identity, scope, end - LOOKBACK, end, events, durations,
                                 lambda args: {"status": "not_found"})
        reference = analyze_window(window)["recovery_baseline"]
        self.assertEqual(reference["first_slow_at"], next(r["@timestamp"] for r in events if r["step_id"] == "6"))
        self.assertAlmostEqual(reference["valid_tokens_per_s"],
                               400000 / sum(r["duration_ms"] for r in events if r["baseline"]))

    def test_observed_windows_match_registered_model_results(self):
        for case, manifest in self.cases.items():
            with self.subTest(case=case):
                identity = manifest["identity"]
                scope = {key: val for key, val in identity.items() if key != "step_id"}
                scope["source"] = "synthetic"
                end = datetime.fromisoformat(manifest["event_time"]) + timedelta(seconds=4)
                events = lines(self.root / case / "elasticsearch.bulk.ndjson")[1::2]
                metrics = lines(self.root / case / "metric-index.ndjson")
                resources = [dict(row, metric=row["metric"].removeprefix("sre_sim_")) for row in metrics]
                durations = {row["timestamp_ms"]: row["value"] * 1000 for row in metrics
                             if row["metric"] == "sre_sim_training_step_duration_seconds"}
                lookup = lambda args: read_topology(self.root / "input/topology", "training", args)
                window, coverage = build_window(identity, scope, end - LOOKBACK, end, events, durations, lookup, resources)
                self.assertEqual(analyze_window(window), self.report(case))
                self.assertFalse(any(coverage.values()))
                if case == "network-slow":
                    target_time = round(datetime.fromisoformat(manifest["event_time"]).timestamp() * 1000)
                    durations[target_time] += 20
                    window, coverage = build_window(identity, scope, end - LOOKBACK, end, events, durations, lookup)
                    self.assertEqual(coverage["conflicting_duration_steps"], ["8"])
                    self.assertEqual(analyze_window(window)["baseline"]["status"], "missing_telemetry")
                    del durations[target_time]
                    window, coverage = build_window(identity, scope, end - LOOKBACK, end, events, durations, lookup)
                    self.assertEqual(coverage["missing_duration_steps"], ["8"])
                if case == "missing-transfer":
                    for event in events:
                        if event["kind"] == "collective" and event["step_id"] == "8":
                            del event["transfer_ms"]
                    window, _ = build_window(identity, scope, end - LOOKBACK, end, events, durations, lookup, resources)
                    self.assertEqual(analyze_window(window), self.report(case))
