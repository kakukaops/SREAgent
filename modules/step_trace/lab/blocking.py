"""One 1024-rank incident with explicit local dependencies and a parallel end branch."""
import json
from copy import deepcopy

from modules.step_trace.lab.xing.xing_dependency import example, trace
from .blind_worker import Store, iso
from .inject import DEFAULT, cluster, inject


class Replay(Store):
    def events(self, *args):
        rows = super().events(*args)
        for row in rows:
            if row["kind"] == "step":
                row.update(tokens=1024, valid_tokens=1024)
        target = rows[-1]
        if self.graph:
            rows.append(dict(target, kind="execution_graph", **self.graph))
        return rows


def replay(mode="exposed", *, graph=True, missing_link=False):
    config = json.loads(DEFAULT.read_text())
    mesh = cluster(1024, config=config)
    batch = example(config)
    data, _ = inject(mesh, "healthy", 41)
    data["times"][5:] = [data["times"][4] + 130*i for i in (1, 2, 3)]
    data["progress"] = [[80]*8 for _ in range(1024)]
    data["healthy"].update(phases=[60, 20, 10], work=128)
    for phases in data["phases"]:
        for row in phases:
            row[0], row[3] = 60, 128
    for window in batch["windows"]:
        window["scope"].update(cluster_id="synthetic-a3", namespace="training", run_id="lab", config="lab")
        window["nodes"] = {r: mesh["assets"][int(r)][0] for r in window["nodes"]}
        last = deepcopy(window["steps"][-1])
        last["step_id"] = 8
        window["steps"].append(last)
        for i, step in enumerate(window["steps"]):
            step["timestamp_ms"] = data["times"][i]
            for row in step["rows"]:
                if missing_link and row.get("producer_id"):
                    del row["producer_id"]
                if window["axis"] == "shard":
                    r = row["rank"]
                    data["progress"][r][i] = row["progress_ms"]
                    if i >= 5:
                        data["phases"][r][i-5][0] = row["compute_ms"]
    report = trace(config, batch)
    upstream = [p for p in report["paths"] if p["path"][0]["axis"] == "tp"]
    # Same local slowdown in every case. The final consumer and parallel work
    # are observed independently of the diagnosis. Both healthy paths finish by 110.
    tail, other = {"exposed": (10, 90), "hidden": (0, 130), "tie": (10, 130)}[mode]
    data["durations"] = [110]*5 + [130]*3
    data["frequency"][138] = 950
    source = batch["windows"][4]["steps"][-1]["rows"]
    ready = {str(x["rank"]): x["ready_ms"] for x in source}
    data["operations"] = [dict(group_id="shard-10", sequence_id="8:1", members=[x["rank"] for x in source],
        ready_ms=ready, clock_error_ms=.1, clock_alignment_ref="demo", healthy_arrival_skew_ms=1,
        same_operation_and_bytes=True, transfer_ms=5, healthy_transfer_ms=5)]
    store = Replay(data)
    store.graph = dict(verified_dependencies=True, activities=[
        dict(id="prefix", after=[], duration_ms=20),
        dict(id="compute", after=["prefix"], duration_ms=data["phases"][138][-1][0], healthy_ms=60,
             resource="physical_npu:"+data["inventory"][138][2], rank=138, phase="compute"),
        dict(id="peer", after=[], duration_ms=ready["10"]),
        dict(id="gather", after=["compute","peer"], duration_ms=5),
        dict(id="consumer", after=["gather"], duration_ms=15+tail),
        dict(id="parallel", after=[], duration_ms=other),
        dict(id="update", after=["consumer","parallel"], duration_ms=0),
    ]) if graph and not missing_link else None
    result = store.diagnose(dict(cluster_id="synthetic-a3", namespace="training", run_id="lab",
                                 attempt_id="a1", step_id="8", event_time=iso(data["times"][-1])))
    diagnosis = result["report"]["diagnosis"]
    scope = diagnosis["node_scope"]
    estimate = diagnosis["recovery_gain_estimate"]
    routes = [tuple(n["rank"] for n in p["path"]) for p in upstream
              if p["stop"] == "phase_candidate" and p["path"][-1]["review"] == ["compute_ms"]]
    verified = (sorted(p["step"] for p in upstream) == [6,7,8] and len(routes) == 3
                and len(set(routes)) == 1 and len(routes[0]) > 1)
    cross_checked = []
    if verified:
        uid = data["inventory"][routes[0][-1]][1]
        if uid in scope["review_node_uids"] and routes[0][0] in scope["waiting_ranks"]:
            cross_checked.append(uid)
    return dict(groups=[(g["axis"], g["scope"]["group_id"]) for g in report["groups"]],
                paths=upstream, scope=scope, estimate=estimate, cross_checked=cross_checked)


if __name__ == "__main__":
    for mode in ("exposed", "hidden", "tie"):
        r = replay(mode)
        print(mode, r["groups"], r["scope"]["status"], r["cross_checked"], r["estimate"])
