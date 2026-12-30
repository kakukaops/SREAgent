"""Check observable diagnosis claims against a loaded A3 replay dataset."""
import argparse
import json
from datetime import timedelta
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from modules.step_trace.src.evidence.observed_window import read_observed_window
from modules.observability.src.a3_native_logs import INDEX as DEVICE_INDEX, normalize_line
from modules.topology.src.training_topology import read_topology, timestamp

BASELINES = {
    "healthy": "normal", "workload-change": "insufficient_baseline", "checkpoint": "excluded_stage",
    "npu-throttle": "confirmed", "host-contention": "confirmed", "storage-slow": "confirmed",
    "network-slow": "confirmed", "unknown-path": "confirmed", "missing-clock": "confirmed",
    "missing-rank": "confirmed", "stalled": "missing_telemetry", "collection-gap": "missing_telemetry",
    "rescheduled": "confirmed", "transient-slow": "pending", "missing-transfer": "confirmed",
    "dual-npu-throttle": "confirmed", "graph-bad-fit": "confirmed", "rescheduled-unverified": "confirmed",
    "hccs-crc": "confirmed",
}
NATIVE_METRICS = {
    "npu-throttle": "npu_chip_info_aicore_current_freq",
    "host-contention": "node_pressure_cpu_waiting_seconds_total",
    "storage-slow": "node_disk_read_time_seconds_total",
    "network-slow": "npu_chip_roce_new_pkt_rty_num",
    "hccs-crc": "sre_a3_switch_optical_rx_power_dbm",
}
RAW_FAMILIES = {"npu-throttle": "cann", "hccs-crc": "hccl", "network-slow": "vrp"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sample_matches(signal, row, bindings):
    asset, labels = signal["asset"], row["labels"]
    if row["metric"] != signal["source_metric"] or row["timestamp_ms"] != signal["sample_time_ms"]:
        return False
    for binding in bindings:
        if "switch" in asset:
            if (asset["switch"], asset["port"], asset.get("optical_lane")) == (
                    binding.get("switch"), binding.get("port"), labels.get("lane")) and all(
                    labels[key] == binding[field] for key, field in (("switch_uid", "switch_uid"), ("port", "port"))):
                return True
            continue
        if asset["node"] != binding["node"] or labels.get("node_uid") != binding.get("node_uid"):
            continue
        if "device" in asset and (asset["device"] != binding["physical_npu"]
                                  or labels.get("vdie_id") != binding.get("exporter_vdie_id")):
            continue
        if "storage_device" in asset and labels.get("device") != binding.get("storage_device"):
            continue
        return True
    return False


def validate_report(dataset, case, report, lookup):
    name = case["case"]
    require(report["identity"] == case["identity"] and report["source"] == "synthetic", f"{name}: identity mismatch")
    require(report["baseline"]["status"] == BASELINES[name], f"{name}: unexpected baseline")
    diagnosis = report["diagnosis"]
    if name in NATIVE_METRICS:
        candidate = diagnosis["candidates"][0]
        signals = candidate["resource_evidence"]["signals"]
        supported = [row for row in signals if row.get("source_metric") == NATIVE_METRICS[name]
                     and row["relation"] == "supports"]
        require(supported, f"{name}: native signal did not reach the candidate")
        incident = round(timestamp(case["event_time"]).timestamp() * 1000)
        samples = [json.loads(line) for line in (dataset / name / "native-resource-index.ndjson").read_text().splitlines()]
        bindings = [lookup(rank, case["event_time"]) for rank in range(4)]
        for signal in supported:
            matches = [row for row in samples if sample_matches(signal, row, bindings)]
            require(matches and signal["sample_time_ms"] < incident
                    and signal["sample_age_ms"] == incident - signal["sample_time_ms"]
                    and signal["healthy_samples"] >= 3, f"{name}: no exact source asset, sample time or baseline")
        if name == "npu-throttle":
            physical = lookup(2, case["event_time"])
            signal = supported[0]
            require(candidate.get("rank") == 2 and candidate["physical_npu"] == physical["physical_npu"]
                    and signal["asset"]["device"] == physical["physical_npu"], f"{name}: wrong incident device")
            require(any(row["labels"].get("vdie_id") == physical["exporter_vdie_id"]
                        and row["labels"].get("node_uid") == physical["node_uid"]
                        and row["timestamp_ms"] == signal["sample_time_ms"]
                        and row["metric"] == signal["source_metric"]
                        and row["value"] * 1_000_000 == signal["incident_value"] for row in samples),
                    f"{name}: frequency cannot be traced to the exact Exporter sample")
    if name in {"network-slow", "hccs-crc", "unknown-path"}:
        candidate = diagnosis["candidates"][0]
        matched = name != "unknown-path"
        require(candidate["path_association"] == ("collective_matched" if matched else "physical_adjacency_only")
                and bool(candidate["verified_shared_paths"]) == matched, f"{name}: incorrect path evidence level")
        for rank in range(4):
            binding = lookup(rank, case["event_time"])
            require(candidate["physical_links_by_rank"][str(rank)] == binding["physical_links"],
                    f"{name}: incident chain differs from registered inventory for rank {rank}")
    if name in RAW_FAMILIES:
        family = RAW_FAMILIES[name]
        raw = dataset / name / f"{family}.log"
        require(raw.is_file(), f"{name}: required source log fixture is missing")
        source = json.loads(raw.with_suffix(".source.json").read_text())
        event = normalize_line(raw.read_text(), source, 1)
        matches = [row for row in diagnosis.get("resource_events", []) if row["event_id"] == event["event_id"]]
        require(matches and matches[0]["source_ref"] == source["source_ref"]
                and matches[0]["line_number"] == 1, f"{name}: raw log cannot be traced")
        if family == "vrp":
            linked = matches[0].get("link_id")
            signals = diagnosis["candidates"][0]["resource_evidence"]["signals"]
            require(linked and any(row.get("link_id") == linked for row in signals)
                    and any(link["link_id"] == linked
                            for link in lookup(2, case["event_time"])["physical_links"]),
                    f"{name}: switch log, metrics and wiring do not join")
    if name in {"missing-clock", "missing-rank", "missing-transfer"}:
        require(diagnosis["collectives"][0]["status"] == "insufficient_evidence", f"{name}: missing fields promoted")
    if name == "rescheduled":
        before = lookup(2, case["event_time"])
        after = lookup(2, (timestamp(case["event_time"]) + timedelta(seconds=2)).isoformat())
        require(before["pod_uid"] != after["pod_uid"]
                and before["physical_links"][0]["link_id"] != after["physical_links"][0]["link_id"]
                and report["recovery"]["observed_recovery_fraction"] >= .9, f"{name}: historical claim failed")
    if name == "rescheduled-unverified":
        require("observed_recovery_fraction" not in report["recovery"], f"{name}: incomparable recovery promoted")
    if name == "graph-bad-fit":
        require(diagnosis["recovery_gain_estimate"] is None, f"{name}: rejected graph produced an estimate")


def run_gate(dataset, prometheus, elasticsearch, training_index, device_index):
    rows = json.loads((dataset / "manifest.json").read_text())["cases"]
    cases = {row["case"]: row for row in rows}
    require(set(cases) == BASELINES.keys() and len(cases) == len(rows), "fixture coverage differs from acceptance matrix")
    registry = dataset / "input/topology"

    def read(case, root=registry, *, overrides=None, cutoff=None):
        identity = case["identity"]
        args = dict(identity, event_time=cutoff or (timestamp(case["event_time"]) + timedelta(seconds=4)).isoformat())
        args.update(overrides or {})
        return read_observed_window(
            prometheus, elasticsearch, training_index, "sre_sim_training_step_duration_seconds",
            identity["namespace"], args, lambda query: read_topology(root, identity["namespace"], query),
            device_event_index=device_index,
        )

    for case in rows:
        result = read(case)
        require(result["status"] == "available", f'{case["case"]}: observed window {result["status"]}')

        def lookup(rank, observed):
            response = read_topology(registry, case["identity"]["namespace"],
                                     dict(case["identity"], rank=str(rank), event_time=observed))
            require(response["status"] == "available", f'{case["case"]}: topology {response["status"]}')
            return response["binding"]

        validate_report(dataset, case, result["report"], lookup)

    with TemporaryDirectory() as temp:
        shadow = Path(temp) / "topology"
        copytree(registry, shadow)

        def mutate(case, rank, change):
            identity = cases[case]["identity"]
            path = shadow / identity["cluster_id"] / identity["namespace"] / case / identity["attempt_id"] / f"{rank}.json"
            artifact = json.loads(path.read_text())
            change(artifact["bindings"][0])
            path.write_text(json.dumps(artifact))

        mutate("npu-throttle", 2, lambda binding: binding.update(exporter_vdie_id="different-device"))
        result = read(cases["npu-throttle"], shadow)
        candidate = result["report"]["diagnosis"]["candidates"][0]
        require(candidate["rank"] == 2 and candidate["resource_evidence"]["confidence"] == "timing_only",
                "wrong Exporter identity changed the timing candidate or supplied corroboration")
        for case, change in (
            ("network-slow", lambda binding: binding.pop("physical_links")),
            ("hccs-crc", lambda binding: binding["physical_links"][0].update(
                valid_to=(timestamp(cases["hccs-crc"]["event_time"]) - timedelta(seconds=1)).isoformat())),
        ):
            mutate(case, 2, change)
            diagnosis = read(cases[case], shadow)["report"]["diagnosis"]
            candidate = diagnosis["candidates"][0]
            require(diagnosis["collectives"][0]["status"] == "communication_slow"
                    and not candidate["verified_shared_paths"]
                    and candidate["path_association"] == "physical_adjacency_only",
                    f"{case}: missing or expired link still proved a path")

    wrong = read(cases["network-slow"], overrides={"attempt_id": "unrelated-attempt"})
    require(wrong["status"] == "not_found", "unrelated attempt was joined")
    early = read(cases["rescheduled"], cutoff=cases["rescheduled"]["event_time"])
    require("observed_recovery_fraction" not in early["report"]["recovery"], "recovery evidence leaked past cutoff")
    return {"baseline_cases": len(rows), "negative_checks": 5, "status": "passed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--prometheus", required=True)
    parser.add_argument("--elasticsearch", required=True)
    parser.add_argument("--training-index", default="sre-synthetic-training")
    parser.add_argument("--device-index", default=DEVICE_INDEX)
    args = parser.parse_args()
    try:
        result = run_gate(args.dataset, args.prometheus, args.elasticsearch, args.training_index, args.device_index)
    except (ValueError, OSError, KeyError, IndexError, TypeError) as error:
        parser.exit(1, f"Diagnosis acceptance failed: {error}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
