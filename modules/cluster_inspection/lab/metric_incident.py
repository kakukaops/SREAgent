"""Five synthetic findings with a verified empty alert window. No real network calls."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import baseline_demo
from .fleet_budget import fixture
from ..src import rules, service

FREQ = baseline_demo.FREQ
END = 1767225900000
MAPPED = (FREQ, rules.ECC_DOUBLE, rules.RETRIES, rules.CPU_WAIT, rules.READ_TIME)


def config():
    plan = baseline_demo.plan_for_comparison()
    plan.update(inspection_id="metric-incident", max_gap_ms=15000)
    spec = plan["baseline"]
    spec["minimum_change"] = {FREQ: 50}
    spec["members"][0]["history"] = [
        dict(v, values={FREQ: [1600]*3}) for v in spec["members"][0]["history"]]
    control = deepcopy(spec["members"][0])
    control.update(node_uid="node-0006", active=False, reference=False, binding_id="epoch-6")
    for v in control["history"]:
        v["binding_id"] = "epoch-6"
    spec["members"].append(control)
    group = plan["groups"][0]
    group["inventory"].append(dict(node_uid="node-0006", vdie_id="0"))
    group["metrics"] = [rules.CHIP, FREQ, rules.ECC_DOUBLE, rules.RETRIES, rules.TX_PACKETS]
    plan["groups"].extend([
        dict(inventory=[dict(node_uid="node-0003")], metrics=[rules.CPU_WAIT]),
        dict(inventory=[dict(node_uid="node-0004", device="data0")], metrics=[rules.READ_TIME, rules.READS])])
    plan["policy"] = dict(revision="synthetic-v1", thresholds={
        rules.RETRIES: dict(op="gt", limit=.01, consecutive=1),
        rules.CPU_WAIT: dict(op="gt", limit=.2, consecutive=1),
        rules.READ_TIME: dict(op="gt", limit=.025, consecutive=1)},
        alert_rules={name: [dict(source="TRAINING/7/9", rule_id=101+i)] for i, name in enumerate(MAPPED)})
    snapshot = dict(cluster_id="lab-a3", source="synthetic", revision="inventory-demo",
                    start_ms=END-300000, end_ms=END, capabilities={
                        "die": [rules.CHIP, FREQ, rules.ECC_DOUBLE, rules.RETRIES, rules.TX_PACKETS],
                        "host": [rules.CPU_WAIT], "disk": [rules.READ_TIME, rules.READS]},
                    assets=[dict(profile="die", labels=dict(node_uid=f"node-{i:04d}", vdie_id="0")) for i in range(7)]
                    + [dict(profile="host", labels=dict(node_uid="node-0003")),
                       dict(profile="disk", labels=dict(node_uid="node-0004", device="data0"))])
    item = dict(users=["operator"], plan=plan, snapshot=snapshot, budget={}, verified_prom=True,
                workflow=dict(datasource="TRAINING", window_seconds=300, max_steps=4, token_budget=4096),
                alert_scan=dict(sources=[dict(endpoint="TRAINING", group_id=7, datasource_id=9, verified=True)],
                                page_size=50, max_pages=2, seconds=5, history_seconds=3600))
    return dict(namespace="training", plans=[item])


def fetch(*args):
    result = fixture(set())(*args)
    for series in result.get("data", {}).get("result", []):
        tags = series["metric"]
        node = tags["node_uid"]
        values = {
            rules.CHIP: [1]*3, FREQ: [1200 if node in {"node-0000", "node-0006"} else 1600]*3,
            rules.ECC_DOUBLE: [0, 0, int(node == "node-0001")],
            rules.RETRIES: [10, 12, 50] if node == "node-0002" else [10, 10, 10],
            rules.TX_PACKETS: [1000, 2000, 3000], rules.CPU_WAIT: [0, 5, 12],
            rules.READ_TIME: [0, 5, 10], rules.READS: [0, 100, 200],
        }[tags["__name__"]]
        series["values"] = [[END//1000-30+15*i, str(v)] for i,v in enumerate(values)]
    return result


def no_alerts(*args):
    return dict(err="", dat=dict(total=0, list=[]))


def replay(data, query=fetch, alert_query=no_alerts):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root/"registry.json"
        path.write_text(json.dumps(data))
        api = service.Inspections(root/"state", data["namespace"], path, fetch=query,
                                  alert_fetch=alert_query, clock=lambda: END/1000)
        try:
            key = data["plans"][0]["plan"]["inspection_id"]
            task = api.call(service.START, dict(plan_id=key), "operator")["task_id"]
        finally:
            api.close()
        def read(tool, **args):
            return api.call(tool, dict(task_id=task, **args), "operator")
        result = read(service.SUMMARY)
        assert result["state"] == "completed", result
        checks = [read(service.EVIDENCE, ref="metric-checks", position=i)["evidence"]
                  for i in range(result["metric_checks"]["expected"])]
        return result, checks, api.report(task, "operator").decode().replace(task, "demo-metric-incident")


if __name__ == "__main__":
    summary, checks, _ = replay(config())
    print(json.dumps(summary["metric_checks"], ensure_ascii=False))
    for check in checks:
        if check["alert"] != "na":
            print(check["metric"], check["labels"]["node_uid"], check["decision"], check["alert"])
