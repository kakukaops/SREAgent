"""Measure a synthetic Nightingale tool flow using the actual SQLite service and wire format."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..src import rules, service
from ..src.batch import encode
from .fleet_budget import fixture, plan_for
from .token_budget import SKILL, estimate_rounds


def example(size, faults, *, compare=False, site=False, inventory=False, workload=False, workflow=False, policy=False, alerts=False, checks=False, logs=False, joint=False):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "registry.json"
        if compare:
            from .baseline_demo import scaled_plan, fetch
            plan = scaled_plan(size)
        else:
            plan = plan_for(size)
            fetch = fixture({f"node-{i:04d}" for i in range(faults)})
        registration = dict(users=["operator"], plan=plan, budget={}, verified_prom=True)
        if inventory:
            from .inventory_budget import case
            registration["snapshot"] = case(size, "slots")[1]
        if workload:
            ids = dict(job_uid="job-42", run_id="run-3", attempt_id="try-2")
            roster = [dict(**row, rank=i, pod_uid="pod-" + row["node_uid"], physical_npu=f"card-{i//2}")
                      for i, row in enumerate(plan["groups"][0]["inventory"])]
            segment = dict(**ids, start_ms=plan["start_ms"], end_ms=plan["end_ms"],
                           source_ref="demo-alloc", members=roster)
            registration["workload"] = dict(**ids, namespace="training", cluster_id=plan["cluster_id"],
                source=plan["source"], inventory_revision="lab-v1", revision="alloc-v1", world_size=size,
                segments=[segment])
        if site:
            # Hold data and names constant to isolate the metadata cost of enabling mapping.
            original = fetch

            def fetch(source, *args):
                reply = original(source, *args)
                if source == "prom":
                    for row in reply["data"]["result"]:
                        row["metric"]["source"] = "synthetic"
                return reply

            registration["site_mapping"] = dict(
                revision="demo-v1",
                labels={k: k for k in ("cluster_id", "node_uid", "vdie_id", "source")},
                metrics={name: (dict(name=name, healthy=1) if name in rules.HEALTH else dict(name=name))
                         for name in plan["groups"][0]["metrics"]},
                logs=dict(index="demo-events", keyword_suffix=".keyword",
                          fields={k: k for k in ("cluster_id", "source", "namespace", "node_uid", "kind", "@timestamp")}))
        if policy:
            plan["max_gap_ms"] = 300000
            plan["policy"] = dict(revision="lab-threshold-v1", thresholds={
                "npu_chip_info_temperature": dict(op="ge", limit=60, consecutive=2)})
        if workflow:
            registration["workflow"] = dict(job_name="train-a", datasource="TRAINING", window_seconds=300,
                                             token_budget=4096, max_steps=4)
        extra = {}
        if alerts:
            from ..src import alerts as adapter
            registration["alert_scan"] = dict(sources=[dict(endpoint="LAB", group_id=7, datasource_id=9, verified=True)],
                                              page_size=100, max_pages=2, seconds=5, history_seconds=3600)
            def active(endpoint, path, params, timeout):
                rows = [] if path == adapter.PATHS["history"] else [
                    dict(id=17, group_id=7, datasource_id=9, first_trigger_time=1767225500, trigger_time=1767225800,
                         hash="lab-alert", rule_id=42, severity=1, rule_name="thermal",
                         tags=["cluster_id=lab-a3", "node_uid=node-0000", "vdie_id=0"])]
                return dict(err="", dat=dict(total=len(rows), list=rows))
            extra = dict(alert_fetch=active, clock=lambda: 1767225900)
        if checks:
            registration["plan"]["policy"] = dict(revision="health-v1", alert_rules={
                rules.CHIP: [dict(source="LAB/7/9", rule_id=56)]})
        if logs:
            from .log_incident import config
            from copy import deepcopy
            samples = json.loads((Path(__file__).parent/"log-responses.json").read_text())
            src = config()["plans"][0]["log_scan"]["sources"][0]
            src["targets"] = [dict(src["targets"][0], uid=f"node-{i:04d}") for i in range(size//8)]
            src["history_offsets_ms"] = [301000*i for i in range(1,4)]
            src["rules"][0]["alerts"][0]["source"] = "LAB/7/9"
            src["rules"][1]["alerts"][0]["source"] = "LAB/7/9"
            registration["log_scan"] = dict(revision="log-scale", sources=[src])
            registration["budget"]["es_requests"] = 160
            normal = fetch
            def fetch(source, path, fields, timeout):
                if source != "es" or "aggs" not in fields:
                    return normal(source,path,fields,timeout)
                filters = fields["query"]["bool"]["filter"]
                start = filters[3]["range"]["@timestamp"]["gte"]
                slot = (plan["start_ms"]-start)//301000
                original_start = plan["start_ms"]+1-300000*slot
                result = deepcopy(samples[f"kernel-{original_start}"])
                buckets = result["aggregations"]["targets"]["buckets"]
                for row in buckets.values():
                    for key in ("first","last"):
                        row["r0"]["actual"][key]["value"] += start-original_start
                result["aggregations"]["targets"]["buckets"] = {
                    str(i):buckets["0" if uid=="node-0000" else "1"]
                    for i,uid in enumerate(filters[4]["terms"]["node_uid"])}
                return result
        path.write_text(json.dumps(dict(namespace="training", plans=[registration])))
        api = service.Inspections(root / "jobs.sqlite", "training", path, fetch=fetch, **extra)
        try:
            if workflow:
                start = api.call(service.workflow.MANUAL, dict(job_name="train-a", end_ms=plan["end_ms"]), "operator")
            else:
                start = api.call(service.START, {"plan_id": plan["inspection_id"]}, "operator")
        finally:
            api.close()
        query = {"task_id": start["task_id"]}
        status = api.call(service.STATUS, query, "operator")
        result = api.call(service.SUMMARY, query, "operator")
        observations = [start, status, result]
        summary = result["summary"]
        if site:
            assert summary["coverage"] == "complete" and summary["signal_nodes"] == faults
        if compare:
            summary = summary["baseline"]
            assert summary["candidate_nodes"] == 1 and summary["counts"]["dual"] == 32
        if workflow:
            diagnosis = api.call(service.DIAGNOSIS, query, "operator")
            assert diagnosis["diagnosis"]["member_nodes"] == faults
            observations.append(diagnosis)
            if joint:
                info = diagnosis["joint"]
                assert info["groups"] == 2+faults*8
                args = dict(query,ref=info["ref"],position=info["examples"]["unmatched"])
                observations.append(api.call(service.EVIDENCE,args,"operator"))
                return observations
            if policy:
                findings = summary["policy"]
                assert findings["counts"]["candidate"] == size
                observations.append(api.call(service.EVIDENCE, dict(query, ref=findings["example_ref"],
                    position=findings["example_position"]), "operator"))
        if alerts:
            assert result["alerts"]["count"] == 1
            observations.append(api.call(service.EVIDENCE, dict(query, ref="alerts"), "operator"))
        if checks and faults:
            audit = result["metric_checks"]
            assert audit["alerts"] == {"unmatched": faults*8}
            observations.append(api.call(service.EVIDENCE, dict(query, ref=audit["ref"],
                position=audit["examples"]["unmatched"]), "operator"))
        if logs:
            info = result["log_checks"]
            assert info["coverage"] == "complete" and info["alerts"] == {"unmatched":1}, info
            observations.append(api.call(service.EVIDENCE,dict(query,ref=info["ref"],
                                         position=info["examples"]["unmatched"]), "operator"))
        if workload and faults:
            job = summary["workload"]
            assert job["member_signal_nodes"] == faults
            args = dict(query, ref=job["member_event_ref"], position=job["member_event_position"])
            observations.append(api.call(service.EVIDENCE, args, "operator"))
            return observations
        for item in summary["examples"][:1]:
            args = dict(query, node_uid=item["node_uid"], ref=item["ref"])
            observations.append(api.call(service.EVIDENCE, args, "operator"))
        return observations


def main():
    import tiktoken
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--joint", action="store_true", help="Joint diagnosis with one consolidated group lookup")
    modes.add_argument("--logs", action="store_true", help="Scale one log source, incident plus three history windows")
    modes.add_argument("--checks", action="store_true", help="Alert scan, metric decisions and unmatched finding")
    modes.add_argument("--alerts", action="store_true", help="Workflow with active alert scan and one alert lookup")
    modes.add_argument("--policy", action="store_true", help="Workflow including a threshold detail")
    modes.add_argument("--workflow", action="store_true", help="Manual investigation and diagnosis")
    modes.add_argument("--workload", action="store_true", help="Measure job membership and one matched event")
    modes.add_argument("--inventory", action="store_true", help="Measure mapping and inventory checks together")
    modes.add_argument("--site", action="store_true", help="Measure registered site mapping metadata")
    modes.add_argument("--compare", action="store_true", help="Measure registered baseline demo and compare one target")
    args = parser.parse_args()
    compare = args.compare
    logs = args.logs or args.joint
    checks = args.checks or logs
    alerts = args.alerts or checks
    workflow = args.workflow or args.policy or alerts
    workload = args.workload or workflow
    inventory = args.inventory or workload
    site = args.site or inventory
    enc = tiktoken.get_encoding("o200k_base")
    skill = len(enc.encode_ordinary(SKILL.read_text()))
    cases = ((1024, 0), (8192, 0)) if compare else ((1024, 2), (8192, 0), (8192, 2), (8192, 1024))
    for size, faults in cases:
        replies = [encode(x) for x in example(size, faults, compare=compare, site=site, inventory=inventory, workload=workload, workflow=workflow, policy=args.policy, alerts=alerts, checks=checks, logs=logs, joint=args.joint)]
        lengths = [len(enc.encode_ordinary(r.decode())) for r in replies]
        cost = estimate_rounds(skill, lengths)
        print(json.dumps(dict(size=size, faults=faults, comparison=compare, site=site, inventory=inventory, workload=workload, workflow=workflow, policy=args.policy, alerts=alerts, checks=checks, logs=logs, joint=args.joint, skill=skill, calls=cost["calls"],
                              reply_bytes=list(map(len, replies)), reply_tokens=lengths,
                              estimated_total=cost["total"], peak=cost["peak"])))


if __name__ == "__main__":
    main()
