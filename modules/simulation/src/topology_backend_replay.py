"""Replay synthetic topology diagnostics using Prometheus and Elasticsearch APIs."""
import argparse
import json
import math
import time
from collections import defaultdict
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from modules.step_trace.src.isolation.fault_isolation import analyze_window
from modules.common.json_file import save_json
from modules.simulation.src.generate_training_topology import CASES
from modules.topology.src.presentation import devices, project, write_page
from modules.topology.src.fabric_links import bind_chain
from modules.simulation.src.observability_events import INDEX as EVENT_INDEX

INDEX = "sre-synthetic-topology"
METRIC_DIMENSIONS = {
    "training_step_duration_seconds": "step_id",
    "npu_clock_hertz": "device",
    "npu_compute_active_ratio": "device",
    "port_retransmits_total": "switch",
    "lingqu_crc_errors_total": "switch",
}


def api(url, payload=None, content_type="application/json"):
    headers = {"Content-Type": content_type}
    body = payload if isinstance(payload, bytes) or payload is None else json.dumps(payload).encode()
    with urlopen(Request(url, data=body, headers=headers), timeout=12) as response:
        return json.load(response)


def scope(case):
    return {"cluster_id": "synthetic-a3-1536", "namespace": "training",
            "run_id": case, "attempt_id": "attempt-1", "source": "synthetic"}


def get_logs(endpoint, identity, snapshot_time):
    result = api(f"{endpoint}/{INDEX}/_search", {
        "size": 2048, "track_total_hits": True,
        "query": {"bool": {"filter": [
            *[{"term": {f"{key}.keyword": value}} for key, value in identity.items()],
            {"term": {"@timestamp": snapshot_time}},
        ]}},
    })["hits"]
    if result["total"]["value"] > len(result["hits"]):
        raise ValueError("simulation exceeded the replay query limit")
    return [item["_source"] for item in result["hits"]]


def get_metrics(endpoint, identity):
    match = ",".join(f"{key}={json.dumps(identity[key])}"
                     for key in ("cluster_id", "run_id", "attempt_id", "source"))
    names = "|".join("sre_sim_" + name for name in METRIC_DIMENSIONS)
    query = '{__name__=~"' + names + '",' + match + '}'
    result = api(f"{endpoint}/api/v1/query?" + urlencode({"query": query}))
    if result["status"] != "success" or result["data"]["resultType"] != "vector":
        raise ValueError("expected a Prometheus instant vector")
    grouped = defaultdict(dict)
    for row in result["data"]["result"]:
        labels = row["metric"]
        name = labels["__name__"].removeprefix("sre_sim_")
        key = labels[METRIC_DIMENSIONS[name]]
        value = float(row["value"][1])
        if key in grouped[name] or not math.isfinite(value):
            raise ValueError(f"duplicate or invalid series {name}/{key}")
        grouped[name][key] = value
    # Prefer the shared catalog. Historical series from older installs remain a compatibility fallback.
    for key, metric, scale in (("npu_clock_hertz", "frequency_mhz", 1e6),
                               ("npu_compute_active_ratio", "core_util", .01)):
        run = json.dumps(identity["run_id"])
        expr = (f'sre_sim_npu_a3_trend_{metric}{{run_id={run},source="synthetic"}}'
                f' or on(device) sre_sim_npu_a3_{metric}{{source="synthetic"}}')
        rows = api(f"{endpoint}/api/v1/query?" + urlencode({"query": expr}))["data"]["result"]
        if len(rows) >= len(grouped[key]):
            grouped[key] = {row["metric"]["device"]: float(row["value"][1]) * scale for row in rows}
    return grouped


def joined_window(snapshot, identity, events, metrics, inventory=None):
    rows = defaultdict(list)
    for event in events:
        rows[event["kind"]].append(event)
    asset_ids = {card["rank"]: (host["id"], card["id"]) for _, _, host, card in devices(snapshot)}
    placement = {}
    for row in rows["placement"]:
        rank = row["rank"]
        if rank in placement or asset_ids.get(rank) != (row["node"], row["physical_npu"]):
            raise ValueError("Elasticsearch rank binding disagrees with topology snapshot")
        placement[rank] = {key: row[key] for key in ("node", "physical_npu", "verified_paths")}
        if row.get("fabric_link_ids"):
            binding = placement[rank]
            binding.update(node_uid=row["node_uid"], switch=row["evidence_switch"], port=row["port"],
                           fabric_plane=row["fabric_plane"])
            if inventory is not None and all(ref in inventory for ref in row["fabric_link_ids"]):
                binding["physical_links"] = bind_chain(
                    binding, [inventory[ref] for ref in row["fabric_link_ids"]], identity["source"])
    if set(placement) != set(asset_ids) or len(rows["collective"]) != 1:
        raise ValueError("incomplete placement or collective data")
    collective = rows["collective"][0]
    target = collective["step_id"]
    durations = metrics["training_step_duration_seconds"]
    healthy, current = [], []
    seen = set()
    for row in rows["step"]:
        step = row["step_id"]
        if step in seen or step not in durations:
            raise ValueError("missing or duplicate Step join between Elasticsearch and Prometheus")
        seen.add(step)
        item = {key: row[key] for key in ("step_id", "config", "tokens", "stage")}
        item["duration_ms"] = durations[step] * 1000
        (healthy if row["baseline"] else current).append(item)
        if step == target:
            item["collectives"] = [{key: collective[key] for key in (
                "group_id", "sequence_id", "members", "ready_ms", "clock_error_ms", "clock_alignment_ref",
                "healthy_arrival_skew_ms", "transfer_ms", "healthy_transfer_ms", "same_operation_and_bytes",
            )}]
            item["collectives"][0].update({key: collective[key] for key in
                                          ("path_links", "path_evidence_ref", "verified_paths", "transport")
                                          if key in collective})
            item["rank_phases"] = [{key: phase[key] for key in
                                     ("rank", "phase", "duration_ms", "healthy_ms", "comparable")}
                                    for phase in rows["rank_phase"] if phase["step_id"] == target]
    if seen != set(durations) or target not in {row["step_id"] for row in current}:
        raise ValueError("Prometheus and Elasticsearch Step windows differ")
    public_identity = {key: value for key, value in identity.items() if key != "source"}
    return {"identity": dict(public_identity, step_id=target), "source": identity["source"],
            "healthy": healthy, "steps": current,
            "topology": {str(rank): placement[rank] for rank in collective["members"]}}


