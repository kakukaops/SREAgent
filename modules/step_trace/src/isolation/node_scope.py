"""Summarize observed candidates by incident node. Never authorizes an eviction."""
from collections import Counter, defaultdict

from modules.topology.src.training_topology import timestamp

ASSET_FIELDS = ("node_uid", "node", "pod_uid", "physical_npu")
BINDING_LIMIT = 32


def different_nodes_first(ranks, topology):
    """Keep priority order within each pass. Missing UID cannot consume a known node's first slot."""
    first, rest, seen = [], [], set()
    for rank in ranks:
        uid = topology.get(str(rank), {}).get("node_uid")
        if uid and uid not in seen:
            seen.add(uid)
            first.append(rank)
        else:
            rest.append(rank)
    return first + rest


def phase_support(window, first, target, topology, regressions):
    """Only count the same local phase, on the same placement, inside this slow streak."""
    support = defaultdict(set)
    unverified = defaultdict(set)
    wanted = {(row["rank"], row["phase"]) for row in regressions}
    for step in window["steps"]:
        sid = int(step["step_id"])
        if not first <= sid <= target:
            continue
        rows = step.get("rank_phases", [])
        counts = Counter((row["rank"], row["phase"]) for row in rows)
        observed = timestamp(step["event_time"]) if step.get("event_time") else None
        for row in rows:
            key = row["rank"], row["phase"]
            if key not in wanted or counts[key] != 1 or row.get("comparable") is not True:
                continue
            asset = topology.get(str(row["rank"]), {})
            if not all(asset.get(k) and row.get(k) == asset[k] for k in ASSET_FIELDS):
                continue
            if window["source"] == "customer_observed" and (not observed or not asset.get("valid_from")):
                continue
            if observed and ((asset.get("valid_from") and observed < timestamp(asset["valid_from"]))
                             or (asset.get("valid_to") and observed >= timestamp(asset["valid_to"]))):
                continue
            actual, healthy = row.get("duration_ms"), row.get("healthy_ms")
            if (type(actual) in (int, float) and type(healthy) in (int, float)
                    and 0 < healthy * 1.10 < actual < float("inf")):
                # Absence of a collective record cannot certify a local interval.
                if row.get("wait_excluded") is True:
                    support[key].add(sid)
                else:
                    unverified[key].add(sid)
    return support, unverified


def node_scope(window, first, step, diagnosis):
    topology = window.get("topology", {})
    target = int(step["step_id"])
    screening = diagnosis.get("rank_screening", {})
    common = screening.get("common_shifts", [])
    common_ranks = set(step.get("common_shift_ranks", []))
    waiting, shared, groups, uncertain = set(), set(), set(), set()
    unknown_members = False
    for op, raw in zip(diagnosis["collectives"], step.get("collectives", [])):
        if op["status"] == "insufficient_evidence":
            if raw.get("members"):
                uncertain.update(raw["members"])
            else:
                unknown_members = True
        waiting.update(op.get("potentially_waiting_ranks", []))
        if op["status"] == "communication_slow":
            shared.update(op["affected_ranks"])
            groups.add(op["group_id"])

    propagation_risk = waiting | shared
    support, unverified = phase_support(window, int(first), target, topology,
                                       diagnosis["rank_phase_regressions"])
    by_uid, names, uids = defaultdict(list), defaultdict(set), defaultdict(set)
    unresolved = []
    for candidate in diagnosis["candidates"]:
        if "rank" not in candidate:
            continue
        rank = candidate["rank"]
        uid, name = candidate.get("node_uid"), candidate.get("node")
        if not all(isinstance(v, str) and v.strip() for v in (uid, name)):
            unresolved.append(rank)
            continue
        names[uid].add(name)
        uids[name].add(uid)
        by_uid[uid].append(candidate)

    # Local degradation remains observable even when another branch finishes later.
    nodes = []
    for uid, rows in sorted(by_uid.items()):
        reasons, qualified = set(), []
        rank_gaps = []
        if len(names[uid]) != 1 or any(len(uids[name]) != 1 for name in names[uid]):
            reasons.add("binding_conflict")
        for candidate in sorted(rows, key=lambda row: row["rank"]):
            rank = candidate["rank"]
            evidence = candidate["resource_evidence"]
            if evidence["confidence"] == "conflicting_evidence":
                reasons.add("conflicting_evidence")
            if unknown_members or rank in uncertain:
                rank_gaps.append(dict(rank=rank, reason="unverified_collective"))
                continue
            if rank in common_ranks:
                rank_gaps.append(dict(rank=rank, reason="common_shift"))
                continue
            if evidence["confidence"] != "corroborated":
                continue
            for signal in evidence["signals"]:
                phase, asset = signal["phase"], signal["asset"]
                hits = support[rank, phase]
                if (signal["relation"] != "supports"
                        or asset.get("node") != candidate["node"]
                        or (phase == "compute" and asset.get("device") != candidate["physical_npu"])):
                    continue
                if target not in hits or len(hits) < 2:
                    if unverified[rank, phase]:
                        rank_gaps.append(dict(rank=rank, phase=phase, reason="wait_not_excluded",
                                              steps=sorted(unverified[rank, phase])))
                    continue
                qualified.append(dict(rank=rank, phase=phase, supporting_steps=sorted(hits),
                                      metric=signal["metric"], wait_excluded=True))
                break
        # A rank-local gap cannot invalidate independent support on another card.
        # Binding and resource conflicts above still block the whole node.
        if not qualified:
            reasons.update(gap["reason"] for gap in rank_gaps)
            if any(row["rank"] in propagation_risk for row in rows):
                reasons.add("possible_propagation")
            reasons.add("missing_repeated_corroborated_phase")
        nodes.append(dict(node_uid=uid, node=next(iter(names[uid])) if len(names[uid]) == 1 else None,
                          ranks=sorted(row["rank"] for row in rows), support=qualified,
                          status="investigate" if reasons else "review", reasons=sorted(reasons)))

        if rank_gaps:
            nodes[-1]["rank_gaps"] = rank_gaps

    reviewed = [node["node_uid"] for node in nodes if node["status"] == "review"]
    coverage = {key: screening[key] for key in ("candidate_count", "comparable_ranks", "expected_ranks",
                                                "fully_compared_ranks", "detail_ranks", "detail_unqueried", "detail_missing",
                                                "incomplete_group_count", "incomplete_groups") if key in screening}
    coverage.update(screen_status=screening.get("status", "not_run"),
                    screen_omitted=screening.get("screen_omitted", 0),
                    resource_omitted=step.get("resource_omitted", 0), telemetry_gaps=step.get("telemetry_gaps", []))
    partial = (unresolved or coverage["screen_omitted"] or coverage["resource_omitted"]
               or coverage["telemetry_gaps"] or len(reviewed) < len(nodes) or screening.get("status") in
               {"insufficient_coverage", "backend_unavailable", "invalid_evidence"}
               or screening.get("comparable_ranks", 0) < screening.get("expected_ranks", 0)
               or screening.get("phase_detail") in {"backend_unavailable", "invalid_evidence"}
               or any(op["status"] == "insufficient_evidence" for op in diagnosis["collectives"]))
    if partial or (reviewed and (groups or common)):
        status = "partial"
    elif reviewed:
        status = "review"
    elif groups or common:
        status = "shared_domain"
    else:
        status = "undetermined"
    return dict(status=status, nodes=nodes, review_node_uids=reviewed, unresolved_ranks=sorted(unresolved),
                waiting_ranks=sorted(waiting), shared_groups=sorted(groups), common_shifts=common,
                coverage=coverage, eviction_authorized=False)
