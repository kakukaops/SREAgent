"""Example of a plan with no user threshold declarations. No backend access."""
from collections import defaultdict
import json

from ..src import batch, policy, rules
from ..src.inspection_catalog import SCOPES


def entry():
    fields = rules.ERRORS | rules.HEALTH | policy.BUILTIN.keys()
    dependencies = {policy.DEPENDENCIES[n] for n in fields if n in policy.DEPENDENCIES}
    dependencies.update(rules.RATIOS[n][0] for n in fields if n in rules.RATIOS)
    groups = defaultdict(list)
    example = dict(node_uid="node-a", vdie_id="0", id="training", device="eth0",
                   mountpoint="/training", switch_uid="switch-a", port="p1")
    for name in sorted(fields | dependencies):
        keys = SCOPES[batch.METRICS[name].scope][1]
        groups[keys].append(name)
    plan = dict(inspection_id="builtin-demo", cluster_id="lab", source="synthetic",
                start_ms=1767225600000, end_ms=1767225900000, max_gap_ms=15000, groups=[])
    for keys, metrics in groups.items():
        plan["groups"].append(dict(metrics=metrics, inventory=[{k:example[k] for k in keys.split(",")}]))
    return dict(plan=plan, users=["operator"], budget={}, verified_prom=False)


if __name__ == "__main__":
    print(json.dumps(dict(namespace="training", plans=[entry()]), indent=2))
