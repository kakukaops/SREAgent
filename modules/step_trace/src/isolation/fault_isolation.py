"""Deterministic, read-only training performance triage for registered windows."""
import argparse
import json
from itertools import combinations
from pathlib import Path

from modules.step_trace.src.detection.baseline import baseline, bucket, number, prior_healthy, step_key

from modules.common.training_identity import IDENTITY, MAX_BYTES, profile_identity
from modules.step_trace.src.isolation.node_scope import node_scope
from modules.step_trace.src.evidence.resource_evidence import candidate_evidence

MODEL = "fault-isolation-v0"
PHASES = {"compute", "data", "host"}


def collective_evidence(sample):
    """Use producer-verified operation identity and comparable clock bounds."""
    members = sample.get("members")
    if members is None:
        return {"status": "insufficient_evidence", "missing": "collective member inventory"}
    if len(members) < 2 or len(set(members)) != len(members) or any(type(rank) is not int or rank < 0 for rank in members):
        raise ValueError("invalid collective members")
    arrival = sample.get("ready_ms") or {}
    if not sample.get("group_id") or not sample.get("sequence_id") or set(arrival) != {str(rank) for rank in members}:
        return {"status": "insufficient_evidence", "missing": "matched group, sequence and full member arrivals"}
    if sample.get("clock_error_ms") is None or not sample.get("clock_alignment_ref"):
        return {"status": "insufficient_evidence", "missing": "cross-rank clock alignment"}
    times = {rank: number(arrival[str(rank)]) for rank in members}
    uncertainty = 2 * number(sample["clock_error_ms"])
    if sample.get("healthy_arrival_skew_ms") is None:
        return {"status": "insufficient_evidence", "missing": "healthy collective arrival baseline"}
    arrival_limit = number(sample["healthy_arrival_skew_ms"])
    last_ready = max(times.values())
    skew = last_ready - min(times.values())
    ref = {"group_id": sample["group_id"], "sequence_id": sample["sequence_id"], "arrival_skew_ms": skew}
    if (sample.get("transfer_ms") is None or sample.get("healthy_transfer_ms") is None
            or sample.get("same_operation_and_bytes") is not True):
        return dict(ref, status="insufficient_evidence", missing="comparable transfer measurement")
    transfer = number(sample["transfer_ms"], positive=True)
    normal = number(sample["healthy_transfer_ms"], positive=True)
    if skew - uncertainty > arrival_limit and transfer <= 1.10 * normal:
        latest = [rank for rank, ready in times.items() if last_ready - ready <= uncertainty]
        return dict(ref, status="late_arrival", candidate_ranks=latest,
                    potentially_waiting_ranks=sorted(set(members) - set(latest)))
    if skew + uncertainty <= arrival_limit:
        if transfer <= 1.10 * normal:
            # This operation provides no evidence of propagation or transfer slowdown.
            return dict(ref, status="within_baseline")
        result = dict(ref, status="communication_slow", affected_ranks=members)
        paths, reference = sample.get("verified_paths"), sample.get("path_evidence_ref")
        if isinstance(reference, str) and reference and isinstance(paths, list) and all(
                isinstance(path, str) and path for path in paths):
            result.update(verified_paths=paths, path_evidence_ref=reference)
        if sample.get("transport") in {"roce", "hccs"}:
            result["transport"] = sample["transport"]
        return result
    return dict(ref, status="insufficient_evidence", missing="distinct delay beyond clock uncertainty")


