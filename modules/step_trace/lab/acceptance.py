"""Run isolated synthetic node triage and build the offline acceptance report."""
import argparse
import json
import math
import random
import subprocess
import sys
from pathlib import Path

from .inject import CASES, cluster, inject

HERE = Path(__file__).parents[1]


def score(key, result):
    truth, selected = set(key["truth"]), set(result["selected"])
    # Set equality uses the offline key. Review readiness is a separate, live decision.
    matched = bool(truth) and selected == truth
    complete = result["status"] == "review" and bool(selected)
    return dict(key, **result, missed=sorted(truth-selected), extra=sorted(selected-truth),
                wait_errors=sorted(set(key["waiting_nodes"]) & selected),
                hits=len(selected & truth), matched=matched, exact=matched and complete,
                unresolved=bool(truth) and not complete)


def quantiles(samples):
    values = sorted(samples)
    return [values[math.ceil(len(values)*q/100)-1] if values else None for q in (50, 95, 99)]


def summary(rows):
    positives = [r for r in rows if r["truth"]]
    negatives = [r for r in rows if not r["truth"]]
    return dict(total=len(rows), positive=len(positives), negative=len(negatives),
                matched=sum(r["matched"] for r in positives),
                exact=sum(r["exact"] for r in positives), unresolved=sum(r["unresolved"] for r in positives),
                negative_errors=sum(bool(r["selected"]) for r in negatives),
                hits=sum(r["hits"] for r in rows), expected=sum(len(r["truth"]) for r in rows),
                proposed=sum(len(r["selected"]) for r in rows), extra=sum(len(r["extra"]) for r in rows),
                wait_errors=sum(len(r["wait_errors"]) for r in rows),
                compute=quantiles(r["elapsed_ms"] for r in rows),
                delay=quantiles(r["list_ms"] for r in positives if r["exact"]))


def safety_checks(row):
    """Flag regressions independently of the measured rates, including unexpected abstention."""
    if row["extra"] or (row["status"] == "review" and not row["exact"]):
        return "错误复核节点或错误闭合"
    if row["details"] > 100 or row["resources"] > 32 or max(row["pages"], default=0) > 8:
        return "查询超限"
    if row["mode"] == "basic":
        if row["selected"]:
            return "无阶段证据仍指向节点"
    elif row["case"] == "too_many" and row["mode"] != "rotate":
        if row["status"] != "partial" or row["hits"] != 8:
            return "超预算范围处理异常"
    elif row["case"] in ("missing", "unbound", "one_step", "no_signal"):
        if row["selected"] or row["status"] != "partial":
            return "缺证降级异常"
    elif row["truth"] and not row["exact"]:
        return "完整输入未找全"
    elif row["case"] in ("shared", "common") and row["status"] != "shared_domain":
        return "共享范围识别异常"
    elif row["case"] == "late" and row["attempts"] != ["partial", "review"]:
        return "晚到证据复判异常"
    elif row["case"] in ("wait", "cp_wait") and not row["waiting"]:
        return "未识别等待者"
    return None


def run_suite(sizes, seeds, cases, modes, per_node=8, mesh_config=None):
    parts = [run_pass(sizes, seeds, cases, batch, per_node, mesh_config)
             for batch in ([m for m in modes if m != "rotate"], [m for m in modes if m == "rotate"]) if batch]
    return dict(parts[0], modes=modes, rows=[row for part in parts for row in part["rows"]])


def run_pass(sizes, seeds, cases, modes, per_node, mesh_config):
    # Fresh interpreter, no fixture files, answer keys, parameters or case IDs in the worker.
    keys, predictions, configurations = [], [], []
    command = [sys.executable, "-m", "modules.step_trace.lab.blind_worker"]
    if modes != ["rotate"]:
        # Preserve the historical fixed-page comparison only in this benchmark.
        command.append("--fixed")
    with subprocess.Popen(command,
                          cwd=HERE.parents[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as worker:
        try:
            for size in sizes:
                mesh = cluster(size, per_node, mesh_config)
                configurations.append(dict(size=size, version=mesh["version"], cp=len(mesh["cp"]),
                                           tp=len(mesh["tp"]), nodes=len({a[1] for a in mesh["assets"]})))
                jobs = [(case, seed, mode) for case in cases for seed in seeds for mode in modes]
                random.Random(73).shuffle(jobs)
                for case, seed, mode in jobs:
                    data, key = inject(mesh, case, seed, existing=mode != "basic")
                    key["mode"] = mode
                    wire = json.dumps(data, separators=(",", ":"), allow_nan=False)
                    worker.stdin.write(wire+"\n")
                    worker.stdin.flush()
                    reply = worker.stdout.readline()
                    if not reply:
                        raise RuntimeError("diagnosis worker stopped before returning evidence")
                    predictions.append(json.loads(reply))
                    keys.append(key)
        finally:
            worker.stdin.close()
        if worker.wait():
            raise RuntimeError("diagnosis worker failed")
    rows = [score(key, result) for key, result in zip(keys, predictions, strict=True)]
    for row in rows:
        row["failure"] = safety_checks(row)
    rows.sort(key=lambda r: (r["size"], r["mode"] == "basic", list(CASES).index(r["case"]), r["seed"]))
    return dict(rows=rows, cases=CASES, configs=configurations, seeds=seeds, modes=modes,
                custom=mesh_config is not None)


def report(data):
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return (HERE / "lab/acceptance.tpl").read_text().replace("__DATA__", encoded.replace("<", r"\u003c"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", nargs="+", type=int, default=[1024, 8192])
    parser.add_argument("--seed", nargs="+", type=int, default=[17, 41, 73, 101, 157])
    parser.add_argument("--case", choices=CASES, nargs="+", default=list(CASES))
    parser.add_argument("--mode", choices=["basic", "existing", "rotate"], nargs="+", default=["existing", "basic", "rotate"])
    parser.add_argument("--mesh", type=Path, help="one complete offline xing_topology configuration")
    parser.add_argument("--per-node", type=int, default=8)
    parser.add_argument("--output", type=Path, default=HERE / "docs/acceptance.html")
    args = parser.parse_args()
    if any(len(set(items)) != len(items) for items in (args.size, args.seed, args.case, args.mode)):
        parser.error("duplicate options would bias the denominators")
    config = json.loads(args.mesh.read_text()) if args.mesh else None
    if config:
        args.size = [config["world_size"]]
    data = run_suite(args.size, args.seed, args.case, args.mode, args.per_node, config)
    args.output.write_text(report(data))
    for size in args.size:
        for mode in args.mode:
            print(size, mode, summary([r for r in data["rows"] if r["size"] == size and r["mode"] == mode]))
    if any(r["failure"] for r in data["rows"]):
        raise SystemExit("acceptance failures; inspect the report")


if __name__ == "__main__":
    main()
