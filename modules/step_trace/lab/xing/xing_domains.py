"""Compare local phase regressions across sampled devices, hosts and SuperPoDs."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from . import xing_workload
from .xing_physical import PHASES, binding_covers, inspect, review_endpoints
from .xing_topology import build
from .xing_window import IDENTITY, WORK, number, require

SCOPE = tuple(k for k in IDENTITY if k != "group_id")
DEFAULTS = dict(min_devices=2, min_hosts=2, min_superpods=2, min_steps=2)


def policy_for(config):
    options = config.get("domains", {})
    require(not set(options) - DEFAULTS.keys(), "unknown domain threshold")
    policy = DEFAULTS | options
    require(all(type(v) is int and v >= 2 for v in policy.values()), "domain thresholds")
    return policy


def local_state(rows, baseline, field, floor, factor):
    # Use each rank's own baseline. Never count a waiting consumer as a slow device.
    limits = {}
    shifts = []
    for metric in (field, "progress_ms", "upstream_wait_ms"):
        values = [p.get(metric) for p in rows]
        if not all(map(number, values)):
            return "missing_phase", []
        ref = median(values[:baseline])
        mad = median(abs(x - ref) for x in values[:baseline])
        limits[metric] = max(floor, factor * 1.4826 * mad)
        shifts.append([x - ref for x in values[baseline:]])
    if max(shifts[2]) >= floor:
        return "upstream_wait", []
    if all(x >= limits[field] and y >= limits["progress_ms"] for x, y in zip(*shifts[:2])):
        return "affected", shifts[0]
    if max(shifts[0]) < floor and max(shifts[1]) < floor:
        return "control", shifts[0]
    return "inconsistent", shifts[0]


def classify(hosts):
    pods = Counter(h["superpod"] for h in hosts)
    affected = [h for h in hosts if h["affected"]]
    if not affected:
        return "no_repeated_shift"
    if sum(h["affected"] for h in affected) == 1:
        return "device_pattern"
    if any(h["affected"] != h["devices"] for h in affected):
        return "mixed"
    if len(affected) == 1:
        return "host_pattern"
    if len(affected) == len(hosts):
        return "shared_across_sample"
    if len({h["superpod"] for h in affected}) == 1 and len(affected) == pods[affected[0]["superpod"]]:
        return "superpod_pattern"
    return "mixed"


def compare(config, batch, telemetry):
    result = inspect(config, batch, telemetry)
    views = build(config)["views"]
    policy = policy_for(config)
    result["domain_policy"] = policy
    result["domains"], _ = domain_reports(config, batch, views, result["skipped"], policy)
    if "workload" in config:
        options = xing_workload.policy_for(config)
        reports, endpoints = domain_reports(config, batch, views, result["skipped"], policy, options)
        physical = review_endpoints(config, batch, telemetry, endpoints, match_tokens=True)
        result["workload"] = dict(policy=options, domains=reports, physical_review=physical,
                                  ep_distribution=xing_workload.ep_distribution(batch["windows"], views))
    return result


def domain_reports(config, batch, views, skipped, policy, options=None):
    endpoints = defaultdict(set)
    floor = config.get("screening", {}).get("min_ms", 5)
    factor = config.get("screening", {}).get("mad_factor", 6)
    rejected = {(s["axis"], tuple(s["scope"][k] for k in IDENTITY)) for s in skipped
                if s["reasons"] != ["insufficient_peer_groups"] and not (
                    options and all(isinstance(r, list) and r[-1] == "work_changed"
                                    for r in s["reasons"]))}
    # Logical outlier selection would discard common-mode shifts. Retain all complete windows.
    cohorts = defaultdict(list)
    for w in batch["windows"]:
        scope = tuple(w["scope"][k] for k in SCOPE)
        steps = tuple((s["kind"], s["step_id"]) for s in w["steps"])
        cohorts[w["axis"], scope, steps].append(w)

    reports = []
    for (axis, scope, steps), windows in cohorts.items():
        incident = [i for kind, i in steps if kind == "incident"]
        baseline = len(steps) - len(incident)
        members, invalid = [], {}
        for w in windows:
            gid = w["scope"]["group_id"]
            if (axis, tuple(w["scope"][k] for k in IDENTITY)) in rejected or baseline < 5 or len(incident) < 2:
                invalid[gid] = "incomplete_or_changed_work"
                continue
            stamps = [s["timestamp_ms"] for s in w["steps"]]
            by_rank = defaultdict(list)
            for s in w["steps"]:
                for row in s["rows"]:
                    by_rank[row["rank"]].append(row)
            for rank, rows in by_rank.items():
                binding = config["bindings"].get(str(rank))
                if not binding_covers(binding, w["nodes"][str(rank)], stamps):
                    invalid[gid] = "invalid_binding"
                    if not options:
                        continue
                    binding = None
                members.append((w, rank, binding, rows))
        fields = [f for f in PHASES if any(f in p for *_, rows in members for p in rows)]
        if options:
            fields = ["compute_ms"]
        for field in fields or ["compute_ms"]:
            analyses = []
            excluded = Counter(invalid.values())
            host_rows = defaultdict(list)
            names = {}
            devices, node_pods, node_ids, work = set(), {}, {}, set()
            for w, rank, b, rows in members:
                gid = w["scope"]["group_id"]
                if options:
                    work.add(tuple(rows[0][k] for k in xing_workload.CONTEXT))
                    state, shifts, points = xing_workload.evaluate(w, rows, baseline, options, floor, factor)
                    reason = xing_workload.interpretation(state, points)
                    analyses.append(dict(window=w["id"], rank=rank, interpretation=reason, points=points))
                    if b is None:
                        continue
                uid, pod, npu = (b.get(k) for k in ("node_uid", "superpod", "physical_npu"))
                if not all(isinstance(x, str) and x.strip() and x not in ("unknown", "missing")
                           for x in (uid, pod, npu)):
                    excluded["missing_location"] += 1
                    continue
                if ((uid, npu) in devices or node_pods.setdefault(uid, pod) != pod or
                        node_ids.setdefault(b["node"], uid) != uid or names.setdefault(uid, b["node"]) != b["node"]):
                    excluded["ambiguous_location"] += 1
                    continue
                devices.add((uid, npu))
                if options:
                    if state == "affected" and len(incident) >= policy["min_steps"]:
                        endpoints[w["id"], rank, field, views[axis]["source"]].update(incident)
                else:
                    work.add(tuple(rows[0][k] for k in WORK))
                    state, shifts = local_state(rows, baseline, field, floor, factor)
                if state not in ("affected", "control"):
                    excluded[state] += 1
                    continue
                host_rows[uid].append((gid, rank, npu, state, shifts))
            if len(work) > 1:
                excluded["different_workloads"] += 1
            if len(incident) < policy["min_steps"]:
                excluded["short_incident"] += 1
            # Avoid a categorical split when peers straddle a threshold by a small margin.
            controls = [x[4] for rows in host_rows.values() for x in rows if x[3] == "control"]
            regressions = [x[4] for rows in host_rows.values() for x in rows if x[3] == "affected"]
            if controls and regressions:
                if any(min(a) - max(b) < floor for a, b in zip(zip(*regressions), zip(*controls))):
                    excluded["weak_separation"] += 1
            hosts, hits = [], []
            for uid, records in sorted(host_rows.items()):
                affected = [r for r in records if r[3] == "affected"]
                hosts.append(dict(node_uid=uid, superpod=node_pods[uid], devices=len(records),
                                  control_ranks=[r[1] for r in records if r[3] == "control"],
                                  logical_groups=len({r[0] for r in records}), affected=len(affected)))
                hits.extend(dict(rank=r, node_uid=uid, physical_npu=npu, group=gid,
                                 phase_delta_ms=shifts) for gid, r, npu, _, shifts in affected)
            pod_counts = Counter(h["superpod"] for h in hosts)
            if len(pod_counts) < policy["min_superpods"]:
                excluded["too_few_superpods"] += 1
            for count in pod_counts.values():
                if count < policy["min_hosts"]:
                    excluded["too_few_hosts"] += 1
            for h in hosts:
                if h["devices"] < policy["min_devices"]:
                    excluded["too_few_devices"] += 1
                if h["logical_groups"] < 2:
                    excluded["too_few_groups"] += 1
            pattern = "insufficient_controls" if excluded else classify(hosts)
            reports.append(dict(axis=axis, source=views[axis]["source"], phase=field,
                                scope=dict(zip(SCOPE, scope)), incident_steps=incident,
                                pattern=pattern, hosts=hosts,
                                world_size=config["world_size"], sampled=sum(len(w["nodes"]) for w in windows),
                                comparable=sum(h["devices"] for h in hosts), affected=hits,
                                excluded=dict(excluded)))
            if options:
                reports[-1]["rank_analysis"] = analyses
    return reports, endpoints


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="physical review input JSON")
    args = parser.parse_args()
    print(json.dumps(compare(**json.loads(args.input.read_text())), indent=2))
