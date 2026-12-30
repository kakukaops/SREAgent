from copy import deepcopy
import json

import pytest

from modules.step_trace.lab.xing.xing_dependency import trace
from modules.step_trace.lab.bucket_link import instance, join
from modules.step_trace.lab.bucket_plan import Plan
from modules.step_trace.lab.bucket_replay import observation, project


def markers(parent, consumer, step):
    rows = []
    for uid in parent["nodes"]:
        local = dict(rank=int(uid), process="worker-"+uid, serial=step*1000+int(uid))
        rows.append(dict(local, kind="submit", producer=instance(parent, step)))
        rows.append(dict(local, kind="launch", stream=3))
        if uid == "10":
            target = dict(consumer["scope"], axis=consumer["axis"], step_id=step)
            rows.append(dict(local, kind="wait", stream=5, consumer=target))
    return rows


def test_link_before_projection():
    config, window, events = observation("unlinked")
    planned = [dict(parameters=[f"decoder.layers.{i}.weight"], phase="forward",
                    site=f"decoder.layers.{i}", occurrence=0) for i in (8, 9)]
    plan = Plan("sample-v1", 1, [10, 138], {10: planned, 138: planned[::-1]})
    for event in events:
        if event.get("dependency_detail", {}).get("id") != "op0":
            continue
        sid = event["step_id"]
        consumer = event["dependency_detail"]
        upstream = next(e for e in events if e["step_id"] == sid
                        and e.get("dependency_detail", {}).get("id") == "op4")
        parent = upstream["dependency_detail"]
        selected = {int(uid): dict(planned[1], state="submitted", group_seq=int(sid)*10)
                    for uid in parent["nodes"]}
        resolved = plan.resolve("sample-v1", parent["scope"]["generation"], selected)
        parent["scope"].update(resolved)
        upstream["sequence_id"] = str(resolved["op_seq"])
        row = next(r for r in consumer["rows"] if r["rank"] == 10)
        row.pop("producer_id")
        records = markers(parent, consumer, int(sid))
        row.update(join(parent, consumer, int(sid), 10, list(reversed(records))))
        assert "single_dependency" not in join(parent, consumer, int(sid), 10, records)
    batch = project(window, json.loads(json.dumps(events)), config["version"])
    result = trace(config, batch)
    assert [[n["rank"] for n in p["path"]] for p in result["paths"]] == [[10, 138], [10, 138]]


def test_marker_conflicts():
    _, _, events = observation("unlinked")
    parent, consumer = events[5]["dependency_detail"], events[1]["dependency_detail"]
    rows = markers(parent, consumer, 1)
    wait = next(r for r in rows if r["kind"] == "wait")
    for bad in [rows[:-1], rows+[wait], rows+[dict(wait, stream=6)]]:
        with pytest.raises(ValueError):
            join(parent, consumer, 1, 10, bad)
    for kind, field, value in [("launch", "serial", 123), ("launch", "process", "restart"),
                               ("wait", "stream", None), ("launch", "rank", True)]:
        bad = deepcopy(rows)
        next(r for r in bad if r["kind"] == kind)[field] = value
        with pytest.raises(ValueError):
            join(parent, consumer, 1, 10, bad)
    for field, value in [("bucket", 4), ("generation", True), ("op_seq", 8), ("step_id", 2)]:
        bad = deepcopy(rows)
        next(r for r in bad if r["rank"] == 138 and r["kind"] == "submit")["producer"][field] = value
        with pytest.raises(ValueError, match="different collective"):
            join(parent, consumer, 1, 10, bad)
    wait["consumer"]["microbatch"] = 3
    with pytest.raises(ValueError, match="wrong consumer"):
        join(parent, consumer, 1, 10, rows)
