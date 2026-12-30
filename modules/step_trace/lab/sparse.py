"""Bounded group evidence. No full DAG or injection metadata in the analyzer."""
from math import isfinite

from .model import check, prefix, summary


def project(trace, group, mb, error_ms):
    """Offline projection only. Simulated clock bounds do not certify real devices."""
    count = trace["scope"].get("microbatches", 1)
    check(0 <= mb < count, "microbatch")
    members = trace["topology"]["shards"][group]
    rows = {}
    for rank in members:
        event = trace["events"].get(prefix(count, mb)+"backward/"+rank)
        if event:
            rows[rank] = dict(scope=trace["scope"], group=group, step=trace["step"], mb=mb, ready=event["end"],
                              local=event["end"]-event["start"], work=trace["work"][rank],
                              error=error_ms if trace["aligned"] else None)
    return dict(scope=trace["scope"], step=trace["step"], group=group, mb=mb,
                members=members, rows=rows, step_ms=summary(trace)["step_ms"])


def number(v):
    return type(v) in (int, float) and isfinite(v) and v >= 0


def analyze(base, sample):
    result = dict(status="证据不足", rank=None, slow=None)
    try:
        check(base["scope"] == sample["scope"], "identity")
        check(all(base["scope"][k] for k in ("job", "attempt", "generation", "segment")), "scope")
        check(type(base["step"]) is int and type(sample["step"]) is int
              and 0 <= base["step"] < sample["step"], "step")
        check(number(base["step_ms"]) and number(sample["step_ms"]), "job time")
        result["slow"] = sample["step_ms"] - base["step_ms"] > 10
        check(all(base[k] == sample[k] for k in ("members", "group", "mb")), "group or mb")
        check(type(base["mb"]) is int and 0 <= base["mb"] < base["scope"]["microbatches"], "mb")
        members = set(base["members"])
        check(len(members) == len(base["members"]) >= 2, "members")
        for window in (base, sample):
            missing = members - window["rows"].keys()
            if missing:
                return dict(result, status="组内缺样", missing=sorted(missing),
                            missing_step=window["step"])
            check(set(window["rows"]) == members, "unexpected member")
            for row in window["rows"].values():
                check(row["scope"] == window["scope"] and row["group"] == window["group"], "mixed scope")
                check(row["step"] == window["step"] and row["mb"] == window["mb"], "mixed rows")
                check(number(row["work"]) and row["work"] > 0, "work")
                check(number(row["local"]) and number(row["ready"]) and
                      row["local"] <= row["ready"] <= window["step_ms"], "timing")
        rows = sample["rows"]
        if not result["slow"]:
            return dict(result, status="无明显慢步")
        if any(rows[r]["work"] != base["rows"][r]["work"] for r in members):
            return dict(result, status="负载不可比")
        # Device-local duration remains useful without cross-card clock mapping.
        result["local_outliers"] = sorted(
            r for r in members if rows[r]["local"] - base["rows"][r]["local"] > 10)
        if any(not number(row.get("error")) for row in rows.values()):
            return dict(result, status="时钟未知")
        last = max(rows, key=lambda r: rows[r]["ready"])
        gap = rows[last]["ready"] - rows[last]["error"] - max(
            rows[r]["ready"] + rows[r]["error"] for r in members if r != last)
        if gap <= 0:
            return dict(result, status="先后不明")
        delta = rows[last]["local"] - base["rows"][last]["local"]
        return dict(result, status="本段计算候选" if delta > 10 else "仅观察到晚到",
                    rank=last, min_gap_ms=gap, local_delta_ms=delta)
    except (KeyError, ValueError, TypeError, OverflowError, AttributeError) as exc:
        return dict(result, reason=str(exc))
