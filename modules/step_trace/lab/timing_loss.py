"""Offline identifiability experiment for the existing synthetic prefetch case only."""
from copy import deepcopy
from statistics import median

from modules.step_trace.lab.xing.xing_dependency import trace
from .bucket_replay import observation, project


def scenario(end, release):
    cfg, window, events = observation("prefetch")
    batch = project(window, events, cfg["version"])
    for op in batch["windows"]:
        for step in op["steps"]:
            incident = step["kind"] == "incident"
            for row in step["rows"]:
                if op["id"] == "op4":
                    if incident:
                        row["end_ms"] = end
                    # Synthetic start at local readiness, not a transfer estimate.
                    row["comm_ms"] = row["end_ms"] - row["ready_ms"]
                elif op["id"] == "op0" and row["rank"] == 10 and incident:
                    row["release_ms"] = release
                    row["upstream_wait_ms"] = release - row["need_ms"]
    return cfg, batch


def without(batch, *fields):
    reduced = deepcopy(batch)
    for op in reduced["windows"]:
        for step in op["steps"]:
            for row in step["rows"]:
                for field in fields:
                    row.pop(field, None)
    return reduced


def stops(cfg, batch):
    return [(p["stop"], [n["rank"] for n in p["path"]]) for p in trace(cfg, batch)["paths"]]


def fixture_bounds(cfg, batch):
    """Only for validated synthetic inputs with a single verified blocking edge.
    R <= E <= L. Bound growth in E-N and E-R; never substitute L for E.
    """
    if stops(cfg, batch) != [("missing_timing", [10])] * 2:
        raise ValueError("expected only missing end in the two fixture steps")
    ops = {w["id"]: w for w in batch["windows"]}
    base_upper, result = [], []
    for c, p in zip(ops["op0"]["steps"], ops["op4"]["steps"], strict=True):
        consumer = next(r for r in c["rows"] if r["rank"] == 10)
        rows = p["rows"]
        if (c["step_id"] != p["step_id"] or c["kind"] != p["kind"]
                or not consumer["single_dependency"] or consumer["producer_id"] != "op4"
                or {str(r["rank"]) for r in rows} != set(ops["op4"]["nodes"])
                or any(r["clock_id"] != consumer["clock_id"] for r in rows)):
            raise ValueError("fixture edge not comparable")
        low = max(r["ready_ms"] - r["error_ms"] for r in rows)
        high = max(r["ready_ms"] + r["error_ms"] for r in rows)
        err = consumer["error_ms"]
        need, release = consumer["need_ms"], consumer["release_ms"]
        if low <= need + err or high > release - err:
            raise ValueError("fixture order not proven")
        if c["kind"] == "healthy":
            base_upper.append(release + err - (need - err))
        else:
            result.append((round(low - (need + err) - median(base_upper), 6),
                           round(release + err - low, 6)))
    return result


if __name__ == "__main__":
    for end, release in [(105, 112), (112, 112), (103, 103)]:
        cfg, batch = scenario(end, release)
        slim = without(batch, "comm_ms", "end_ms")
        print(end, release, stops(cfg, batch), stops(cfg, slim), fixture_bounds(cfg, slim))