def estimate_graph(graph, observed_ms, candidates, phases=()):
    if not graph or graph.get("verified_dependencies") is not True:
        return "unavailable", None
    activities = graph["activities"]
    if not 0 < len(activities) <= 512:
        raise ValueError("invalid execution graph size")
    resources = set()
    for candidate in candidates:
        for key in ("node", "physical_npu"):
            if candidate.get(key):
                resources.add(f"{key}:{candidate[key]}")
        resources.update(f"path:{path}" for path in candidate.get("verified_shared_paths", []))
    linked = {activity.get("resource") for activity in activities if activity.get("healthy_ms") is not None}
    shortlisted = sorted(resources & linked)[:8]

    def latency(restored, finish):
        for activity in activities:
            name = activity["id"]
            if name in finish or any(parent not in finish for parent in activity["after"]):
                raise ValueError("execution graph must be in dependency order with unique IDs")
            measured = number(activity["duration_ms"])
            if activity.get("resource") in restored and activity.get("healthy_ms") is not None:
                measured = min(measured, number(activity["healthy_ms"]))
            finish[name] = measured + max((finish[parent] for parent in activity["after"]), default=0)
        return max(finish.values())

    finish = {}
    model_ms = latency((), finish)
    residual = abs(model_ms - observed_ms)
    if residual > .10 * observed_ms:
        return "unreliable_model_fit", None
    scenarios = []
    for size in (1, 2):
        for restored in combinations(shortlisted, size):
            saved = max(0, model_ms - latency(restored, {}))
            if saved > 0:
                scenarios.append({"resources": restored, "model_saved_ms": saved})
    scenarios.sort(key=lambda item: (-item["model_saved_ms"], len(item["resources"]), item["resources"]))
    estimate = {"model_step_ms": model_ms, "fit_error_ms": residual, "scenarios": scenarios[:10]}
    # Walk all tied longest paths. Zero benefit from restoring one resource
    # alone does not imply masking when two branches finish together.
    if residual <= .001:
        critical = {name for name, end in finish.items() if model_ms - end <= .001}
        for activity in reversed(activities):
            if activity["id"] in critical and activity["after"]:
                last = max(finish[p] for p in activity["after"])
                critical.update(p for p in activity["after"] if last - finish[p] <= .001)
        off_path = set(finish) - critical
        for event in phases:
            if (event["phase"] != "compute" or event.get("comparable") is not True
                    or not event.get("healthy_ms") or event["duration_ms"] <= 1.10 * event["healthy_ms"]):
                continue
            device = event.get("physical_npu")
            matches = [a for a in activities
                       if device and a.get("resource") == f"physical_npu:{device}"
                       and type(a.get("rank")) is int and a["rank"] == event["rank"]
                       and a.get("phase") == event["phase"]]
            if (len(matches) == 1 and matches[0]["id"] in off_path
                    and matches[0]["duration_ms"] == event["duration_ms"]
                    and matches[0].get("healthy_ms") == event.get("healthy_ms")):
                estimate.setdefault("masked_compute_ranks", []).append(event["rank"])
    return "modeled", estimate


