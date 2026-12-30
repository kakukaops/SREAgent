"""Repeatable synthetic fleet plan, no live service requests."""
import argparse

from modules.observability.src.npu_metric_catalog import BY_KEY
from ..src import batch, fleet
from .fleet_budget import fixture, plan_for

FREQ = BY_KEY["frequency_mhz"].official
TEMP = BY_KEY["temperature"].official
POWER = BY_KEY["power"].official
UTIL = BY_KEY["core_util"].official
HEALTHY = {FREQ: 1600, TEMP: 60, POWER: 280, UTIL: 85}
SHIFTED = {FREQ: 1500, TEMP: 72, POWER: 220, UTIL: 40}


def plan_for_comparison():
    plan = plan_for(6)
    group = plan["groups"][0]
    group["metrics"] = list(HEALTHY)
    group["inventory"] = [dict(node_uid=f"node-{i:04d}", vdie_id="0") for i in range(6)]
    cohort = dict(model="example-a3", firmware="lab-fw", role="worker", stage="train",
                  load="fixed-work", policy="same-power-mode")
    members = [dict(row, binding_id=f"epoch-{i}", cohort=cohort.copy(), active=True, reference=True,
                    valid_from_ms=plan["start_ms"]-3600000, valid_to_ms=plan["end_ms"]+1)
               for i, row in enumerate(group["inventory"])]
    members[0]["history"] = [
        dict(end_ms=plan["start_ms"]-60000*i, healthy=True, binding_id="epoch-0",
             cohort=cohort.copy(), values={k: [v]*3 for k, v in HEALTHY.items()})
        for i in range(1, 21)]
    plan["baseline"] = dict(cluster_id=plan["cluster_id"], source=plan["source"], revision="lab-example",
                            period_ms=15000, minimum_change={FREQ: 50, TEMP: 8, POWER: 30, UTIL: 20},
                            members=members)
    return plan


def fetch(source, path, fields, timeout):
    response = fixture(set())(source, path, fields, timeout)
    if source == "prom":
        for series in response["data"]["result"]:
            labels = series["metric"]
            values = SHIFTED if labels["node_uid"] == "node-0000" else HEALTHY
            value = str(values[labels["__name__"]])
            series["values"] = [[t, value] for t in (1767225870, 1767225885, 1767225900)]
    return response


def scaled_plan(size):
    plan = plan_for_comparison()
    group = plan["groups"][0]
    group["inventory"] = plan_for(size)["groups"][0]["inventory"]
    template = plan["baseline"]["members"][0]
    members = []
    for index, labels in enumerate(group["inventory"]):
        binding = f"epoch-{index}"
        members.append(dict(template, **labels, binding_id=binding, reference=labels["vdie_id"] == "0",
                            history=[dict(row, binding_id=binding) for row in template["history"]]))
    plan["baseline"]["members"] = members
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, choices=(6, 1024, 8192), default=6)
    size = parser.parse_args().size
    plan = plan_for_comparison() if size == 6 else scaled_plan(size)
    report = fleet.inspect_fleet(plan, fetch=fetch, trusted_prom=True, budget=fleet.Budget(size=2 if size == 6 else 128))
    print(batch.encode(report).decode())
