"""Read-only validation of one frozen A3 training window. Run as a Python module."""
import argparse
from datetime import timedelta
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from modules.common.training_identity import IDENTITY, profile_identity
from modules.step_trace.src.isolation.fault_isolation import analyze_window, baseline
from modules.step_trace.src.evidence.observed_window import (
    build_window, fetch_device_events, fetch_durations, fetch_events, fetch_rank_details, fetch_series, scope_labels,
)
from modules.step_trace.src.screening.rank_screening import screen_ranks
from modules.profiling.src.import_mounted_profile import read_batch
from modules.topology.src.fabric_links import evidence_link
from modules.topology.src.training_topology import read_topology, timestamp

METRIC = re.compile(r"[A-Za-z_:][A-Za-z0-9_:]*")
INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]*")
ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, sqlite3.Error)


def endpoint(value):
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or any(
        (parsed.username, parsed.password, parsed.query, parsed.fragment)
    ):
        raise ValueError("endpoint must be HTTP(S) without embedded credentials, query or fragment")
    return value.rstrip("/")


def name(value, pattern):
    if not pattern.fullmatch(value):
        raise ValueError("invalid metric or index name")
    return value


def rank_set(values):
    if not isinstance(values, list) or not values or any(type(rank) is not int or rank < 0 for rank in values):
        raise ValueError("expected a nonempty list of nonnegative rank integers")
    if len(set(values)) != len(values):
        raise ValueError("duplicate rank in inventory")
    return set(values)


