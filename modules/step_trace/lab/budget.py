"""Bounded EP observations. This analyzer never receives a complete event graph."""
from .hybrid import groups
from .model import check
from .sparse import analyze, number


def observe(topo, events, *, step, points, anchor="4097", mb=1, layer=2, error=1, period=20):
    """Project synthetic timestamps, in ms. Sampling choices are independent of injection."""
    check(points in (0, 2, 4) and type(period) is int and period > 0, "plan")
    record = dict(step=step, step_ms=max(events["update/"+r].end for r in topo["ranks"]),
                  points=points, rows={})
    if not points or step % period:
        return record
    tiles = groups(topo)
    leader, members = next((g, rs) for (axis, g), rs in tiles.items() if axis == "ep" and anchor in rs)
    suffix = f"mb{mb}/{layer}/"
    scope = dict(job="hybrid-lab", attempt="1", generation="sim-v1",
                 segment=f"expert/layer{layer}/op0", microbatches=3)
    record.update(scope=scope, group=leader, members=members, mb=mb)
    for rank in members:
        expert = events["expert/"+suffix+rank]
        row = dict(scope=scope, step=step, group=leader, mb=mb, ready=expert.end,
                   local=expert.end-expert.start, work=expert.work, error=error)
        if points == 4:
            dispatch = events["ep/"+suffix+leader]
            row.update(input=events[dispatch.parents[members.index(rank)]].end,
                       release=events["combine/"+suffix+leader].end)
        record["rows"][rank] = row
    return record


def bounds(window):
    """Bound the residual from the last input to first compute, and last output to release."""
    rows = list(window["rows"].values())
    for r in rows:
        check(all(number(r[k]) for k in ("input", "release", "error")), "missing boundary")
        check(r["input"] <= r["ready"]-r["local"] <= r["ready"] <= r["release"]
              <= window["step_ms"], "ordering")
    def interval(select, field):
        return tuple(select(field(r)+sign*r["error"] for r in rows) for sign in (-1, 1))
    arrivals = interval(max, lambda r: r["input"])
    begin = interval(min, lambda r: r["ready"]-r["local"])
    finish = interval(max, lambda r: r["ready"])
    release = interval(min, lambda r: r["release"])
    return [(end[0]-start[1], end[1]-start[0])
            for start, end in ((arrivals, begin), (finish, release))]


def classify(base, sample):
    result = dict(status="证据不足", target=None)
    try:
        check(number(base["step_ms"]) and number(sample["step_ms"]), "job")
        check(type(base["step"]) is int and type(sample["step"]) is int
              and 0 <= base["step"] < sample["step"], "order")
        points = sample["points"]
        check(points == base["points"] and points in (0, 2, 4), "budget")
        if sample["step_ms"]-base["step_ms"] <= 10:
            return dict(result, status="无明显慢步")
        if not points or not sample["rows"]:
            return dict(result, status="仅确认慢步")
        detail = analyze(base, sample)
        state = detail["status"]
        if state in ("证据不足", "组内缺样", "时钟未知"):
            return dict(result, status=state)
        if points == 4:
            before, now = bounds(base), bounds(sample)
            check(all(hi >= 0 for lo, hi in before+now), "cross-clock order")
        if state == "负载不可比":
            increased = [r for r, row in sample["rows"].items()
                         if row["work"] > base["rows"][r]["work"]]
            if len(increased) == 1:
                return dict(result, status="专家负载变化", target=increased[0])
            return dict(result, status="负载不可比")
        if state == "本段计算候选" and detail["local_outliers"] == [detail["rank"]]:
            return dict(result, status="专家计算候选", target=detail["rank"])
        if points == 4 and not detail["local_outliers"]:
            increases = [a[0]-b[1] for a, b in zip(now, before)]
            if increases[0] > 10 and increases[1] <= 10:
                return dict(result, status="EP 分发区间", target=sample["group"],
                            min_delta=increases[0])
        return dict(result, status="组内证据不足")
    except (ValueError, TypeError, KeyError, OverflowError):
        return result