def attach_metrics(snapshot, state, metrics, counts):
    cards = {card["id"] for _, _, _, card in devices(snapshot)}
    clocks = metrics["npu_clock_hertz"]
    active = metrics["npu_compute_active_ratio"]
    roce = metrics["port_retransmits_total"]
    lingqu = metrics["lingqu_crc_errors_total"]
    expected_roce = {group["id"] for pod in snapshot["pods"] for group in pod["switches"]}
    expected_lingqu = {group["id"] for pod in snapshot["pods"] for group in pod["lingqu_switches"]}
    if set(clocks) != cards or set(active) != cards or set(roce) != expected_roce or set(lingqu) != expected_lingqu:
        raise ValueError("Prometheus asset labels disagree with topology snapshot")
    return dict(state, backend={"es_documents": counts, "prom_series": sum(len(x) for x in metrics.values())},
                card_metrics={device: [clocks[device], active[device]] for device in sorted(cards)},
                switch_metrics={**{key: {"roce_retransmits": val} for key, val in roce.items()},
                                **{key: {"lingqu_crc_errors": val} for key, val in lingqu.items()}})


def replay_device_events(dataset, endpoint, identity):
    fixture = dataset / "device-events.bulk.ndjson"
    if not fixture.exists():
        return []
    bulk = api(f"{endpoint}/_bulk?refresh=wait_for", fixture.read_bytes(), "application/x-ndjson")
    if bulk.get("errors"):
        raise ValueError("Elasticsearch rejected the simulated device events")
    result = api(f"{endpoint}/{EVENT_INDEX}/_search", {
        "size": 100, "track_total_hits": True,
        "sort": [{"@timestamp": "asc"}, {"event_id.keyword": "asc"}],
        "query": {"bool": {"filter": [{"term": {f"{key}.keyword": val}} for key, val in identity.items()]}},
    })["hits"]
    if result["total"]["value"] > len(result["hits"]):
        raise ValueError("simulation exceeded the device event query limit")
    return [row["_source"] for row in result["hits"]]


def replay(dataset, output, prometheus, elasticsearch):
    snapshot = json.loads((dataset / "topology.json").read_text())
    fabric = dataset / "fabric-inventory/links.ndjson"
    inventory = {}
    if fabric.is_file():
        with fabric.open() as rows:
            for line in rows:
                row = json.loads(line)
                if row["link_id"] in inventory:
                    raise ValueError("duplicate link in fabric inventory")
                inventory[row["link_id"]] = row
    scenarios = {}
    for case in CASES:
        payload = (dataset / case / "elasticsearch.bulk.ndjson").read_bytes()
        bulk = api(f"{elasticsearch}/_bulk?refresh=wait_for", payload, "application/x-ndjson")
        if bulk.get("errors"):
            first = next(item["index"]["error"] for item in bulk["items"] if "error" in item["index"])
            raise ValueError(f"Elasticsearch rejected fixture: {first}")
        identity = scope(case)
        events = get_logs(elasticsearch, identity, snapshot["captured_at"])
        for attempt in range(135):
            metrics = get_metrics(prometheus, identity)
            if all(metrics.get(key) for key in METRIC_DIMENSIONS):
                break
            if attempt == 134:
                raise ValueError(f"Prometheus has not scraped {case}")
            time.sleep(1)
        window = joined_window(snapshot, identity, events, metrics, inventory)
        report = analyze_window(window)
        state = attach_metrics(snapshot, project(snapshot, report), metrics, len(events))
        scenarios[case] = state
        save_json(output / case / "joined-window.json", window)
        save_json(output / case / "diagnosis-report.json", report)
        if (dataset / case / "device-events.bulk.ndjson").exists():
            diagnostics = replay_device_events(dataset / case, elasticsearch, identity)
            save_json(output / case / "device-events.json", diagnostics)
        print(case, report["baseline"]["status"], state["candidate_switches"],
              state["candidate_ranks"], len(state["affected_ranks"]))
    return write_page(output, snapshot, scenarios)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--prometheus", default="http://127.0.0.1:29090")
    parser.add_argument("--elasticsearch", default="http://127.0.0.1:29200")
    args = parser.parse_args()
    try:
        print(replay(args.dataset, args.output, args.prometheus.rstrip("/"), args.elasticsearch.rstrip("/")))
    except (ValueError, OSError, URLError) as error:
        parser.exit(2, f"Replay failed: {error}\n")
