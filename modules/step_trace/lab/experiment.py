"""Reproduce the multi-microbatch comparison or inspect one saved sparse pair."""
import argparse
import json
from pathlib import Path

from .model import diagnose, summary
from .replay import DEFAULT, save
from .simulate import simulate, topology
from .sparse import analyze, project


def run(root):
    root.mkdir(parents=True, exist_ok=True)
    topo = topology()
    base = simulate(topo, 0, count=3)

    def slow(step):
        return simulate(topo, step, "compute", "4097", count=3, inject_mb=1)

    full = diagnose(base, (slow(i) for i in (20, 40)))
    result = dict(full=full, baseline=summary(base), activities=len(base["events"]), cases={})
    step = slow(40)
    for name, mb, error in (("during", 1, 1), ("after", 2, 1), ("before", 0, 1),
                            ("uncertain", 1, 20), ("missing", 1, 1), ("clock", 1, None)):
        pair = dict(base=project(base, "D16", mb, error),
                    sample=project(step, "D16", mb, error))
        if name == "missing":
            del pair["sample"]["rows"]["4097"]
        path = root/(name+".json")
        save(path, pair)
        result["cases"][name] = analyze(**json.loads(path.read_text()))
    save(root/"results.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pair", type=Path, help="read a saved group pair instead of generating")
    args = parser.parse_args()
    report = analyze(**json.loads(args.pair.read_text())) if args.pair else run(DEFAULT/"sparse")
    print(json.dumps(report, ensure_ascii=False, indent=2))
