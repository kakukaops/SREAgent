"""Offline two-stage collective experiment. All times in aligned milliseconds."""
from statistics import median


def parents(rows, row, group):
    return [r for r in rows if r[group] == row[group]]


def diagnose(baseline, sample):
    """Compare matched windows. Never issue an eviction."""
    unknown = ("证据不足", "-")
    if not baseline or not sample:
        return unknown
    reference = baseline[0]
    identity = ("rank", "node", "rs", "ar", "attempt", "segment")
    def layout(rows):
        return sorted(tuple(r[k] for k in identity) for r in rows)
    try:
        if len(reference) != 4 or len({r["rank"] for r in reference}) != 4:
            return unknown
        for rows in baseline + sample:
            if layout(rows) != layout(reference) or len({r["step"] for r in rows}) != 1:
                return unknown
            for r in rows:
                if not r["aligned"] or not (0 <= r["input"] <= r["ready"] <= r["rs_end"]
                                             <= r["join"] <= r["ar_end"] <= r["end"]):
                    return unknown
                if r["join"] != max(r["rs_end"], r["tail_end"]):
                    return unknown
                for group, start in (("rs", "ready"), ("ar", "join")):
                    peers = parents(rows, r, group)
                    if len(peers) != 2 or max(p[start] for p in peers) > r[group+"_end"]:
                        return unknown
        if len({rows[0]["step"] for rows in baseline + sample}) != len(baseline + sample):
            return unknown
        normal = median(max(r["end"] for r in rows) for rows in baseline)
        decisions = []
        for rows in sample:
            finish = max(r["end"] for r in rows)
            if finish <= normal + 10:
                decisions.append(("正常", "-"))
                continue
            # Trace backwards only through dependencies that gate completion.
            found = set()
            def visit(r, phase):
                base = [p for window in baseline for p in window if p["rank"] == r["rank"]]
                def excess(fn):
                    return fn(r) - median(fn(p) for p in base) > 10
                if phase == "end":
                    if excess(lambda p: p["end"] - p["ar_end"]):
                        found.add(("更新阶段", r["node"]))
                    visit(r, "ar")
                elif phase in ("rs", "ar"):
                    key = "ready" if phase == "rs" else "join"
                    peers = parents(rows, r, phase)
                    last = max(p[key] for p in peers)
                    spans = [p[phase+"_end"] - max(q[key] for q in parents(w, p, phase))
                             for w, p in zip(baseline, base)]
                    if r[phase+"_end"] - last > median(spans) + 10:
                        found.add(("通信域", r[phase]))
                    for p in peers:
                        if p[key] == last:
                            visit(p, key)
                elif phase == "join":
                    if r["join"] == r["rs_end"]:
                        visit(r, "rs")
                    if r["join"] == r["tail_end"]:
                        if excess(lambda p: p["tail_end"] - p["ready"]):
                            found.add(("尾部计算", r["node"]))
                        visit(r, "ready")
                else:
                    if excess(lambda p: p["input"]):
                        found.add(("输入路径", r["node"]))
                    if excess(lambda p: p["ready"] - p["input"]):
                        if any(p["work"] != r["work"] for p in base):
                            found.add(("负载不可比", "-"))
                        else:
                            found.add(("节点复核" if r["device_alarm"] else "计算候选", r["node"]))
            for r in rows:
                if r["end"] == finish:
                    visit(r, "end")
            decisions.append(next(iter(found)) if len(found) == 1 else ("多因或未知", "-"))
        if len(sample) < 3 or len(set(decisions)) != 1:
            return unknown
        return decisions[0]
    except (KeyError, TypeError, ValueError):
        return unknown
