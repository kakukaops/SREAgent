"""Generate the offline training topology view and its synthetic replay evidence."""
import argparse
import json
from pathlib import Path

from modules.topology.src.presentation import devices, project, write_page
from modules.topology.src.fabric_links import bind_chain, link_id
from modules.fault_isolation.src.fault_isolation import analyze_window
from modules.common.json_file import save_json
from modules.simulation.src.npu_telemetry import INCIDENT_VALUES, snapshot_exposition, trend_samples

CASES = ("switch-fault", "lingqu-fault", "card-slow", "unknown-path", "healthy")
SNAPSHOT = "2026-01-01T00:00:16+00:00"


def topology():
    pods = []
    rank = 0
    for pod_index in range(1, 5):
        pod = {"id": f"A3-{pod_index:02}", "switches": []}
        pod["lingqu_switches"] = [
            {"id": f"{pod['id']}-lingqu-{index:02}", "path": f"lingqu/{pod['id']}/{index:02}",
             "fabric": "灵衢", "switch_ids": []}
            for index in range(1, 5)
        ]
        for switch_index in range(1, 9):
            switch = f"{pod['id']}-leaf-{switch_index:02}"
            lingqu = pod["lingqu_switches"][(switch_index - 1) // 2]
            lingqu["switch_ids"].append(switch)
            hosts = []
            for host_index in range(1, 7):
                host = f"{switch}-host-{host_index:02}"
                devices = []
                for card in range(8):
                    devices.append({"id": f"{host}/npu-{card}", "rank": rank})
                    rank += 1
                hosts.append({"id": host, "devices": devices})
            pod["switches"].append({"id": switch, "path": f"roce/{switch}", "fabric": "RoCE",
                                    "lingqu": lingqu["id"], "hosts": hosts,
                                    "uplinks": ["sim-spine-a", "sim-spine-b"]})
        pods.append(pod)
    return {"version": "synthetic-a3-four-pods-v2", "source": "synthetic", "captured_at": SNAPSHOT,
            "spines": ["sim-spine-a", "sim-spine-b"], "pods": pods}


def indexed_fabric():
    from modules.simulation.src.a3_fabric_telemetry import fabric_inventory

    return {(row["segment"], row["left"]["device"], row["left"]["port"]):
            dict(row, source="synthetic", link_id=link_id(row)) for row in fabric_inventory()}


def scenario(snapshot, case, inventory=None):
    selected_switch = snapshot["pods"][1]["switches"][2]
    participants = [rank["rank"] for host in selected_switch["hosts"][:2] for rank in host["devices"]]
    late = participants[8]
    step_context = {"config": "a3-synthetic-1536", "tokens": 1_048_576, "stage": "train"}
    transfer_slow = case in {"switch-fault", "lingqu-fault", "unknown-path"}
    extra = 40 if case != "healthy" else 0
    duration = 100 + extra
    evidence = {
        "group_id": "dp-window-2-3", "sequence_id": "8:0", "members": participants,
        "ready_ms": {str(rank): 120 if rank == late and case == "card-slow" else 80 for rank in participants},
        "clock_error_ms": 1, "clock_alignment_ref": "synthetic-aligned", "healthy_arrival_skew_ms": 5,
        "transfer_ms": 60 if transfer_slow else 20, "healthy_transfer_ms": 20,
        "same_operation_and_bytes": True,
    }
    identity = {"cluster_id": "synthetic-a3-1536", "namespace": "training", "run_id": case,
                "attempt_id": "attempt-1", "step_id": "8"}
    steps = [dict(step_context, step_id=str(step), duration_ms=duration) for step in (6, 7, 8)]
    steps[-1]["collectives"] = [evidence]
    if case == "card-slow":
        steps[-1]["rank_phases"] = [{"rank": late, "phase": "compute", "comparable": True,
                                     "healthy_ms": 55, "duration_ms": 95}]
    lingqu_paths = {group["id"]: group["path"] for pod in snapshot["pods"] for group in pod["lingqu_switches"]}
    bindings = {str(card["rank"]): {"node": host["id"], "physical_npu": card["id"],
                                  "verified_paths": [] if case == "unknown-path" else [
                                      lingqu_paths[switch["lingqu"]] if case == "lingqu-fault" else switch["path"]
                                  ]}
                for _, switch, host, card in devices(snapshot)}
    # The diagnostic input includes the observed communication group. The topology view
    # separately holds the entire placement, including ranks without incident evidence.
    window = {"identity": identity, "source": "synthetic",
              "healthy": [dict(step_context, duration_ms=100) for _ in range(5)],
              "steps": steps, "topology": {str(rank): bindings[str(rank)] for rank in participants}}
    if inventory and transfer_slow:
        hccs = case == "lingqu-fault"
        for binding in window["topology"].values():
            npu, host = binding["physical_npu"], binding["node"]
            access = inventory["hccs_electrical", npu, "sim-hccs-p2"] if hccs else inventory["roce_access", npu, "sim-roce"]
            relay = access["right"]["device"]
            next_link = inventory["hccs_optical", relay, "sim-uplink-01"] if hccs else inventory["roce_uplink", relay, "sim-up-a"]
            witness = next_link["right" if hccs else "left"]
            binding.update(node_uid=host, switch=witness["device"], port=witness["port"],
                           fabric_plane="hccs" if hccs else "roce")
            binding["physical_links"] = bind_chain(binding, [access, next_link], "synthetic")
        if case != "unknown-path":
            path = next(iter(window["topology"].values()))["verified_paths"][0]
            evidence.update(verified_paths=[path], path_evidence_ref=f"synthetic-a3-1536/{case}/8:0",
                            transport="hccs" if hccs else "roce")
            evidence["path_links"] = {path: {rank: [row["link_id"] for row in binding["physical_links"]]
                                            for rank, binding in window["topology"].items()}}
    return window, evidence


def write_telemetry(directory, snapshot, window, evidence):
    case = window["identity"]["run_id"]
    identity = window["identity"]
    degraded = next(switch["id"] for _, switch, _, card in devices(snapshot)
                    if card["rank"] == evidence["members"][0])
    metric_names = ("port_retransmits_total", "lingqu_crc_errors_total", "training_step_duration_seconds")
    samples = {name: [] for name in metric_names}
    logs = []
    for pod, switch, host, card in devices(snapshot):
        rank = card["rank"]
        # All placements are simulated. Only the group has matched operation telemetry.
        binding = window["topology"].get(str(rank), {})
        links = binding.get("physical_links", [])
        attrs = {"node_uid": binding["node_uid"], "evidence_switch": binding["switch"], "port": binding["port"],
                 "fabric_plane": binding["fabric_plane"], "fabric_link_ids": [row["link_id"] for row in links]} if links else {}
        logs.append(dict(identity, **{"@timestamp": SNAPSHOT}, source="synthetic", kind="placement",
                         rank=rank, superpod=pod["id"], switch=switch["id"], node=host["id"],
                         physical_npu=card["id"], observed_collective=rank in evidence["members"],
                         verified_paths=binding.get("verified_paths", []), **attrs))
    metric_scope = f'cluster_id="{identity["cluster_id"]}",run_id="{case}",attempt_id="{identity["attempt_id"]}",source="synthetic"'
    degraded_lingqu = next(switch["lingqu"] for _, switch, _, card in devices(snapshot)
                           if card["rank"] == evidence["members"][0])
    for pod in snapshot["pods"]:
        for group in pod["lingqu_switches"]:
            value = 37 if case == "lingqu-fault" and group["id"] == degraded_lingqu else 0
            samples["lingqu_crc_errors_total"].append(f'{{{metric_scope},switch="{group["id"]}"}} {value}')
        for switch in pod["switches"]:
            labels = f'{metric_scope},switch="{switch["id"]}"'
            value = 123 if case == "switch-fault" and switch["id"] == degraded else 0
            samples["port_retransmits_total"].append(f"{{{labels}}} {value}")
    logs.append(dict(identity, **{"@timestamp": SNAPSHOT}, source="synthetic", kind="collective", **evidence))
    for position, sample in enumerate([*window["healthy"], *window["steps"]], 1):
        step = sample.get("step_id", str(position))
        samples["training_step_duration_seconds"].append(f'{{{metric_scope},step_id="{step}"}} {sample["duration_ms"] / 1000}')
        logs.append(dict(identity, **{"@timestamp": SNAPSHOT}, source="synthetic", kind="step",
                         step_id=step, config=sample["config"], tokens=sample["tokens"], stage=sample["stage"],
                         baseline=position <= 5, expected_ranks=1536))
    for phase in window["steps"][-1].get("rank_phases", []):
        logs.append(dict(identity, **{"@timestamp": SNAPSHOT}, source="synthetic", kind="rank_phase", **phase))
    prom = []
    for name, values in samples.items():
        kind = "counter" if name.endswith("_total") else "gauge"
        prom.append(f"# TYPE sre_sim_{name} {kind}")
        prom.extend(f"sre_sim_{name}{sample}" for sample in values)
    (directory / "prometheus.prom").write_text("\n".join(prom) + "\n")
    with (directory / "elasticsearch.bulk.ndjson").open("w") as stream:
        for index, event in enumerate(logs):
            for row in ({"index": {"_index": "sre-synthetic-topology", "_id": f"{case}-{index}"}}, event):
                stream.write(json.dumps(row) + "\n")


def generate(output):
    output.mkdir(parents=True)
    snapshot = topology()
    save_json(output / "topology.json", snapshot)
    scenarios = write_scenarios(output, snapshot)
    write_observability(output, snapshot)
    write_scrape_config(output)
    return write_page(output, snapshot, scenarios)


def write_scenarios(output, snapshot):
    inventory = indexed_fabric()
    scenarios = {}
    for case in CASES:
        window, evidence = scenario(snapshot, case, inventory)
        report = analyze_window(window)
        state = scenarios[case] = project(snapshot, report)
        directory = output / case
        save_json(directory / "diagnosis-window.json", window)
        save_json(directory / "diagnosis-report.json", report)
        save_json(directory / "topology-state.json", state)
        write_telemetry(directory, snapshot, window, evidence)
    return scenarios



def refresh_observability(output):
    snapshot = json.loads((output / "topology.json").read_text())
    inventory = indexed_fabric()
    for case in CASES:
        window, evidence = scenario(snapshot, case, inventory)
        write_telemetry(output / case, snapshot, window, evidence)
    write_observability(output, snapshot)


def write_observability(output, snapshot):
    from modules.simulation.src import a3_fabric_telemetry as fabric
    from modules.simulation.src.observability_events import EVENT_FIELDS, event_rows, prometheus_events, write_events

    write_npu_telemetry(output, snapshot)
    # Regenerate atomically visible scrape artifacts without replacing an active fixture mount.
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=output) as directory:
        generated = Path(directory) / "fabric"
        fabric.generate(generated)
        destination = output / "fabric-inventory"
        destination.mkdir(exist_ok=True)
        for name in ("links.ndjson", "selected-links.json", "manifest.json"):
            (generated / name).replace(destination / name)
        for name in ("a3-fabric.prom", "a3-fabric-trends.json", "a3-live-ports.json"):
            (generated / name).replace(output / name)
    inventory = fabric.fabric_inventory()
    links = {segment: dict(link, link_id=fabric.link_id(link))
             for segment, link in fabric.replay_training_links(list(inventory)).items()}
    placement = {card["rank"]: {"node": host["id"], "physical_npu": card["id"]}
                 for _, _, host, card in devices(snapshot)}
    seeds = [seed for name in ("a3-fabric-trends.json", "npu-trends.json")
             for seed in json.loads((output / name).read_text())]
    counts, events = {}, []
    for case in CASES:
        window, evidence = scenario(snapshot, case)
        directory = output / case
        directory.mkdir(exist_ok=True)
        rows = list(event_rows(window["identity"], snapshot["captured_at"], placement, evidence["members"], links))
        counts[case] = write_events(directory, rows, seeds)
        events.extend(rows)
    (output / "device-events.prom").write_text(prometheus_events(events))
    save_json(output / "observability-manifest.json", {
        "source": "synthetic", "event_schema_version": 1, "event_counts": counts,
        "event_types": sorted(EVENT_FIELDS), "fabric_manifest": "fabric-inventory/manifest.json",
        "physical_links": links, "time_alignment": "historical event/metric evidence pairs; scrape time for live charts",
    })