def isolate(step, topology, *, require_collective_path=False):
    resource_evidence = step.get("resource_evidence", [])
    phases = []
    for event in step.get("rank_phases", []):
        if event["phase"] not in PHASES or event.get("comparable") is not True or event.get("healthy_ms") is None:
            continue
        extra = number(event["duration_ms"]) - number(event["healthy_ms"], positive=True)
        if extra > .10 * event["healthy_ms"]:
            phases.append({"rank": event["rank"], "phase": event["phase"], "extra_ms": extra})
    phases.sort(key=lambda phase: -phase["extra_ms"])
    operations = [collective_evidence(sample) for sample in step.get("collectives", [])]
    late = {rank for op in operations if op["status"] == "late_arrival" for rank in op["candidate_ranks"]}
    phase_names = {}
    for phase in phases:
        phase_names.setdefault(phase["rank"], set()).add(phase["phase"])
    ranks = late | phase_names.keys()
    candidates = []
    for rank in sorted(ranks):
        binding = topology.get(str(rank), {})
        candidates.append({"rank": rank, "node": binding.get("node"), "physical_npu": binding.get("physical_npu"),
                           "node_uid": binding.get("node_uid"), "pod_uid": binding.get("pod_uid"),
                           "evidence": "late_arrival" if rank in late else "phase_regression",
                           "resource_evidence": candidate_evidence(
                               resource_evidence, phase_names.get(rank, set()),
                               [binding])})
    for op, sample in zip(operations, step.get("collectives", [])):
        if op["status"] == "communication_slow":
            affected = op["affected_ranks"]
            bindings = [topology.get(str(rank), {}) for rank in affected]
            by_rank = {str(rank): binding["physical_links"] for rank, binding in zip(affected, bindings)
                       if binding.get("physical_links")}
            paths = [set(binding.get("verified_paths", [])) for binding in bindings]
            shared = sorted(set.intersection(*paths)) if paths else []
            if require_collective_path:
                shared = sorted(set(shared).intersection(op.get("verified_paths", [])))
            association = None
            if by_rank or "path_links" in sample:
                declared = sample.get("path_links")
                declared = declared if isinstance(declared, dict) and op.get("path_evidence_ref") else {}
                expected = {rank: [link["link_id"] for link in links] for rank, links in by_rank.items()}
                shared = [path for path in shared if path in op.get("verified_paths", [])
                          and len(expected) == len(affected) and declared.get(path) == expected]
                association = "collective_matched" if shared else "physical_adjacency_only" if by_rank else "unavailable"
            verified_ports = [binding for binding, path in zip(bindings, paths)
                              if len(shared) == 1 and path == set(shared)]
            transport = op.get("transport")
            network_evidence = [item for item in resource_evidence
                                if not item.get("transport") or item["transport"] == transport]
            candidate = {"domain": "communication", "group_id": op["group_id"], "verified_shared_paths": shared,
                         "resource_evidence": candidate_evidence(network_evidence, {"communication"}, verified_ports)}
            if association:
                candidate.update(path_association=association, physical_link_rank_count=len(by_rank),
                                 physical_links_by_rank=dict(list(by_rank.items())[:16]))
            candidates.append(candidate)
    order = {"corroborated": 0, "timing_only": 1, "conflicting_evidence": 2}
    candidates.sort(key=lambda candidate: order[candidate["resource_evidence"]["confidence"]])
    graph_status, estimate = estimate_graph(step.get("execution_graph"), step["duration_ms"], candidates, step.get("rank_phases", []))
    return {"status": "candidates" if candidates else "insufficient_evidence", "rank_phase_regressions": phases,
            "collectives": operations, "candidates": candidates,
            "critical_path_attribution": graph_status, "recovery_gain_estimate": estimate}


def recovery(state, baseline_result, diagnosis):
    if baseline_result["status"] != "confirmed" or diagnosis["status"] != "candidates":
        return {"status": "collect_evidence", "executed": False}
    if all(candidate.get("evidence") == "pre_sync_regression" for candidate in diagnosis["candidates"]):
        return {"status": "collect_evidence", "executed": False}
    failures = [key for key in ("checkpoint_valid", "spare_capacity", "compatible_placement", "operator_approved")
                if state.get(key) is not True]
    result = {"status": "manual_review" if failures else "eligible_for_operator_review",
              "missing_gates": failures, "executed": False}
    observed = state.get("verified_recovery_step_ms")
    if observed is not None and state.get("same_workload_verified") is True:
        extra = baseline_result["extra_ms"]
        residual = number(observed, positive=True) - baseline_result["expected_ms"]
        result["observed_recovery_fraction"] = (extra - residual) / extra
        if state.get("observation_source") == "live_fault_cleared":
            result.update(observation_source=state["observation_source"], observation_ref=state["observation_ref"])
    return result


