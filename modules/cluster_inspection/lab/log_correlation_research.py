"""Offline counterexamples using only generated records and existing local readers.

No production rule is registered. No network calls, source logs or database required.
"""
import json
from datetime import datetime

from modules.cluster_inspection.src.batch import parse_logs
from modules.cluster_inspection.src.events import EventIndex
from modules.cluster_inspection.src.mindcluster import ranktable_candidates
from modules.observability.src.a3_native_logs import normalize_line


BASE = {"cluster_id": "lab", "source": "synthetic", "timezone": "Asia/Shanghai",
        "collected_at": "2026-01-01T00:01:30Z", "source_ref": "lab/a.log"}
NODE = dict(BASE, node_uid="node-a", physical_npu="card-0", pod_uid="pod-old")
CHIP = dict(NODE, family="cann")
LINK = dict(BASE, switch_uid="sw-a", family="vrp")
RUNTIME = "[EVENT] RUNTIME(123,trainer):2026-01-01-08:00:00.123.456 "
HCCL = "[INFO] HCCL(123,trainer):2026-01-01-08:00:00.123.456 "
VRP = "2026-01-01 08:00:00.123+08:00 SW %%01IFNET/4/IF_STATE(l): Interface 100GE1/0/7 "
START = 1767225600000


def lookup(event, field):
    plan = dict(cluster_id="lab", source="synthetic", start_ms=START, end_ms=START + 5000)
    body = dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                hits=dict(total=dict(value=1, relation="eq"), hits=[{"_id": event["event_id"], "_source": event}]))
    rows, status, _ = parse_logs(body, plan, field, [{field: event[field]}])
    assert status == "complete"
    return rows[0]


def join_origin(left, right):
    """Illustrative three-valued relation, never an online join or fault verdict."""
    required = ("cluster", "source", "binding", "object", "attempt", "namespace")
    if any(not left.get(k) or not right.get(k) for k in required):
        return "unresolved"
    if any(left[k] != right[k] for k in required):
        return "different_scope"
    if not left.get("origin") or not right.get("origin"):
        return "unresolved"
    if left["origin"] == right["origin"]:
        return "same_origin"
    return "distinct_references"


def run():
    message = RUNTIME + "event_id=0x0000002A"
    row = normalize_line(message, CHIP, 1)
    later = normalize_line(message, dict(CHIP, collected_at="2026-01-01T00:10:30Z"), 1)
    moved = normalize_line(message, dict(CHIP, source_ref="lab/copied.log"), 1)
    assert row["code"] == "0x0000002A" and row["event_id"] != row["code"]
    assert row["event_id"] == later["event_id"] != moved["event_id"]
    yield "a", "Same raw line and source coordinate are idempotent; copying changes record ID"
    assert datetime.fromisoformat(row["@timestamp"]).isoformat() == "2026-01-01T08:00:00.123456+08:00"
    assert int(datetime.fromisoformat(row["@timestamp"]).timestamp()) == START // 1000
    yield "b", "Collection time does not replace event time; local timezone and microseconds kept"
    other = normalize_line(RUNTIME + "error code=42", CHIP, 2)
    assert other["code"] == "42" and int(other["code"]) == int(row["code"], 16)
    assert normalize_line(HCCL + "error code=EI9999", dict(NODE, family="hccl"), 3).get("code") == "EI9999"
    yield "c", "Numeric equality cannot establish code family; alphanumeric HCCL token retained"
    info = normalize_line(HCCL + "[LocalRank Key Info]userRank[6] devicePhyId[3] superPodId[7]",
                          dict(NODE, family="hccl"), 4)
    comm = normalize_line(HCCL + "[Communicator Key Info]identifier[comm7] rankSize[8]",
                          dict(NODE, family="hccl"), 5)
    assert info["local_rank_info"]["userRank"] == "6" and info["local_rank_info"]["devicePhyId"] == "3"
    assert "identifier" not in comm and "rankSize" not in comm
    assert "local_rank_info" not in lookup(info, "node_uid")
    yield "d", "LocalRank metadata and communicator properties are not query-level joins"
    ports = [normalize_line(VRP + action, LINK, line) for line, action in enumerate(("UP", "DOWN"), 1)]
    assert ports[0]["code"] == ports[1]["code"] == "IF_STATE"
    assert ports[0]["severity"] == ports[1]["severity"] == 4
    assert ports[0]["port"] == ports[1]["port"] == "100GE1/0/7"
    projected = [lookup(p, "switch_uid") for p in ports]
    assert [r["action"] for r in projected] == ["up", "down"]
    yield "e", "Opposite states have the same mnemonic and severity; current projection retains both actions"
    alt = "Jan 1 2026 08:00:00 SW %%01IFNET/4/IF_STATE(l): Interface 100GE1/0/7 DOWN"
    assert normalize_line(alt, LINK, 3)["action"] == "down"
    yield "f", "Textual month with explicit year is recognized"
    index = EventIndex({}, {})
    index.add_logs("one", dict(scope="node_uid", query_status="complete", events=[lookup(row, "node_uid")]))

    index.add_logs("two", dict(scope="switch_uid", query_status="complete", events=projected))
    summary = {}
    index.logs.finish(summary, None)
    assert summary["log_evidence"]["conflicting_records"] == 2
    assert index.logs.lookup("node_uid", "node-a", START+123, set(), None, "a", None) is None
    assert index.logs.lookup("switch_uid", "sw-a", START+123, set(), None, "b", None)["matches"] == 2
    yield "g", "Sub-ms observation excluded from exact ms lookup; both same-ms logs retained"
    pod = {"status": {"hostIP": "192.0.2.1"}}
    host = {"host_ip": "192.0.2.1", "device": [{"device_id": "3", "rank_id": "6"}]}
    def table(hosts):
        return {"data": {"hccl.json": json.dumps(dict(status="completed", server_list=hosts))}}
    assert len(ranktable_candidates(table([host]), pod, "job-old")) == 1
    assert not ranktable_candidates(table([host, host]), pod, "job-old")
    assert not ranktable_candidates(dict(table([host]), metadata={"ownerReferences": [{"uid": "job-new"}]}),
                                     pod, "job-old")
    yield "h", "Missing owner still permits a candidate; duplicate hosts or conflicting owner reject"
    origin = dict(cluster="a3", source="synthetic", binding="v1", object="node-a/card-0",
                  attempt="try-1", namespace="lab", origin="source-7")
    assert join_origin(origin, dict(origin, tool="report")) == "same_origin"
    assert join_origin(origin, dict(origin, attempt="try-2")) == "different_scope"
    assert join_origin(origin, dict(origin, origin="")) == "unresolved"
    assert join_origin(origin, dict(origin, origin="other")) == "distinct_references"
    yield "i", "Different reference IDs do not imply independent evidence"


if __name__ == "__main__":
    for case, observation in run():
        print(case, observation)
