"""Expose persisted A3 rank screening evidence to the replay Prometheus."""
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from modules.observability.src.metric_names import RANK_EVIDENCE_PREFIX as PREFIX
RECENT = 10


def collect(database, namespace):
    if not database:
        return ""
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    if not Path(database).exists():
        return ""
    query = """SELECT request, result FROM fault_investigations
               WHERE namespace=? AND origin='alert' AND status='completed'
                 AND json_extract(request,'$.cluster_id')='synthetic-a3'
                 AND json_extract(request,'$.run_id')='a3-live'
                 AND json_type(result,'$.diagnosis.rank_visualization')='object'
               ORDER BY created_at DESC LIMIT ?"""
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        rows = db.execute(query, (namespace, RECENT)).fetchall()
    metrics = defaultdict(list)
    seen = set()
    for request, result in rows:
        identity = json.loads(request)
        diagnosis = json.loads(result)["diagnosis"]
        attempt = identity["attempt_id"]
        if attempt in seen:
            continue
        seen.add(attempt)
        plotting = diagnosis["rank_visualization"]
        report = diagnosis["report"]["diagnosis"]
        for name, labels, value in points(plotting, report):
            tags = {"attempt": attempt, "namespace": namespace, **labels}
            rendered = ",".join(f"{key}={json.dumps(str(value), ensure_ascii=False)}" for key, value in tags.items())
            metrics[name].append(f"{PREFIX}{name}{{{rendered}}} {value}")
    return "".join(f"# TYPE {PREFIX}{name} gauge\n" + "\n".join(series) + "\n"
                   for name, series in metrics.items())


def points(plot, report):
    screening = report["rank_screening"]
    status = {"candidates": "已筛出候选", "no_localized_regression": "未观察到局部拖尾",
              "insufficient_coverage": "覆盖不足"}.get(screening["status"], screening["status"])
    for item, key in (("作业预期 rank", "expected_ranks"), ("可比 rank", "comparable_ranks"),
                      ("候选 rank", "candidate_count")):
        yield "summary", {"item": item, "status": status}, screening[key]

    shortlist = screening["shortlist"]
    placement = {item.get("rank"): item for item in report.get("candidates", [])}
    lead = shortlist[0] if shortlist else None
    asset = placement.get(lead["rank"], {}) if lead else {}
    conclusion = {
        "candidates": "发现反复拖尾的 rank。设备级原因需结合旁证核实。",
        "no_localized_regression": "未发现达到筛查条件的局部拖尾。可结合等待或组级证据继续排查。",
        "insufficient_coverage": "可比样本不足，暂不能确认或排除局部拖尾。",
    }.get(screening["status"], status)
    if screening["status"] == "candidates" and screening["comparable_ranks"] < screening["expected_ranks"]:
        conclusion = "可比成员中发现反复拖尾的 rank。仍有成员缺证，整体范围未闭合。"
    incident_steps = screening.get("incident_steps") or plot["steps"]
    yield "conclusion", {
        "conclusion": conclusion,
        "window": f"Step {incident_steps[0]}–{incident_steps[-1]}",
        "counts": f'{screening["comparable_ranks"]} / {screening["expected_ranks"]}',
        "candidates": screening["candidate_count"],
        "lead_rank": f'Rank {lead["rank"]}' if lead else "—",
        "hit_steps": "、".join(map(str, lead["supporting_steps"])) if lead else "—",
        "asset": f'{asset["node"]} / {asset["physical_npu"].rsplit("/", 1)[-1]}'
                 if asset.get("node") and asset.get("physical_npu") else "待核实" if lead else "—",
    }, 1

    steps = plot["steps"]
    for group in plot["groups"]:
        cohort = group["group_id"]
        maximum = [None] * len(steps)
        available = [0] * len(steps)
        for rank, values, _, *_ in group["rows"]:
            for index, (step, value) in enumerate(zip(steps, values)):
                tags = {"scope": cohort, "row": f"rank {rank:04d}", "step": step}
                yield "coverage", tags, 100 * int(value is not None)
                if value is not None:
                    yield "heat", tags, value
                    available[index] += 1
                    previous = maximum[index]
                    maximum[index] = value if previous is None else max(previous, value)
        for step, value, count in zip(steps, maximum, available):
            tags = {"scope": "all", "row": cohort, "step": step}
            yield "coverage", tags, round(100 * count / len(group["rows"]), 2)
            if value is not None:
                yield "heat", tags, value

    for item in shortlist:
        rank = item["rank"]
        asset = placement.get(rank, {})
        tags = {"rank": rank, "node": asset.get("node") or "未核实", "npu": asset.get("physical_npu") or "未核实"}
        for point in item["step_evidence"]:
            step = {"step": point["step"], "rank": rank}
            for signal, key in (("实测同步前耗时", "actual_ms"), ("健康中位数", "baseline_ms"),
                                ("筛查偏差", "screening_excess_ms"), ("本步阈值", "threshold_ms")):
                yield "candidate", {**step, "signal": signal}, point[key]
            yield "decision", {**step, **tags, "hit": "命中" if point["hit"] else "未命中",
                               "peer_median": point["peer_median_percent"],
                               "peer_mad": point["peer_mad_percent"]}, point["screening_excess_ms"]

    waits = plot.get("wait_comparison", {})
    wait_status = waits.get("status", "unavailable")
    readable = {"available": "已找到可比对照", "no_wait_control": "没有可比的等待对照",
                "backend_unavailable": "等待指标服务不可用", "invalid_evidence": "等待指标校验失败"}
    yield "wait_status", {"status": readable.get(wait_status, "本次未采集等待指标")}, 1
    for row in waits.get("series", []):
        tags = {"subject": row["label"], "rank": row["rank"]}
        for signal, field, baseline in (("同步前偏差", "progress_ms", "progress_baseline_ms"),
                                        ("等待偏差", "wait_ms", "wait_baseline_ms")):
            if row[baseline] is None:
                continue
            for step, value in zip(steps, row[field]):
                if value is not None:
                    yield "wait", {**tags, "step": step, "signal": f'{row["label"]} rank {row["rank"]} · {signal}'}, round(
                        value - row[baseline], 3)
