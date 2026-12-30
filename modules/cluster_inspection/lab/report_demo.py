"""Offline SRE handoff: approved synthetic fixtures through the fleet analysis pipeline."""
import json
from pathlib import Path

from ..src import batch, fleet, report, rules
from . import baseline_demo
from .fleet_budget import fixture

ROOT = Path(__file__).parents[1]


def plan():
    p = json.loads((ROOT / "examples/domain.json").read_text())
    b = baseline_demo.plan_for_comparison()
    p["groups"].extend(b["groups"])
    p["baseline"] = b["baseline"]
    p["groups"].append(dict(metrics=["node_pressure_cpu_waiting_seconds_total"],
                            inventory=[dict(node_uid="node-c")]))
    p["inspection_id"] = "a3-handoff-001"
    return p


def fetch(source, path, fields, timeout):
    if source == "prom" and fields["query"].split("{")[0] in baseline_demo.HEALTHY:
        return baseline_demo.fetch(source, path, fields, timeout)
    if source == "prom" and "node_pressure_" in fields["query"]:
        raise TimeoutError
    response = fixture(set())(source, path, fields, timeout)
    if source == "es":
        if "node_uid.keyword" in str(fields):
            doc = dict(kind="a3_resource_event", node_uid="node-a", source="synthetic",
                       source_family="hccl", component="HCCL", cluster_id="lab-a3",
                       **{"@timestamp": "2026-01-01T00:00:10Z"})
            response["hits"] = dict(total=dict(value=1, relation="eq"), hits=[{"_id": "synthetic-ref", "_source": doc}])
        return response
    for series in response["data"]["result"]:
        labels = series["metric"]
        name = labels["__name__"]
        if name == rules.SWITCH_COUNTER:
            values = [0, {"p1": 2, "p3": 4}.get(labels["port"], 0), 0]
            values[-1] = values[1]
        else:
            active = ((name == rules.CHIP and labels["node_uid"] == "node-a")
                      or (name == rules.NETWORK and labels["vdie_id"] == "0"))
            values = [1, 0 if active else 1, 1]
        series["values"] = [[1767225600 + i*10, str(v)] for i, v in enumerate(values)]
    return response


def render():
    rows = []
    fleet.inspect_fleet(plan(), fetch=fetch, trusted_prom=True, emit=rows.append)
    return report.render(rows)


if __name__ == "__main__":
    (ROOT / "docs/report-example.html").write_text(render(), encoding="utf-8")
