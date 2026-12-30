"""Compare two EP observation schedules on the same deterministic synthetic DAGs."""
from itertools import product
from pathlib import Path
import json

from .budget import observe, classify
from .hybrid import build, diagnose
from .simulate import topology
from .model import check

SITES = tuple(product(("4097", "4113"), (1, 2, 0), (2, 1)))


def project(topo, events, site, step):
    rank, mb, layer = site
    obs = observe(topo, events, step=step, points=4, anchor=rank, mb=mb, layer=layer)
    check(len(obs["rows"]) == 4, "incomplete group")
    return obs


def run(domains=32, width=256, sites=SITES):
    """Repeat stationary snapshots at sampled offsets; never merge observations."""
    topo = topology(domains, width)
    normal = build(topo, "healthy", sites[0][0], count=3)["events"]
    schedules = {"fixed": [sites[0]]*len(sites), "rotate": sites}
    controls = {name: [project(topo, normal, site, 20*i)
                       for i, site in enumerate(plan, 1)] for name, plan in schedules.items()}
    results = []
    for target, mb, layer in sites:
        trace = build(topo, "compute", target, count=3, inject_mb=mb, inject_layer=layer)
        full = diagnose(normal, trace)
        check(full["evidence"] == [f"expert/mb{mb}/{layer}/{target}"], "full reference")
        row = dict(rank=target, mb=mb, layer=layer)
        for name, plan in schedules.items():
            hits, errors, cost = [], [], 0
            for i, site in enumerate(plan):
                sample = project(topo, trace["events"], site, 20*(len(sites)+1+i))
                cost += len(sample["rows"])*sample["points"]
                answer = classify(controls[name][i], sample)
                if answer["target"] is None:
                    continue
                correct = (answer["status"] == "专家计算候选" and answer["target"] == target
                           and site[1:] == (mb, layer))
                (hits if correct else errors).append(i+1)
            row[name] = dict(hits=hits, errors=errors, events=cost)
        results.append(row)
        print(target, mb, layer, row["fixed"]["hits"], row["rotate"]["hits"], flush=True)
        del trace
    return results


if __name__ == "__main__":
    here = Path(__file__).parents[1]
    data = json.dumps(run(), separators=(",", ":"))
    (here/"docs/capability.html").write_text((here/"lab/capability.tpl").read_text().replace("__TRIALS__", data))
