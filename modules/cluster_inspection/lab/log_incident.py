"""Synthetic log-only incident with authoritative delivery markers and equal-duration history."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .fleet_budget import fixture
from .metric_incident import no_alerts
from ..src import rules, service

ROOT = Path(__file__).parents[1]
END = 1767225900000
NODES = ["node-a", "node-b", "node-c", "node-d"]
WINDOW = 300000
SOURCE = "TRAINING/7/9"
INDEX = "sre-lab-events"


def config():
    cohort = dict(role="worker", stage="train", load="batch-64", sampling="full")
    targets = [dict(cohort, uid=uid) for uid in NODES]
    pods = [dict(t, pod_uid="pod-"+t["uid"][-1]) for t in targets]
    ports = [dict(cohort, uid="sw-1", port="p1")]
    sources = []

    def source(name, scope, objects, checks):
        rows = []
        for key, mode, match in checks:
            row = dict(id=key, mode=mode, match=match)
            if mode != "recovery":
                row["alerts"] = [dict(source=SOURCE, rule_id=100+10*len(sources)+len(rows))]
            if mode == "frequency":
                row["rate"] = dict(unit="per_request", min_count=5, factor=3, min_delta=.03,
                                   min_peers=2, min_history=3)
            rows.append(row)
        spec = dict(name=name, index=INDEX, scope=scope, targets=objects, rules=rows, verified=True)
        if any(r["mode"] == "frequency" for r in rows):
            spec.update(history_offsets_ms=[WINDOW*i for i in range(1,4)], fields={"message":"body"})
        sources.append(spec)

    source("kernel", "node", targets, [
        ("io-retry","frequency",dict(message="I/O retry",action="retry")),
        ("oom","signal",dict(template="oom-kill",action="raise"))])
    source("framework", "pod", pods, [("data-retry","signal",dict(template="input-retry"))])
    source("kubernetes", "pod", pods, [
        ("restart","signal",dict(template="container-restart")),
        ("scheduling","signal",dict(template="failed-scheduling"))])
    source("device", "node", targets, [("device-reset","signal",dict(template="device-reset"))])
    source("cann", "pod", pods, [("runtime-code","signal",dict(component="RUNTIME", code="EI9999",
                                                          code_family="cann.error_code",product_version="lab-v1"))])
    source("hccl", "pod", pods, [("communication","signal",dict(template="transport-timeout"))])
    source("network", "port", ports, [("port-down","signal",dict(template="link-state",action="down")),
                                       ("port-up","recovery",dict(template="link-state",action="up"))])
    source("storage", "node", targets, [("storage-timeout","signal",dict(template="request-timeout"))])
    scope = dict(source="synthetic", cluster_id="lab-a3", start_ms=END-WINDOW+1, end_ms=END)
    dies = [dict(node_uid=uid, vdie_id="0") for uid in NODES]
    port = dict(switch_uid="sw-1",port="p1")
    plan = dict(scope, inspection_id="log-incident",groups=[
        dict(inventory=dies, metrics=[rules.CHIP]), dict(inventory=[port],metrics=[rules.SWITCH_COUNTER])])
    snap = dict(scope, revision="lab-v1", capabilities=dict(die=[rules.CHIP],port=[rules.SWITCH_COUNTER]),
                assets=[dict(profile="die",labels=t) for t in dies]+[dict(profile="port",labels=port)])
    ids = dict(job_uid="job-42",run_id="run-3",attempt_id="try-2")
    members = [dict(**die,rank=i,pod_uid=pods[i]["pod_uid"],physical_npu=f"card-{i}") for i,die in enumerate(dies)]
    job = dict(**ids,namespace="training",source="synthetic",cluster_id="lab-a3",inventory_revision="lab-v1",
               revision="binding-v1",world_size=4,segments=[dict(**ids,start_ms=scope["start_ms"],end_ms=END,
                                                                  source_ref="assignment-1",members=members)])
    item = dict(plan=plan, snapshot=snap, workload=job, users=["operator"], verified_prom=True,
                workflow=dict(job_name="train-a", datasource="TRAINING", window_seconds=300, max_steps=4, token_budget=4096),
                alert_scan=dict(sources=[dict(endpoint="TRAINING",group_id=7,datasource_id=9,verified=True)],
                                page_size=50, max_pages=2, seconds=5, history_seconds=3600),
                budget=dict(es_requests=16), log_scan=dict(revision="log-demo-v1",sources=sources))
    return dict(namespace="training",plans=[item])


def documents():
    """Yield only artificial data for loading into a disposable test index."""
    for src in config()["plans"][0]["log_scan"]["sources"]:
        for t in src["targets"]:
            base = dict(source="synthetic",cluster_id="lab-a3",namespace="training",log_source=src["name"],
                        **{k:v for k,v in t.items() if k!="uid"})
            if src["scope"] == "pod":
                base.update(job_uid="job-42",attempt_id="try-2")
            base["switch_uid" if src["scope"]=="port" else "node_uid"] = t["uid"]
            for offset in [0,*src.get("history_offsets_ms",[])]:
                first = END-WINDOW+1-offset
                for i in range(3):
                    yield dict(base,kind="heartbeat",**{"@timestamp":first+50000+100000*i})
                if src["name"]=="kernel":
                    large = t["uid"]=="node-c" and offset==0
                    for i in range(1000 if large else 100):
                        yield dict(base,kind="request",**{"@timestamp":first+1000+i})
                    abnormal = t["uid"]=="node-a" and offset==0
                    for i in range(12 if abnormal else 10 if large else 1):
                        record = dict(base,kind="log",expected=False,action="retry",body="I/O retry on device",
                                      origin_id=f"origin-{i}",**{"@timestamp":first+20000+i*1000})
                        yield record
                        if abnormal:
                            yield record.copy()
                if offset:
                    continue
                event = dict(base,kind="log",expected=False,origin_id="event-1",**{"@timestamp":first+30000})
                if src["name"]=="cann" and t["uid"]=="node-b":
                    yield dict(event, component="RUNTIME",code_family="cann.error_code",code="EI9999",product_version="lab-v1")
                    yield dict(event, component="RUNTIME",code_family="cann.error_code",code="EI9999",product_version="old")
                if src["name"]=="kubernetes" and t["uid"]=="node-a":
                    yield dict(event,template="container-restart",expected=True)
                    yield dict(event,template="container-restart",pod_uid="pod-old")
                if src["name"]=="network":
                    yield dict(event,template="link-state",action="down",expected=True)
                    yield dict(event,template="link-state",action="up")


def replay(fetch, registration=None, alert_query=no_alerts):
    data = registration or config()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root/"reg.json"
        path.write_text(json.dumps(data))
        api = service.Inspections(root/"db", "training",path,fetch=fetch,alert_fetch=alert_query,clock=lambda: END/1000)
        try:
            task = api.call(service.workflow.MANUAL,dict(job_name="train-a",end_ms=END),"operator")["task_id"]
        finally:
            api.close()
        def read(tool, **args):
            return api.call(tool,dict(task_id=task,**args),"operator")
        summary = read(service.SUMMARY)
        assert summary["state"]=="completed", summary
        checks = [read(service.EVIDENCE,ref="log-checks",position=i)["evidence"]
                  for i in range(summary["log_checks"]["checked"])]
        html = api.report(task,"operator").decode().replace(task,"demo-log-incident")
        return summary, checks, html


def recorded(source, path, fields, timeout):
    if source != "es" or "aggs" not in fields:
        data = fixture(set())(source, path, fields, timeout)
        # The generic fixture starts one millisecond before this closed window.
        for series in data.get("data", {}).get("result", []):
            series["values"][0][0] = END//1000-299
        return data
    filters = fields["query"]["bool"]["filter"]
    origin = filters[2]["term"]["log_source"]
    start = filters[3]["range"]["@timestamp"]["gte"]
    return json.loads((ROOT/"lab/log-responses.json").read_text())[f"{origin}-{start}"]


if __name__ == "__main__":
    result, checks, _ = replay(recorded)
    print(json.dumps(result["log_checks"], ensure_ascii=False))
    assert result["log_checks"]["alerts"] == {"unmatched":2}
    for check in checks:
        if check["alert"] != "na":
            print(check["target"]["uid"], check["rule"], check["decision"], check["alert"])
