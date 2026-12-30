"""Generate a compact offline view from full synthetic DAGs."""
import json
from pathlib import Path

from .hybrid import CASES, build, diagnose, groups
from .simulate import topology


def extract(topo, sample, target):
    binding = topo["ranks"][target]
    domain, pos = binding["domain"], binding["position"]
    members = {axis: (leader, rs) for (axis, leader), rs in groups(topo).items() if target in rs}
    rows = []
    for key, event in sample["events"].items():
        kind, *_, owner = key.split("/")
        if kind == "launch":
            continue
        if kind in ("ag", "rs", "weights"):
            group = topo["shards"][domain]
            selected = domain
        elif kind == "ar":
            group = topo["copies"][pos]
            selected = pos
        elif kind in ("cp", "tp", "ep", "combine"):
            selected, group = members["ep" if kind == "combine" else kind]
        else:
            selected, group = target, [target]
        if owner == selected:
            rows.append(dict(key=key, a=event.start, b=event.end, work=event.work,
                             deps=event.parents, members=group))
    return rows


def report():
    topo, target = topology(), "4097"
    ref = build(topo, "healthy", target)
    results = {}
    for case in CASES:
        sample = ref if case == "healthy" else build(topo, case, target)
        result = diagnose(ref["events"], sample)
        results[case] = dict(result, rows=extract(topo, sample, target))
        print(case, len(sample["events"]), result, flush=True)
        del sample
    return results


if __name__ == "__main__":
    here = Path(__file__).parents[1]
    template = (here/"lab/hybrid.tpl").read_text()
    text = template.replace("__DATA__", json.dumps(report(), ensure_ascii=False, separators=(",", ":")))
    (here/"docs/hybrid.html").write_text(text)