def write_npu_telemetry(output, snapshot):
    placement = {
        card["rank"]: {"node": host["id"], "device": card["id"],
                       "superpod": pod["id"], "rank": str(card["rank"]), "source": "synthetic"}
        for pod, _, host, card in devices(snapshot)
    }
    trends = []
    for case in INCIDENT_VALUES:
        _, evidence = scenario(snapshot, case)
        members = evidence["members"]
        suspect = members[8] if case == "card-slow" else members[0]
        peer = next(rank for rank in members if placement[rank]["node"] != placement[suspect]["node"])
        for rank in (suspect, suspect ^ 1, peer):
            labels = dict(placement[rank], run_id=case)
            trends.extend(trend_samples(labels, case, rank == suspect))
    save_json(output / "npu-trends.json", trends)
    (output / "npu-snapshot.prom").write_text(snapshot_exposition(placement.values()))


def write_scrape_config(output, include_fixture_replay=False):
    jobs = []
    if include_fixture_replay:
        jobs.extend((case, f"/{case}/prometheus.prom", 30) for case in CASES)
        jobs.append(("server-status", "/server-status.prom", 30))
    jobs.append(("a3-live-status", "/a3-live-status.prom", 5))
    jobs.append(("a3-live-evidence", "/a3-live-evidence.prom", 5))
    if (output / "npu-snapshot.prom").is_file():
        jobs.append(("npu-snapshot", "/npu-snapshot.prom", 120))
    if (output / "npu-trends.json").is_file():
        jobs.append(("npu-trends", "/npu-trends.prom", 5))
    if (output / "a3-fabric.prom").is_file():
        jobs.append(("a3-fabric", "/a3-live-system.prom", 60))
    if (output / "a3-fabric-trends.json").is_file():
        jobs.append(("a3-fabric-trends", "/a3-fabric-trends.prom", 5))
    if (output / "a3-live-ports.json").is_file():
        jobs.append(("a3-live-ports", "/a3-live-ports.prom", 60))
    scrape = ["scrape_configs:"]
    for name, metrics_path, interval in jobs:
        scrape.extend([f"  - job_name: {name}", f"    scrape_interval: {interval}s",
                       f"    metrics_path: {metrics_path}",
                       "    fallback_scrape_protocol: PrometheusText0.0.4",
                       "    file_sd_configs:", '      - files: ["/replay-control/targets.json"]'])
        if name in CASES and (output / "npu-snapshot.prom").is_file():
            scrape.extend(["    metric_relabel_configs:", "      - source_labels: [__name__]",
                           "        regex: sre_sim_npu_(clock_hertz|compute_active_ratio)", "        action: drop"])
    scrape.extend(["  - job_name: a3-rank-diagnostic-evidence", "    scrape_interval: 15s",
                   "    metrics_path: /a3-rank-evidence.prom", "    static_configs:",
                   '      - targets: ["exporter:8000"]'])
    (output / "prometheus.yaml").write_text("\n".join(scrape) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Replay fixture directory")
    parser.add_argument("--refresh-observability", action="store_true", help="Refresh A3 metrics and event fixtures")
    parser.add_argument("--refresh-fabric-bindings", action="store_true",
                        help="Rebuild diagnostic windows, reports and evidence from the dual-ended inventory")
    parser.add_argument("--refresh-npu", action="store_true", help="Refresh NPU fixtures and scrape configuration")
    parser.add_argument("--scrape-config-only", action="store_true",
                        help="Rewrite the generated Prometheus config in an existing fixture directory")
    parser.add_argument("--include-fixture-replay", action="store_true",
                        help="Also scrape the five historical scenarios for isolated backend verification")
    args = parser.parse_args()
    try:
        if args.refresh_fabric_bindings:
            snapshot = json.loads((args.output / "topology.json").read_text())
            scenarios = write_scenarios(args.output, snapshot)
            write_observability(args.output, snapshot)
            write_scrape_config(args.output, args.include_fixture_replay)
            print(write_page(args.output, snapshot, scenarios))
        elif args.refresh_observability:
            refresh_observability(args.output)
        elif args.refresh_npu:
            write_npu_telemetry(args.output, json.loads((args.output / "topology.json").read_text()))
        if not args.refresh_fabric_bindings and (args.scrape_config_only or args.refresh_npu or args.refresh_observability):
            write_scrape_config(args.output, args.include_fixture_replay)
            print(args.output / "prometheus.yaml")
        elif not args.refresh_fabric_bindings:
            print(generate(args.output))
            if args.include_fixture_replay:
                write_scrape_config(args.output, True)
    except FileExistsError:
        parser.exit(2, "Output directory already exists; select a new path.\n")
