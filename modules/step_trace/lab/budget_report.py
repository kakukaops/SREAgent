"""Run the same multi-microbatch scenarios through independent projections."""
import json
from pathlib import Path

from .budget import classify, observe
from .hybrid import CASES, build, diagnose
from .simulate import topology

PLANS = (0, 2, 4)
TRIALS = [(case, case, "4097", 2 if case in ("fabric", "unmapped") else 1, 40)
          for case in CASES] + [
    ("other_mb", "compute", "4097", 0, 40),
    ("other_group", "compute", "4113", 1, 40),
    ("other_step", "compute", "4097", 1, 41),
]


def score(full, observation):
    """Count only a matching diagnostic class and object, never just a slow-step flag."""
    if full["delta"] <= 10:
        return "正确排除" if observation["status"] == "无明显慢步" else "误报"
    if observation["target"] is None:
        return "未定界"
    key = full["evidence"][0] if len(full["evidence"]) == 1 else ""
    label = observation["status"]
    expected = {"专家负载变化": ("专家负载变化", key.split("/")[-1]),
                "专家计算候选": ("专家计算候选", key.split("/")[-1]),
                "EP 通信组": ("EP 分发区间", key.split("/")[-1])}
    return "同范围" if expected.get(full["verdict"]) == (label, observation["target"]) else "误判"


def run():
    topo = topology()
    normal = build(topo, "healthy", "4097", count=3)["events"]
    baseline = {n: observe(topo, normal, step=20, points=n) for n in PLANS}
    results = []
    for name, case, target, mb, step in TRIALS:
        trace = build(topo, case, target, count=3, inject_mb=mb)
        full = diagnose(normal, trace)
        row = dict(name=name, full=full, plans=[])
        for n in PLANS:
            record = observe(topo, trace["events"], step=step, points=n)
            answer = classify(baseline[n], record)
            row["plans"].append(dict(answer, score=score(full, answer), events=n*len(record["rows"]),
                                     record=record))
        results.append(row)
        print(name, len(normal), full["step"], full["verdict"],
              [r["status"] for r in row["plans"]], flush=True)
        del trace
    return dict(base=baseline, results=results, activities=len(normal))


if __name__ == "__main__":
    here = Path(__file__).parents[1]
    raw = json.dumps(run(), ensure_ascii=False, separators=(",", ":"))
    (here/"docs/budget.html").write_text((here/"lab/budget.tpl").read_text().replace("__DATA__", raw))
