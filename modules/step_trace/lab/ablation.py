"""Paired, isolated experiments on existing synthetic telemetry. No device access."""
import argparse
import json
import random
import subprocess
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .acceptance import HERE, score
from .inject import CASES, cluster, inject
from .scale_check import compare

SEEDS = (17, 41, 73, 101, 157)
DROPS = {
    "duration": "全局更新耗时", "layout": "同角色分组", "inventory": "事故绑定",
    "progress": "同步前进度", "phases": "全部阶段明细", "work": "工作量",
    "compute": "计算阶段", "host": "主机阶段", "data": "取数阶段",
    "frequency": "NPU 频率", "pressure": "CPU 压力", "storage": "读盘时延",
    "operations": "通信组就绪与传输",
}
COLUMNS = {"compute": 0, "host": 1, "data": 2, "work": 3}
LOSS = (1, 5, 10, 20)
DELAYS = (2500, 6500, 7000)
# Three bits ordered by Step 6, 7, 8. The full plan also covers the 111 mask.
PLANS = ("full", *DROPS, *(f"mask{i}" for i in range(7)), "recent",
         *(f"delay{i}" for i in DELAYS),
         *(f"{field}{rate}" for field in ("progress", "phase", "recent") for rate in LOSS))
CADENCES = {"每步": (1, 1), "每 2 步采 1 步": (2, 1), "每 3 步采 2 步": (3, 2),
            "每 20 步采 1 步": (20, 1), "每 40 步连采 2 步": (40, 2)}


def cadence(period, width):
    """Count all relative alignments, without treating repeated masks as independent trials."""
    masks = Counter(sum(1 << i for i in range(3) if (offset+i) % period < width)
                    for offset in range(period))
    return {"full" if mask == 7 else f"mask{mask}": count for mask, count in masks.items()}


def project(frame, plan, seed):
    """Filter BEFORE crossing the pipe. Never use an injection key to select measurements."""
    if plan not in PLANS:
        raise ValueError("unknown plan")
    if plan == "full":
        return frame
    if plan in ("progress", "phases", "operations", "layout"):
        return dict(frame, **{plan: []})
    if plan == "duration":
        return dict(frame, durations=[None] * len(frame["times"]))
    if plan == "inventory":
        return dict(frame, inventory=[None] * len(frame["inventory"]))
    if plan in ("frequency", "pressure", "storage"):
        return dict(frame, **{plan: None})
    if plan.startswith("delay"):
        return dict(frame, detail_delay_ms=max(int(plan[5:]), frame["detail_delay_ms"]))
    if plan in COLUMNS:
        index = COLUMNS[plan]
        return dict(frame, phases=[[v[:index]+[None]+v[index+1:] if v else None for v in rows]
                                   for rows in frame["phases"]])
    if plan.startswith("mask"):
        mask = int(plan[-1])
        return dict(frame, progress=[row[:5]+[v if mask & (1 << i) else None for i, v in enumerate(row[5:])]
                                     for row in frame["progress"]],
                    phases=[[v if mask & (1 << i) else None for i, v in enumerate(row)] for row in frame["phases"]])
    # Keep the same loss pattern when changing rates and when limiting retained history.
    rng = random.Random(seed)
    if plan.startswith("progress"):
        rate = int(plan[8:])/100
        return dict(frame, progress=[row[:5]+[None if rng.random() < rate else v for v in row[5:]]
                                     for row in frame["progress"]])
    recent = plan.startswith("recent")
    rate = int(plan.removeprefix("recent" if recent else "phase") or 0)/100
    return dict(frame, phases=[[None if rng.random() < rate or (recent and i == 0) else v
                                for i, v in enumerate(row)] for row in frame["phases"]])