def analyze_window(window):
    identity = profile_identity(window["identity"])
    target = int(identity["step_id"])
    source = window["source"]
    if source not in {"cpu_measured", "synthetic", "customer_observed"}:
        raise ValueError("invalid window provenance")
    first = baseline(window, target)
    report = {"model": MODEL, "identity": identity, "source": source, "baseline": first}
    slow_steps = first.get("diagnostic_steps")
    if not slow_steps:
        return dict(report, diagnosis={"status": "not_started"},
                    recovery={"status": "collect_evidence", "executed": False})
    step = next(row for row in window["steps"] if row["step_id"] == identity["step_id"])
    if source == "customer_observed" and first["status"] == "confirmed":
        onset = next(r for r in window["steps"] if r["step_id"] == first["first_slow_step"])
        cutoff = min(step_key(r["step_id"]) for r in window["steps"])
        history = [r for r in prior_healthy(window, cutoff) if bucket(r) == bucket(step)]
        reference = dict(config=step["config"], tokens=step["tokens"], expected_ms=first["expected_ms"],
                         first_slow_step=first["first_slow_step"], first_slow_at=onset.get("event_time"),
                         healthy_samples=len(history))
        # A token budget alone does not tell us how much useful work was done.
        if all(type(r.get("valid_tokens")) is int and 0 < r["valid_tokens"] <= r["tokens"] for r in history):
            reference["valid_tokens_per_s"] = (1000 * sum(r["valid_tokens"] for r in history)
                                                / sum(r["duration_ms"] for r in history))
        report["recovery_baseline"] = reference
    diagnosis = isolate(step, window.get("topology", {}), require_collective_path=source == "customer_observed")
    if "rank_screening" in step:
        screening = step["rank_screening"]
        diagnosis["rank_screening"] = screening
        known = {candidate.get("rank") for candidate in diagnosis["candidates"]}
        topology = window.get("topology", {})
        for entry in screening.get("shortlist", []) + screening.get("additional_candidates", []):
            rank = entry["rank"]
            if rank in known:
                continue
            binding = topology.get(str(rank), {})
            diagnosis["candidates"].append({
                "rank": rank, "node": binding.get("node"), "physical_npu": binding.get("physical_npu"),
                "node_uid": binding.get("node_uid"), "pod_uid": binding.get("pod_uid"),
                "evidence": "pre_sync_regression", "resource_evidence": {
                    "confidence": "timing_only", "matched_signals": 0, "signals": [],
                },
            })
        if diagnosis["candidates"]:
            diagnosis["status"] = "candidates"
    if step.get("resource_events"):
        diagnosis["resource_events"] = step["resource_events"]
    # Restrict phase support to the same completed slow updates used for screening.
    eligible = set(slow_steps)
    evidence = dict(window, steps=sorted(
        (s for s in window["steps"] if int(s["step_id"]) in eligible),
        key=lambda s: int(s["step_id"])))
    scope = node_scope(evidence, slow_steps[0], step, diagnosis)
    diagnosis["node_scope"] = scope
    earlier = []
    seen = set(scope["review_node_uids"])
    for prior in reversed(evidence["steps"][1:-1]):
        if not prior.get("rank_phases") or not prior.get("resource_evidence"):
            continue
        past = isolate(prior, window.get("topology", {}), require_collective_path=source == "customer_observed")
        history = node_scope(evidence, slow_steps[0], prior, past)
        for node in history["nodes"]:
            if node["status"] == "review" and node["node_uid"] not in seen:
                seen.add(node["node_uid"])
                earlier.append(dict(node_uid=node["node_uid"], node=node["node"],
                                    support=node["support"], last_supported_step=prior["step_id"],
                                    event_time=prior.get("event_time")))
    scope["earlier_nodes"] = earlier
    scope["incident_review_node_uids"] = sorted(seen)
    estimate = diagnosis["recovery_gain_estimate"]
    scenarios = estimate["scenarios"] if estimate else []
    diagnosis["unexplained_extra_ms"] = (
        max(0, first["extra_ms"] - scenarios[0]["model_saved_ms"]) if scenarios else None
    )
    review = recovery(window.get("recovery", {}), first, diagnosis)
    if source == "customer_observed" and diagnosis["node_scope"]["status"] != "review":
        # Legacy checkpoint/placement flags do not prove a node has been localized.
        review = {"status": "collect_evidence", "executed": False}
    return dict(report, diagnosis=diagnosis, recovery=review)


def read_fault_window(root, namespace, args):
    identity = profile_identity(args)
    if identity["namespace"] != namespace:
        raise PermissionError("window namespace is outside tool scope")
    if not root:
        return {"status": "unconfigured"}
    directory = Path(root).resolve()
    try:
        path = directory.joinpath(*(identity[key] for key in IDENTITY[:-1]), identity["step_id"] + ".json").resolve()
        if not path.is_relative_to(directory) or not path.is_file():
            return {"status": "not_found"}
        with path.open("rb") as handle:
            payload = handle.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("window exceeds size limit")
        window = json.loads(payload)
        if window["identity"] != identity:
            raise ValueError("window identity mismatch")
        return {"status": "available", "report": analyze_window(window)}
    except FileNotFoundError:
        return {"status": "not_found"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RuntimeError):
        return {"status": "invalid_artifact"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("window", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(analyze_window(json.loads(args.window.read_text())), indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
        parser.exit(2, f"Invalid replay window: {error}\n")
