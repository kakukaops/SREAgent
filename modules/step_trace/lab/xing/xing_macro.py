"""Offline comparison of synchronized Xing windows from distinct collectives."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

from .xing_topology import build
from .xing_window import IDENTITY, analyze, example, number, require


def diagnose(config, batch):
    mesh = build(config)
    require(batch["version"] == mesh["version"], "stale topology")
    policy = {"min_groups": 4, "min_ms": 5, "mad_factor": 6}
    overrides = config.get("screening", {})
    require(not set(overrides) - policy.keys(), "unknown screening option")
    policy.update(overrides)
    floor = policy["min_ms"]
    require(type(policy["min_groups"]) is int and policy["min_groups"] >= 4
            and number(floor) and floor > 0 and number(policy["mad_factor"])
            and policy["mad_factor"] > 0, "invalid screening policy")
    cohorts = defaultdict(dict)
    hosts = {}
    skipped, groups = [], []
    identity = None
    for win in batch["windows"]:
        s = win["scope"]
        axis, gid = win["axis"], s["group_id"]
        view = mesh["views"].get(axis)
        require(view and gid in view["members"], "unknown group")
        members = view["members"][gid]
        require(len(members) > 1 and set(win["nodes"]) == set(map(str, members)), "membership")
        for rank, host in win["nodes"].items():
            require(hosts.setdefault(rank, host) == host, "inconsistent node")
        run = tuple(s[k] for k in IDENTITY[:4] + ("generation", "config"))
        require(identity is None or run == identity, "mixed runs")
        identity = run
        check = analyze(win)
        base, current = {}, {}
        for step in win["steps"]:
            target = base if step["kind"] == "healthy" else current
            target[step["step_id"]] = {r["rank"]: r for r in step["rows"]}
        if check["excluded"] or len(base) < 5 or len(current) < 2:
            skipped.append(dict(axis=axis, scope=s, reasons=check["excluded"] or ["short_window"]))
            continue
        key = (axis, tuple(s[k] for k in IDENTITY if k != "group_id"), tuple(base), tuple(current))
        require(gid not in cohorts[key], "duplicate group")
        cohorts[key][gid] = (s, base, current)

    hits = defaultdict(lambda: defaultdict(dict))
    common = []
    for (axis, *_), cohort in cohorts.items():
        if len(cohort) < policy["min_groups"]:
            skipped.extend(dict(axis=axis, scope=s, reasons=["insufficient_peer_groups"])
                           for s, _, _ in cohort.values())
            continue
        deltas = {}
        for gid, (_, base, current) in cohort.items():
            ref = {r: median(rows[r]["progress_ms"] for rows in base.values())
                   for r in next(iter(current.values()))}
            deltas[gid] = {i: {r: row["progress_ms"] - ref[r] for r, row in rows.items()}
                           for i, rows in current.items()}
        first_scope, _, steps = next(iter(cohort.values()))
        limits = {}
        for i in steps:
            maxima = [max(d[i].values()) for d in deltas.values()]
            center = median(maxima)
            limits[i] = max(0, center) + max(floor, policy["mad_factor"] * 1.4826 * median(abs(x-center) for x in maxima))
            if center >= floor:
                common.append(dict(axis=axis, scope={k:v for k,v in first_scope.items()
                                                     if k != "group_id"}, step=i, median_peak_ms=center))
        for gid, (scope, base, current) in cohort.items():
            peaks = {i:max(d.values()) for i,d in deltas[gid].items()
                     if max(d.values()) >= limits[i]}
            if len(peaks) < 2:
                continue
            group = dict(axis=axis, scope=scope, source=mesh["views"][axis]["source"],
                         compared_groups=len(cohort), peaks_ms=peaks, limits_ms=limits)
            groups.append(group)
            winners = defaultdict(list)
            for i in peaks:
                d = deltas[gid][i]
                r = max(d, key=d.get)
                if d[r] - max(x for k,x in d.items() if k != r) < floor:
                    continue
                winners[r].append(i)
            for r, i in ((rank, step) for rank, ids in winners.items() if len(ids) >= 2 for step in ids):
                d = deltas[gid][i]
                phases = {}
                for field in ("compute_ms", "upstream_wait_ms", "data_block_ms", "comm_ms"):
                    vals = [rows[r].get(field) for rows in base.values()]
                    val = current[i][r].get(field)
                    if number(val) and all(map(number, vals)):
                        phases[field] = val - median(vals)
                hint = ("trace_upstream" if phases.get("upstream_wait_ms", 0) >= floor else
                        "dependency_unknown" if "upstream_wait_ms" not in phases else
                        "review_compute" if phases.get("compute_ms", 0) >= floor else "review_progress")
                hits[r][i].setdefault(axis, []).append(dict(group_index=len(groups)-1,
                                                              delta_ms=d[r], phases=phases, hint=hint))
    candidates = []
    for r, steps in hits.items():
        repeated = {a for axes in steps.values() for a in axes
                    if sum(a in other for other in steps.values()) >= 2}
        if repeated:
            overlap = sum(len(repeated.intersection(axes)) >= 2 for axes in steps.values())
            candidates.append(dict(rank=r, node=hosts[str(r)], overlap_steps=overlap,
                                   repeated_axes=sorted(repeated), evidence=steps))
    candidates.sort(key=lambda x: (-x["overlap_steps"], -len(x["repeated_axes"]), x["rank"]))
    return dict(version=batch["version"], screening=policy, compared_windows=len(batch["windows"])-len(skipped),
                skipped=skipped, common_shift=common, groups=groups, candidates=candidates)


def demo(config):
    mesh = build(config)
    windows = []
    for axis in ("tp", "shard", "replica", "cp"):
        view = mesh["views"][axis]["members"]
        target = mesh["ranks"][10]["groups"][axis]
        for gid in [target] + [k for k in view if k != target][:3]:
            w = example()
            w["axis"] = axis
            w["scope"].update(group_id=gid, role=axis, operation={
                "tp":"AllReduce", "shard":"AllGather", "replica":"AllReduce", "cp":"AllToAll"
            }[axis])
            w["nodes"] = {str(r):f"demo-{r//8}" for r in view[gid]}
            for step in w["steps"]:
                step["rows"] = [dict(rank=r, valid_tokens=1024, seq_bucket="1k", expert_tokens=128,
                                     muon_owner="na", dsa_bucket="na", recompute="off",
                                     progress_ms=100+extra, compute_ms=70+extra, upstream_wait_ms=0)
                                for r in view[gid]
                                for extra in [20 if r == 10 and step["kind"] == "incident" else 0]]
            windows.append(w)
    return dict(version=config["version"], windows=windows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if not args.example and not args.batch:
        parser.error("supply a batch or --example")
    print(json.dumps(demo(config) if args.example else diagnose(config, json.loads(args.batch.read_text())),
                     indent=2))