def measure(job):
    size, seed, cases, plans = job
    mesh = cluster(size)
    keys, predictions = [], []
    with subprocess.Popen([sys.executable, "-m", "modules.step_trace.lab.blind_worker"], cwd=HERE.parents[1],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
        try:
            for case in cases:
                frame, key = inject(mesh, case, seed)
                for plan in plans:
                    data = project(frame, plan, seed)
                    worker.stdin.write(json.dumps(data, separators=(",", ":"), allow_nan=False).encode()+b"\n")
                    worker.stdin.flush()
                    reply = worker.stdout.readline()
                    if not reply:
                        raise RuntimeError("incomplete blind replay")
                    predictions.append(json.loads(reply))
                    keys.append((plan, key))
        finally:
            worker.stdin.close()
        if worker.wait():
            raise RuntimeError("blind worker failed")
    rows = []
    for (plan, key), result in zip(keys, predictions, strict=True):
        row = score(key, result)
        rows.append(dict(size=size, plan=plan, seed=seed, case=key["case"], exact=row["exact"],
                         targets=len(key["truth"]), hits=row["hits"], extra=len(row["extra"]),
                         unresolved=row["unresolved"], status=row["status"], attempts=len(row["attempts"]),
                         wait=bool(row["waiting"]), shared=bool(row["shared"]), common=bool(row["common"]),
                         confirmed=row["baseline"] == "confirmed", records=row["detail_total"]))
    return rows


def run(sizes=(1024, 8192), seeds=SEEDS, workers=4):
    jobs = [(size, seed, list(CASES), PLANS) for size in sizes for seed in seeds]
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for job, batch in zip(jobs, pool.map(measure, jobs), strict=True):
            print("Completed", job[:2], len(batch), flush=True)
            rows.extend(batch)
    return rows


def summarize(rows, reference):
    def count(field):
        return sum(r[field] for r in rows)

    positive = sum(bool(r["targets"]) for r in rows)
    # Retained counts also allow re-scoring archived runs without querying any backend.
    def matches(row):
        return 0 < row["targets"] == row["hits"] and row["extra"] == 0

    matched = sum(matches(r) for r in rows)
    failed = [r for r in rows if r["status"] == "review" and not r["exact"]]
    changes = Counter()
    for row in rows:
        before = reference[row["case"], row["seed"]]
        if matches(before) and not matches(row):
            changes[row["case"]] += 1
    return dict(n=len(rows), positive=positive, matched=matched, exact=count("exact"), hits=count("hits"), expected=count("targets"),
                missed=count("targets")-count("hits"), extra=count("extra"), unresolved=count("unresolved"),
                negative_errors=sum(not r["targets"] and r["extra"] > 0 for r in rows),
                wrong_review=len(failed), confirmed=count("confirmed"), returned=count("records"),
                retries=count("attempts")-len(rows), lost=dict(changes),
                wait=sum(r["wait"] for r in rows if r["case"] in ("wait", "cp_wait")),
                shared=sum(r["shared"] for r in rows if r["case"] == "shared"),
                common=sum(r["common"] for r in rows if r["case"] == "common"))


def aggregate(rows):
    """Require a complete paired grid, keeping no-result episodes in every denominator."""
    sizes = sorted({r["size"] for r in rows})
    seeds = sorted({r["seed"] for r in rows})
    wanted = {(case, seed) for case in CASES for seed in seeds}
    if not sizes or len(rows) != len(sizes)*len(wanted)*len(PLANS):
        raise ValueError("unexpected experiment size")
    results = {}
    for size in sizes:
        subset = [r for r in rows if r["size"] == size]
        ref = {(r["case"], r["seed"]): r for r in subset if r["plan"] == "full"}
        if set(ref) != wanted:
            raise ValueError("incomplete reference")
        stats = {}
        for plan in PLANS:
            group = [r for r in subset if r["plan"] == plan]
            if len(group) != len(wanted) or {(r["case"], r["seed"]) for r in group} != wanted:
                raise ValueError("duplicate or unpaired measurements")
            if any(ref[r["case"], r["seed"]]["targets"] != r["targets"] for r in group):
                raise ValueError("truth changed between conditions")
            stats[plan] = summarize(group, ref)
        results[size] = stats
    return dict(total=len(rows), seeds=seeds, cases=CASES, drops=DROPS, sizes=sizes, loss=LOSS, delays=DELAYS,
                stats=results, cadence={name: cadence(*params) for name, params in CADENCES.items()})


def build(rows, output):
    data = aggregate(rows)
    data["scale_checks"] = compare()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    output.write_text((HERE / "lab/ablation.tpl").read_text().replace("__DATA__", payload))
    if any(s["extra"] or s["wrong_review"] for group in data["stats"].values() for s in group.values()):
        raise SystemExit("unsafe review result; inspect the report")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, default=HERE / "docs/ablation.html")
    args = parser.parse_args()
    if not 1 <= args.workers <= 10:
        parser.error("workers must be between 1 and 10")
    build(run(workers=args.workers), args.output)


if __name__ == "__main__":
    main()
