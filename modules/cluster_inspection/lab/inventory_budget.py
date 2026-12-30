"""Replay a single tail anomaly against a synthetic independent device roster."""
from .fleet_budget import plan_for, fixture
from ..src import fleet, inventory, batch


def case(size, layout):
    plan = plan_for(size)
    group = plan["groups"][0]
    if layout != "slots":
        for i, row in enumerate(group["inventory"]):
            row["vdie_id"] = f"die-{i:05d}"
    if layout == "global":
        plan["vdie_id_scope"] = "cluster"
    assets = [dict(profile="die", labels=dict(node_uid=f"node-{i//8:04d}",
                                               vdie_id=str(i % 8) if layout == "slots" else f"die-{i:05d}"))
              for i in range(size)]
    snapshot = dict(cluster_id="lab-a3", source="synthetic", revision="lab-v1",
                    start_ms=1767225600000, end_ms=1767225900000,
                    capabilities={"die": list(group["metrics"])}, assets=assets)
    owners = {a["labels"]["vdie_id"]: a["labels"]["node_uid"] for a in assets}
    healthy = fixture(set(), owners)

    def query(*args):
        body = healthy(*args)
        for row in body.get("data", {}).get("result", []):
            labels = row["metric"]
            if (labels["__name__"] == group["metrics"][0]
                    and all(labels[k] == v for k, v in assets[-1]["labels"].items())):
                row["values"][-1][1] = "0"
        return body

    return plan, snapshot, query


if __name__ == "__main__":
    for layout in ("slots", "unique", "global"):
        plan, snapshot, query = case(10000, layout)
        for cap in (512, 10000):
            budget = fleet.Budget(prom_requests=cap)
            jobs = fleet.prepare(plan, budget.size)[1]
            preview = inventory.preview(plan, jobs, budget, None, snapshot)
            s = fleet.inspect_fleet(plan, budget=budget, snapshot=snapshot, trusted_prom=True, fetch=query)
            assert preview.get("over_budget", 0) == s["target_metric_pairs"]["not_queried"]
            assert sum(s["sample_outcomes"].values()) == 80000
            assert s["signal_nodes"] == int(layout != "unique" or cap == 10000)
            print(layout, cap, s["coverage"], s["target_metric_pairs"], s["signal_nodes"], len(batch.encode(s)))
