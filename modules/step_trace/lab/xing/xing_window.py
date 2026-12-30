"""Offline admission and screening of one Xing4 collective across comparable steps."""
import argparse
import json
import math
from pathlib import Path
from statistics import median

from modules.step_trace.src.screening.rank_screening import screen_ranks

IDENTITY = ("cluster_id", "namespace", "run_id", "attempt_id", "group_id", "generation",
            "role", "operation", "config", "microbatch", "layer", "bucket", "op_seq",
            "dtype", "message_bytes", "anchor")
WORK = ("valid_tokens", "seq_bucket", "expert_tokens", "muon_owner", "dsa_bucket", "recompute")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def analyze(window):
    scope = window["scope"]
    for key in IDENTITY:
        require(isinstance(scope[key], str) and scope[key].strip() or
                type(scope[key]) is int and scope[key] >= 0, key)
    require(isinstance(scope["role"], str) and isinstance(scope["group_id"], str), "group/role")
    require(scope["anchor"] == "device_step_begin", "host or unknown anchor")
    nodes = window["nodes"]
    ranks = sorted(int(r) for r in nodes)
    require(ranks and all(r >= 0 and isinstance(nodes[str(r)], str) and nodes[str(r)].strip()
                          for r in ranks), "rank to node mapping")
    steps = window["steps"]
    times, healthy, incident = {}, [], []
    progress = {r: [] for r in ranks}
    history = {r: set() for r in ranks}
    excluded, evidence = [], {}
    phases = ("data_block_ms", "upstream_wait_ms", "compute_ms", "comm_ms")
    base = {r: {k: [] for k in phases} for r in ranks}
    for step in steps:
        sid, stamp = step["step_id"], step["timestamp_ms"]
        require(type(sid) is int and 0 <= sid < 10**18 and type(stamp) is int and
                stamp > 0 and (not times or sid > last_id and stamp > last_stamp), "step order")
        last_id, last_stamp = sid, stamp
        times[sid] = stamp
        require(step["updates"] == 1 and type(step["updates"]) is int, "interval average")
        if step["kind"] == "healthy":
            require(not incident, "baseline after incident")
            healthy.append({"step_id": str(sid)})
        else:
            require(step["kind"] == "incident", "window kind")
            incident.append(sid)
        rows = step["rows"]
        seen = set()
        ready = {}
        for row in rows:
            r = row["rank"]
            require(type(r) is int and r in progress and r not in seen, "duplicate or foreign rank")
            seen.add(r)
            work = tuple(row.get(k) for k in WORK)
            valid = all((type(v) is int and v >= 0) or (isinstance(v, str) and v.strip()
                        and v not in ("unknown", "missing")) for v in work)
            valid = valid and type(work[0]) is int and work[0] > 0 and (
                type(work[2]) is int or work[2] == "na")
            duration = row.get("progress_ms")
            if not valid or not number(duration) or not duration:
                excluded.append([sid, r, "missing_work_or_progress"])
                continue
            if not incident:
                history[r].add(work)
            if len(history[r]) != 1 or work not in history[r]:
                excluded.append([sid, r, "work_changed"])
                continue
            progress[r].append([stamp / 1000, duration / 1000])
            if not incident:
                for k in phases:
                    if number(row.get(k)):
                        base[r][k].append(row[k])
                continue
            point = {}
            if number(row.get("ready_ms")) and number(row.get("error_ms")):
                ready[r] = row["ready_ms"], row["error_ms"]
            for key in phases:
                if number(row.get(key)):
                    point[key] = row[key]
                    if len(base[r][key]) >= 5:
                        point[key + "_delta"] = round(row[key] - median(base[r][key]), 4)
            if row.get("single_dependency") is True and number(row.get("need_ms")) and number(row.get("release_ms")):
                require(row["release_ms"] >= row["need_ms"], "reversed wait")
                point["dependency_wait_ms"] = row["release_ms"] - row["need_ms"]
            evidence.setdefault(sid, {})[r] = point
        excluded.extend([sid, r, "missing_rank"] for r in sorted(set(ranks)-seen))
        if incident and len(ready) == len(ranks) and len(ranks) > 1:
            latest = max(ready, key=lambda r: ready[r][0])
            value, error = ready[latest]
            if all(value - error > t + e for r, (t, e) in ready.items() if r != latest):
                evidence[sid][latest]["last_ready_verified"] = True
    require(healthy and incident, "both window kinds required")
    group = dict(role=scope["role"], group_id=scope["group_id"])
    series = [{"metric": dict(group, rank=r), "values": vals} for r, vals in progress.items()]
    result = screen_ranks([dict(group, members=ranks)], ranks, healthy, incident, times, series)
    result["scope"] = scope
    result["excluded"] = excluded
    if excluded and result["status"] == "no_localized_regression":
        result["status"] = "partial_comparison"
    for hit in result["shortlist"]:
        r = hit["rank"]
        hit["node"] = nodes[str(r)]
        hit["observations"] = {i: evidence[i][r] for i in hit["supporting_steps"]}
        # These are investigation directions, never a physical fault verdict.
        hit["review"] = [key for key in phases if sum(
            p.get(key + "_delta", 0) >= 5 for p in hit["observations"].values()) >= 2]
        hit["upstream_check_required"] = (
            "upstream_wait_ms" in hit["review"] or
            any("upstream_wait_ms_delta" not in p for p in hit["observations"].values()))
    result["verified_last_ready"] = {sid: [r for r, point in evidence.get(sid, {}).items()
                                           if point.get("last_ready_verified")] for sid in incident}
    result["wait_summary"] = {}
    for sid, points in evidence.items():
        waits = [p["dependency_wait_ms"] for p in points.values() if "dependency_wait_ms" in p]
        if waits:
            result["wait_summary"][sid] = {"count": len(waits), "median_ms": median(waits),
                                          "max_ms": max(waits)}
    return result


def example():
    scope = dict(zip(IDENTITY, ("demo", "train", "xing", "a1", "replica0", 1, "shard0",
                                "AllReduce", "fixture", 2, 9, 3, 15, "bf16", 4096, "device_step_begin")))
    steps = []
    for sid in range(1, 8):
        rows = []
        for r in range(8):
            extra = 20 if sid > 5 and r == 3 else 0
            rows.append(dict(rank=r, valid_tokens=1024, seq_bucket="1k", expert_tokens=128,
                             muon_owner="na", dsa_bucket="na", recompute="off",
                             progress_ms=100+extra, ready_ms=100+extra, error_ms=1,
                             data_block_ms=4+extra, upstream_wait_ms=0, need_ms=105+extra,
                             release_ms=115+(20 if sid > 5 else 0), single_dependency=True))
        steps.append(dict(step_id=sid, timestamp_ms=1700000000000+sid*1000, updates=1,
                          kind="healthy" if sid <= 5 else "incident", rows=rows))
    return dict(scope=scope, nodes={str(r): f"node-{r}" for r in range(8)}, steps=steps)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("window", type=Path, nargs="?")
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    if args.example:
        print(json.dumps(example(), indent=2))
    elif args.window:
        try:
            print(json.dumps(analyze(json.loads(args.window.read_text())), ensure_ascii=False, indent=2))
        except (ValueError, TypeError, KeyError, OSError, OverflowError, AttributeError) as exc:
            parser.error(str(exc))
    else:
        parser.error("pass a JSON window or --example")
