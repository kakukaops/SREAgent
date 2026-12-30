"""Offline replay and point lookup for synthetic DAGs."""
import argparse
import json
from pathlib import Path

from .model import diagnose
from .simulate import CASES, simulate, topology

DEFAULT = Path(".sre-demo/step-trace")


def read(root, step):
    return json.loads((root / f"{step}.json").read_text())


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    tmp.replace(path)


def run(root, domains=32, width=256, rank="0"):
    root.mkdir(parents=True, exist_ok=True)
    topo = topology(domains, width)
    if rank not in topo["ranks"]:
        raise ValueError("rank outside topology")
    base = simulate(topo, 0)
    save(root/"0.json", base)
    report = {"ranks": len(topo["ranks"]), "activities": len(base["events"]),
              "domains": domains, "width": width, "results": {}}
    for i, case in enumerate(CASES):
        steps = [2*i+1, 2*i+2]
        for step in steps:
            save(root/f"{step}.json", simulate(topo, step, case, rank))
        result = diagnose(base, (read(root, step) for step in steps))
        report["results"][case] = dict(result, steps=steps)
        print(case, result["verdict"], result["target"], result.get("step_ms", "-"), flush=True)
    save(root/"report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT)
    parser.add_argument("--domains", type=int, default=32)
    parser.add_argument("--width", type=int, default=256)
    parser.add_argument("--rank", default="0")
    parser.add_argument("--step", type=int)
    parser.add_argument("--event")
    args = parser.parse_args()
    if args.step is None:
        if args.event:
            parser.error("--event requires --step")
        run(args.root, args.domains, args.width, args.rank)
    else:
        trace = read(args.root, args.step)
        print(json.dumps(trace["events"][args.event] if args.event else trace, ensure_ascii=False))
