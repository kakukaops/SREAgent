"""Offline physical review of Xing dependency endpoints, never an eviction decision."""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from modules.step_trace.src.evidence.resource_evidence import compare_native_resources
from modules.topology.src.fabric_links import active_links, bind_chain, evidence_link
from .xing_dependency import example, trace
from .xing_window import require

PHASES = {"compute_ms": "compute", "comm_ms": "communication", "data_block_ms": "data"}


def instant(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def binding_covers(binding, node, stamps):
    """All baseline and incident observations must lie in one binding epoch."""
    if not binding or binding.get("node") != node or not all(
            binding.get(k) for k in ("node_uid", "physical_npu", "valid_from")):
        return False
    start, stop = (datetime.fromisoformat(binding[k].replace("Z", "+00:00"))
                   if binding.get(k) else None for k in ("valid_from", "valid_to"))
    require(start.tzinfo and (not stop or stop.tzinfo), "binding needs timezone")
    return start <= instant(min(stamps)) and (stop is None or instant(max(stamps)) < stop)


def inspect(config, batch, telemetry):
    result = trace(config, batch)
    endpoints = defaultdict(set)
    for p in result["paths"]:
        if p["stop"] == "phase_candidate":
            end = p["path"][-1]
            endpoints[end["window"], end["rank"], end["review"][0], end["source"]].add(p["step"])
    result["physical_review"] = review_endpoints(config, batch, telemetry, endpoints)
    return result


def review_endpoints(config, batch, telemetry, endpoints, *, match_tokens=False):
    windows = {w["id"]: w for w in batch["windows"]}
    age = telemetry["max_age_ms"]
    require(type(age) is int and age > 0, "invalid freshness budget")
    require(telemetry["version"] == batch["version"], "resource topology mismatch")
    bindings = config["bindings"]
    aliases = defaultdict(set)
    for b in bindings.values():
        aliases[b.get("node_uid"), b.get("exporter_vdie_id")].add(b.get("physical_npu"))
    reports = []
    for (key, rank, field, source), ids in endpoints.items():
        w = windows[key]
        b = bindings.get(str(rank))
        report = dict(window=key, rank=rank, phase=field, steps=sorted(ids),
                      topology=w["axis"], source=source,
                      status="binding_unknown", signals=[])
        reports.append(report)
        stamps = {s["step_id"]: s["timestamp_ms"] for s in w["steps"]}
        if not binding_covers(b, w["nodes"][str(rank)], stamps.values()):
            continue
        asset = dict(b, valid_to=b.get("valid_to"))
        if len(aliases[b["node_uid"], b.get("exporter_vdie_id")]) != 1:
            asset.pop("exporter_vdie_id", None)
        report["binding"] = {k:b[k] for k in ("node", "node_uid", "physical_npu")}
        links = b.get("physical_links", [])
        if links and b.get("switch") and b.get("port") and b.get("switch_uid"):
            bind_chain(b, links, "customer_observed")
            if not all(active_links(links, instant(t)) for t in stamps.values()):
                links = []
        else:
            links = []
        if not links:
            asset.pop("switch_uid", None)

        rows = {s["step_id"]: next(p for p in s["rows"] if p["rank"] == rank) for s in w["steps"]}

        def step_info(s):
            row = rows[s["step_id"]]
            return dict(step_id=s["step_id"], stage=w["scope"]["role"],
                        config=w["scope"]["config"], tokens=row["valid_tokens"])

        healthy = [step_info(s) for s in w["steps"] if s["kind"] == "healthy"]
        support = defaultdict(set)
        conflict = False
        for s in w["steps"]:
            sid = s["step_id"]
            if sid not in ids:
                continue
            reference = healthy
            if match_tokens:
                reference = [h for h in healthy
                             if rows[h["step_id"]]["expert_tokens"] == rows[sid]["expert_tokens"]]
            signals = compare_native_resources(telemetry["samples"], [asset], stamps,
                                               reference, step_info(s), age)
            for signal in signals:
                if signal["phase"] not in (PHASES[field], "host"):
                    continue
                if "switch" in signal["asset"]:
                    if not links or not active_links(links, instant(signal["sample_time_ms"])):
                        continue
                    signal["inventory_link"] = evidence_link(b)
                direct = signal["phase"] == PHASES[field]
                report["signals"].append(dict(signal, step=sid, phase_match=direct))
                if direct and signal["relation"] == "supports":
                    support[signal["metric"]].add(signal["sample_time_ms"])
                if direct and signal["relation"] == "contradicts":
                    conflict = True
        report["independent_samples"] = {k:len(v) for k,v in support.items()}
        report["status"] = ("conflicting" if conflict and support else
                            "repeated_association" if any(len(v) >= 2 for v in support.values()) else
                            "single_sample" if support else "phase_only")
    return reports


def fixture(config):
    config = dict(config, version="synthetic-" + config["version"])
    batch = example(config)
    binding = dict(node="demo-17", node_uid="demo-host17", physical_npu="demo-npu138",
                   exporter_vdie_id="demo-die2", valid_from="2023-11-14T22:13:20Z", valid_to=None)
    samples = [dict(metric="npu_chip_info_aicore_current_freq",
                    labels=dict(node_uid=binding["node_uid"], vdie_id=binding["exporter_vdie_id"]),
                    timestamp_ms=s["timestamp_ms"], value=1000 if s["kind"] == "healthy" else 700)
               for s in batch["windows"][4]["steps"]]
    return dict(config=dict(config, bindings={"138": binding}), batch=batch,
                telemetry=dict(version=batch["version"], max_age_ms=1500, samples=samples))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--example", type=Path)
    mode.add_argument("--input", type=Path)
    args = parser.parse_args()
    output = (fixture(json.loads(args.example.read_text())) if args.example else
              inspect(**json.loads(args.input.read_text())))
    print(json.dumps(output, indent=2))
