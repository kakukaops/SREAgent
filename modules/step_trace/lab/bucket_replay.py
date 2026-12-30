"""Join optional offline collective details to admitted steps, then run dependency analysis."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

from modules.step_trace.src.evidence.observed_window import build_window
from modules.step_trace.lab.xing.xing_dependency import example, trace
from modules.step_trace.lab.xing.xing_window import IDENTITY, require
from modules.topology.src.training_topology import timestamp


def project(window, events, version):
    """Retain only supplied details. No inferred timestamps, memberships or links."""
    identity = window["identity"]
    steps = {s["step_id"]: (kind, s) for kind, records in (
        ("healthy", window["healthy"]), ("incident", window["steps"])) for s in records}
    grouped = {}
    for event in events:
        if event["kind"] != "collective" or "dependency_detail" not in event:
            continue
        sid = event["step_id"]
        if sid not in steps:
            continue
        kind, step = steps[sid]
        data = event["dependency_detail"]
        scope = data["scope"]
        require(all(scope[k] == identity[k] == event[k] for k in IDENTITY[:4])
                and event["source"] == window["source"] and scope["config"] == step["config"]
                and data["version"] == version, "detail identity mismatch")
        require(step["duration_ms"] is not None and data["updates"] == 1
                and timestamp(event["@timestamp"]) == timestamp(step["event_time"]), "unmatched step")
        require(event["group_id"] == scope["group_id"] and event["sequence_id"] == str(scope["op_seq"])
                and data["axis"] == scope["role"], "operation mismatch")
        members = event["members"]
        require(all(type(r) is int for r in members) and len(set(members)) == len(members)
                and set(map(str, members)) == set(data["nodes"]), "inventory mismatch")
        require(all(window["topology"].get(r, {}).get("node_uid") == uid
                    for r, uid in data["nodes"].items()), "binding mismatch")
        key = data["id"]
        meta = {k: data[k] for k in ("scope", "nodes", "axis", "id")}
        header, samples = grouped.setdefault(key, (meta, {}))
        require(meta == header and sid not in samples, "duplicate or changed operation")
        rows = data["rows"]
        require(len(rows) == len(members) and {r["rank"] for r in rows} == set(members), "missing member")
        if "ready_ms" in event:
            require(event["ready_ms"] == {str(r["rank"]): r["ready_ms"] for r in rows
                                          if "ready_ms" in r}, "arrival mismatch")
        samples[sid] = dict(step_id=int(sid), kind=kind, updates=data["updates"], rows=rows,
                            timestamp_ms=round(timestamp(step["event_time"]).timestamp()*1000))
    require(grouped, "missing dependency details")
    result = []
    for header, samples in grouped.values():
        require(samples.keys() == steps.keys(), "incomplete step coverage")
        result.append(dict(header, steps=[samples[s] for s in sorted(samples, key=int)]))
    return dict(version=version, windows=result)


def fixture(config, case):
    batch = example(config)
    ops = batch["windows"][:5]
    parent = ops[4]
    if case in ("prefetch", "unlinked"):
        parent["scope"]["microbatch"] = 1
    scope = {k: parent["scope"][k] for k in IDENTITY[:4]}
    scope["source"] = "synthetic"
    events, durations = [], {}
    nodes = {k: v for op in ops for k, v in op["nodes"].items()}
    for j, sample in enumerate(ops[0]["steps"]):
        sid = sample["step_id"]
        ms = sample["timestamp_ms"]
        stamp = datetime.fromtimestamp(ms/1000, timezone.utc)
        info = dict(scope, step_id=str(sid), **{"@timestamp": stamp.isoformat()})
        healthy = sample["kind"] == "healthy"
        durations[ms] = 110 if healthy or case == "normal" else 130
        events.append(dict(info, kind="step", baseline=healthy, completed=True, stage="train",
                           config="fixture", tokens=1024, expected_ranks=list(map(int, nodes))))
        for op in ops:
            rows = deepcopy(op["steps"][0 if case == "normal" else j]["rows"])
            if op is ops[0] and case != "unlinked":
                consumer = next(r for r in rows if r["rank"] == 10)
                consumer["producer_ref"] = dict(parent["scope"], step_id=sid, axis=parent["axis"])
            if op is parent and case == "missing" and not healthy:
                rows = rows[:1]
            detail = {k: op[k] for k in ("id", "scope", "axis", "nodes")}
            detail.update(rows=rows, version=batch["version"], updates=1)
            events.append(dict(info, kind="collective", group_id=op["scope"]["group_id"],
                               sequence_id=str(op["scope"]["op_seq"]), members=list(map(int, op["nodes"])),
                               dependency_detail=detail))
    return scope, events, durations, nodes


def observation(case):
    config = json.loads((Path(__file__).parents[1]/"fixtures/xing/config.json").read_text())
    scope, events, durations, nodes = fixture(config, case)
    end = timestamp(events[-1]["@timestamp"])

    def lookup(query):
        return dict(status="available", binding=dict(source="synthetic", node_uid=nodes[query["rank"]]))

    window, _ = build_window({k:v for k,v in scope.items() if k!="source"} | {"step_id":events[-1]["step_id"]},
                             scope, end-timedelta(minutes=1), end, events, durations, lookup)
    return config, window, events


def replay(case):
    config, window, events = observation(case)
    try:
        batch = project(window, events, config["version"])
    except ValueError as exc:
        return {"gap": str(exc)}
    result = trace(config, batch)
    return {"paths": result["paths"], "skipped": result["skipped"]}


if __name__ == "__main__":
    for name in ("normal", "inherited", "missing", "prefetch", "unlinked"):
        result = replay(name)
        print(name, result.get("gap") or [(p["step"], [n["rank"] for n in p["path"]], p["stop"])
                                         for p in result["paths"]])