def verify(config):
    identity = profile_identity(config["identity"])
    check_rank_progress = config.get("check_rank_progress", True)
    expected_ranks = config.get("expected_rank_candidates", [])
    expected_candidates = set() if expected_ranks == [] else rank_set(expected_ranks)
    if "expected_rank_candidates" in config and not check_rank_progress:
        raise ValueError("expected_rank_candidates requires check_rank_progress")
    end = timestamp(config["event_time"])
    lookback_seconds = config.get("lookback_seconds", 1800)
    if type(lookback_seconds) is not int or not 1 <= lookback_seconds <= 86400:
        raise ValueError("lookback_seconds must be between 1 and 86400")
    lookback = timedelta(seconds=lookback_seconds)
    start = end - lookback
    synthetic = identity["cluster_id"] == "synthetic-a3"
    scope = {key: identity[key] for key in IDENTITY[:-1]}
    scope["source"] = "synthetic" if synthetic else "customer_observed"
    prefix = config.get("resource_prefix", "sre_sim_" if synthetic else "sre_")
    prom = endpoint(config["prometheus"]["url"])
    es = endpoint(config["elasticsearch"]["url"])
    index = name(config["elasticsearch"]["training_index"], INDEX)
    step_metric = name(config["prometheus"]["step_metric"], METRIC)
    topology = Path(config["topology_root"])
    checks = {}

    def check(key, operation):
        try:
            value, details = operation()
            checks[key] = dict(status="pass", **details)
            return value
        except HTTPError as error:
            checks[key] = {"status": "fail", "reason": f"HTTP {error.code}; check access, route and index/API"}
        except ERRORS as error:
            checks[key] = {"status": "fail", "reason": str(error)}
        return None

    def pending(key, reason):
        checks[key] = {"status": "pending", "reason": reason}

    def collect_steps():
        events = fetch_events(es, index, scope, start, end)
        steps = []
        seen = set()
        for row in events:
            if row["kind"] != "step":
                continue
            step_id = profile_identity(row)["step_id"]
            if step_id in seen:
                raise ValueError(f"duplicate Elasticsearch Step {step_id}")
            seen.add(step_id)
            if step_id == identity["step_id"]:
                rank_set(row["expected_ranks"])
            if (type(row["baseline"]) is not bool or type(row["completed"]) is not bool
                    or any(not isinstance(row[key], str) or not row[key].strip() for key in ("stage", "config"))
                    or type(row["tokens"]) is not int or row["tokens"] <= 0):
                raise ValueError(f"invalid metadata in Step {step_id}")
            steps.append(row)
        target = next((row for row in steps if row["step_id"] == identity["step_id"]), None)
        if target is None or not target["completed"] or target["baseline"]:
            raise ValueError("select a completed, non-baseline target Step in Elasticsearch")
        return (events, target), {"steps": len(steps), "event_count": len(events), "expected_ranks": len(target["expected_ranks"])}

    def collect_durations():
        durations = fetch_durations(prom, step_metric, scope, end, lookback)
        if not durations:
            raise ValueError("no scoped Step duration samples in Prometheus")
        return durations, {"samples": len(durations), "metric": step_metric}

    es_steps = check("elasticsearch", collect_steps)
    durations = check("prometheus", collect_durations)
    target = es_steps[1] if es_steps else None
    incident = timestamp(target["@timestamp"]) if target else None

    def binding(rank):
        return read_topology(topology, identity["namespace"],
                             dict(identity, rank=str(rank), event_time=incident.isoformat()))

    bindings = {}

    def check_topology():
        failed = []
        for rank in sorted(target["expected_ranks"]):
            result = binding(rank)
            item = result.get("binding", {})
            if (result["status"] != "available" or item["source"] != scope["source"]
                    or any(not isinstance(item[key], str) or not item[key].strip()
                           for key in ("node", "pod_uid", "physical_npu"))
                    or not item["communication_groups"]):
                failed.append((rank, result["status"]))
            else:
                bindings[rank] = result
        if failed:
            raise ValueError(f"{len(failed)} unusable rank bindings; first 20 (rank, lookup status): {failed[:20]}")
        return None, {"bound_ranks": len(bindings)}

    @lru_cache(maxsize=1)
    def rank_series():
        metric = name(prefix + "rank_progress_seconds", METRIC)
        return fetch_series(prom, f"{metric}{{{scope_labels(scope)}}}", scope, end, lookback=lookback)

    def join_window():
        events, target = es_steps
        observed, coverage = build_window(identity, scope, start, end, events, durations,
                                          lambda args: bindings.get(int(args["rank"]), {"status": "not_found"}),
                                          rank_progress=rank_series if check_rank_progress else None,
                                          rank_details=lambda step, observed, ranks:
                                          fetch_rank_details(es, index, scope, step, observed, ranks))
        if coverage["missing_duration_steps"] or coverage["conflicting_duration_steps"]:
            raise ValueError(f"Step timestamp/value mismatches: missing={coverage['missing_duration_steps'][:20]}, "
                             f"conflicting={coverage['conflicting_duration_steps'][:20]}")
        result = baseline(observed, int(identity["step_id"]))
        expected_status = config.get("expected_step_status")
        if result["status"] in {"insufficient_baseline", "excluded_stage", "missing_telemetry"}:
            raise ValueError(f"target Step cannot be compared: {result['status']}")
        if expected_status and result["status"] != expected_status:
            raise ValueError(f"target Step status {result['status']}, expected {expected_status}")
        return observed, {"step_status": result["status"], "healthy_samples": result["healthy_samples"]}

    if target:
        check("topology", check_topology)
    else:
        pending("topology", "target Step required")
    window = check("step_join", join_window) if target and durations else None
    if "step_join" not in checks:
        pending("step_join", "requires scoped metrics and events")

    def check_ranks():
        timestamps = {}
        for row in es_steps[0]:
            if row["kind"] == "step":
                millis = round(timestamp(row["@timestamp"]).timestamp() * 1000)
                if millis in durations:
                    timestamps[int(row["step_id"])] = millis
        comparable = [row for row in window["healthy"] if all(row[key] == target[key]
                      for key in ("stage", "tokens", "config"))]
        recent = sorted(int(row["step_id"]) for row in window["steps"]
                        if row["duration_ms"] is not None and all(row[key] == target[key]
                        for key in ("stage", "tokens", "config")))[-3:]
        if len(recent) < 2:
            raise ValueError("need at least two comparable non-baseline Steps to check rank telemetry")
        result = screen_ranks(target["rank_layout"], target["expected_ranks"], comparable,
                              recent, timestamps, rank_series())
        if result["status"] == "insufficient_coverage":
            raise ValueError(f"only {result['comparable_ranks']}/{result['expected_ranks']} ranks comparable; "
                             f"{result['ranks_with_samples']} ranks have enough samples before cohort checks")
        candidates = {row["rank"] for row in result["shortlist"]}
        if "expected_rank_candidates" in config and candidates != expected_candidates:
            raise ValueError(f"screening candidates {sorted(candidates)}, expected {sorted(expected_candidates)}")
        return result, {
            **{key: result[key] for key in ("expected_ranks", "comparable_ranks", "baseline_steps")},
            "screening_status": result["status"], "candidates": sorted(candidates),
        }

    if check_rank_progress and window:
        check("rank_progress", check_ranks)
    else:
        pending("rank_progress", "rank check disabled or Step join unavailable")

    def check_profile():
        profile = config["profile"]
        mount_root = Path(profile["mount_root"]).resolve(strict=True)
        requested = Path(profile["batch"])
        if requested.is_absolute() or ".." in requested.parts:
            raise ValueError("Profile batch must be relative to mount_root")
        batch = (mount_root / requested).resolve(strict=True)
        if not batch.is_relative_to(mount_root) or not batch.is_dir():
            raise ValueError("Profile batch is outside the mounted directory")
        registered, encoded = read_batch(batch, Path(profile["registry_root"]), identity["namespace"])
        if registered != identity:
            raise ValueError("Profile identity differs from target Step")
        summary = json.loads(encoded)
        expected = rank_set(profile["expected_ranks"])
        coverage = summary["coverage"]
        declared = rank_set(coverage["expected_ranks"])
        if expected != declared or expected != set(coverage["observed_ranks"]):
            raise ValueError("Profile observed ranks, manifest expected_ranks and acceptance inventory differ")
        if target and not expected.issubset(target["expected_ranks"]):
            raise ValueError("Profile expected ranks are outside the target Step roster")
        for row in summary["ranks"]:
            if row["step_duration_ns"] <= 0:
                raise ValueError(f"invalid Profile time range for rank {row['rank']}")
        return None, {"observed_ranks": len(expected), "clock_alignment": "unverified"}

    if config.get("profile"):
        check("profile", check_profile)
    else:
        pending("profile", "shared directory and completed Profile batch not supplied")

    def check_network():
        network = config["network"]
        rank = network["rank"]
        if type(rank) is not int or rank < 0 or rank not in bindings:
            raise ValueError("network probe rank has no verified target-time binding")
        item = bindings[rank]["binding"]
        if not item.get("switch_uid") or not evidence_link(item):
            raise ValueError("network rank needs a verified physical link to the exact switch UID and port")
        mode = network["mode"]
        age = network.get("max_age_seconds", 15)
        if type(age) is not int or not 1 <= age <= 600:
            raise ValueError("network max_age_seconds must be between 1 and 600")
        if mode == "prometheus":
            metric = name(network["metric"], METRIC)
            tags = {"cluster_id": identity["cluster_id"], "switch_uid": item["switch_uid"], "port": item["port"]}
            rows = fetch_series(prom, f"{metric}{{{scope_labels(tags)}}}", tags, incident,
                                lookback=timedelta(seconds=age))
            count = sum(math.isfinite(float(value)) for row in rows for _, value in row["values"])
        elif mode == "elasticsearch":
            if age != 15:
                raise ValueError("normalized device logs use the runtime's fixed 15-second lookback")
            events = fetch_device_events(es, name(network["device_index"], INDEX), scope, incident, [item])
            count = sum(row.get("switch_uid") == item["switch_uid"] and row.get("port") == item["port"]
                        for row in events)
        else:
            raise ValueError("network.mode must be prometheus or elasticsearch")
        if not count:
            raise ValueError("no incident-window samples matched the bound switch and port")
        return None, {"samples": count, "mode": mode, "physical_links": len(item["physical_links"])}

    if config.get("network") and incident:
        check("network", check_network)
    else:
        pending("network", "network source or incident time not yet confirmed")

    def check_resource(probe):
        rank = probe["rank"]
        if type(rank) is not int or rank < 0 or rank not in bindings:
            raise ValueError("probe rank has no verified target-time binding")
        item = bindings[rank]["binding"]
        if "device_index" in probe:
            if not item.get("node_uid"):
                raise ValueError("device log probe requires a node_uid binding")
            events = fetch_device_events(es, name(probe["device_index"], INDEX), scope, incident, [item])
            count = sum(row.get("node_uid") == item["node_uid"] and
                        row.get("physical_npu") == item["physical_npu"] for row in events)
        else:
            metric = name(probe["metric"], METRIC)
            tags = dict(scope) if probe.get("include_job_scope", False) else {"cluster_id": identity["cluster_id"]}
            base_labels = len(tags)
            for label, field in probe["binding_labels"].items():
                name(label, METRIC)
                if label in tags or not isinstance(item.get(field), str) or not item[field]:
                    raise ValueError(f"invalid or missing probe binding for {label}")
                tags[label] = item[field]
            if len(tags) == base_labels:
                raise ValueError("metric probe must bind at least one resource label")
            age = probe.get("max_age_seconds", 15)
            if type(age) is not int or not 1 <= age <= 600:
                raise ValueError("resource max_age_seconds must be between 1 and 600")
            rows = fetch_series(prom, f"{metric}{{{scope_labels(tags)}}}", tags, incident,
                                lookback=timedelta(seconds=age))
            count = sum(math.isfinite(float(value)) for row in rows for _, value in row["values"])
        if not count:
            raise ValueError("no incident-window evidence matched the resource binding")
        return None, {"rank": rank, "samples": count}

    probes = config.get("resource_probes", {})
    for key, probe in probes.items():
        check(f"resource/{key}", lambda: check_resource(probe))

    def check_tool():
        url = endpoint(config["tools_url"]) + "/tools/analyze_fault_window"
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["SRE_TOOLS_TOKEN"]}
        request = Request(url, data=json.dumps(dict(identity, event_time=end.isoformat())).encode(), headers=headers)
        with urlopen(request, timeout=25) as response:
            report = json.load(response)
        if report["status"] != "available" or report["report"]["identity"] != identity:
            raise ValueError(f"tool result unavailable or mismatched: {report['status']}")
        actual = report["report"]
        if expected := config.get("expected_step_status"):
            if actual["baseline"]["status"] != expected:
                raise ValueError(f"deployed tool Step status differs from {expected}")
        if expected := config.get("expected_diagnosis_status"):
            if actual["diagnosis"]["status"] != expected:
                raise ValueError(f"deployed tool diagnosis status differs from {expected}")
        return None, {"diagnosis_status": actual["diagnosis"]["status"]}

    if config.get("tools_url"):
        check("tools", check_tool)
    else:
        pending("tools", "deployed tool URL not supplied")
    def check_diagnosis():
        report = analyze_window(window)["diagnosis"]
        target_step = next(row for row in window["steps"] if row["step_id"] == identity["step_id"])
        if window_status := config.get("expected_diagnosis_status"):
            if report["status"] != window_status:
                raise ValueError(f"diagnosis status {report['status']}, expected {window_status}")
        if report.get("rank_screening", {}).get("phase_detail") in {"backend_unavailable", "invalid_evidence"}:
            raise ValueError("targeted rank phase detail query failed")
        for field in ("rank_phases", "collectives"):
            if field in config.get("required_step_evidence", []) and not target_step[field]:
                raise ValueError(f"target Step does not supply {field}")
        if config.get("require_verified_collective_path") and not any(
            candidate.get("path_association") == "collective_matched" and candidate.get("verified_shared_paths")
            for candidate in report.get("candidates", [])
        ):
            raise ValueError("no communication candidate has a verified path for the observed collective")
        return None, {"diagnosis_status": report["status"], "phase_events": len(target_step["rank_phases"]),
                      "collective_events": len(target_step["collectives"])}

    if window:
        check("diagnosis", check_diagnosis)
    else:
        pending("diagnosis", "Step join unavailable")

    required = {"prometheus", "elasticsearch", "step_join", "topology", "diagnosis"}
    if config.get("require_profile", False):
        required.add("profile")
    required.update(f"resource/{key}" for key in probes)
    if check_rank_progress:
        required.add("rank_progress")
    if config.get("require_network", True):
        required.add("network")
    if config.get("require_tools", True):
        required.add("tools")
    failed = any(row["status"] == "fail" for row in checks.values())
    incomplete = any(checks[key]["status"] != "pass" for key in required)
    return {"status": "fail" if failed else "incomplete" if incomplete else "pass",
            "identity": identity, "event_time": end.isoformat(), "required": sorted(required), "checks": checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = verify(json.loads(args.config.read_text()))
    except ERRORS as error:
        result = {"status": "fail", "configuration_error": str(error)}
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered)
    print(rendered, end="")
    return {"pass": 0, "fail": 1, "incomplete": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
