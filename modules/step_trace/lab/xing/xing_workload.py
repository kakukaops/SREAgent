"""Offline MoE compute comparison using exact, per-rank healthy token strata."""
from collections import defaultdict
from statistics import median

from .xing_window import WORK, number, require

CONTEXT = tuple(k for k in WORK if k != "expert_tokens")
TIMES = ("compute_ms", "progress_ms", "upstream_wait_ms")


def policy_for(config):
    options = config["workload"]
    require(isinstance(options, dict) and not set(options) - {"min_history", "reference_tokens"},
            "invalid workload policy")
    minimum = options.get("min_history", 5)
    ref = options.get("reference_tokens")
    require(type(minimum) is int and minimum >= 5, "at least five healthy observations per load")
    require(ref is None or type(ref) is int and ref > 0, "invalid reference token count")
    return dict(min_history=minimum, reference_tokens=ref)


def summarize(rows, floor, factor):
    summary = {}
    for field in TIMES:
        values = [p[field] for p in rows]
        center = median(values)
        mad = median(abs(x - center) for x in values)
        summary[field] = (center, max(floor, factor * 1.4826 * mad))
    return summary


def evaluate(w, rows, baseline, policy, floor, factor):
    """One operation, one rank. Never substitute another step's observed timeline."""
    if w.get("expert_tokens_scope") != "rank_local" or w.get("compute_scope") != "expert":
        return "unverified_scope", [], []
    layouts = [p.get("expert_layout") for p in rows]
    if (not isinstance(layouts[0], str) or layouts[0].strip() in ("", "unknown", "na", "missing")
            or any(x != layouts[0] for x in layouts)):
        return "unverified_layout", [], []
    if len({tuple(p[k] for k in CONTEXT) for p in rows}) != 1:
        return "context_changed", [], []
    if any(type(p["expert_tokens"]) is not int or p["expert_tokens"] <= 0 for p in rows):
        return "invalid_tokens", [], []
    if any(not number(p.get(k)) for p in rows for k in TIMES):
        return "missing_phase", [], []

    history = defaultdict(list)
    for p in rows[:baseline]:
        history[p["expert_tokens"]].append(p)
    models = {n: summarize(group, floor, factor) for n, group in history.items()
              if len(group) >= policy["min_history"]}
    ref = policy["reference_tokens"]
    if ref is None:
        largest = max(map(len, history.values()))
        peaks = [n for n in models if len(history[n]) == largest]
        ref = peaks[0] if len(peaks) == 1 else None
    if ref not in models:
        ref = None
    points = []
    for s, p in zip(w["steps"][baseline:], rows[baseline:]):
        n = p["expert_tokens"]
        point = dict(step=s["step_id"], expert_tokens=n, matched_samples=len(history.get(n, [])),
                     observed_ms=p["compute_ms"], reference_tokens=ref)
        points.append(point)
        if n not in models:
            point["state"] = "insufficient_history"
            continue
        model = models[n]
        expected, limit = model["compute_ms"]
        residual = p["compute_ms"] - expected
        progress = p["progress_ms"] - model["progress_ms"][0]
        wait = p["upstream_wait_ms"] - model["upstream_wait_ms"][0]
        point.update(expected_ms=expected, residual_ms=residual, threshold_ms=limit,
                     progress_residual_ms=progress, wait_residual_ms=wait)
        if ref is not None:
            normal, ref_limit = models[ref]["compute_ms"]
            point.update(reference_ms=normal, load_delta_ms=expected-normal,
                         observed_delta_ms=p["compute_ms"]-normal,
                         load_shift=expected-normal >= max(ref_limit, limit))
        if wait >= floor:
            point["state"] = "upstream_wait"
        elif residual >= limit and progress >= model["progress_ms"][1]:
            point["state"] = "affected"
        elif residual < floor and progress < floor:
            point["state"] = "control"
        else:
            point["state"] = "inconsistent"
    states = {p["state"] for p in points}
    state = next(iter(states)) if len(states) == 1 else "inconsistent"
    return state, [p["residual_ms"] for p in points if "residual_ms" in p], points


def interpretation(state, points):
    if state not in ("affected", "control"):
        return state
    if not all("load_shift" in p for p in points):
        return "residual_without_reference" if state == "affected" else "no_reference"
    if all(p["load_shift"] for p in points):
        return "load_and_residual" if state == "affected" else "load_shift"
    return "residual" if state == "affected" else "no_repeated_shift"


def ep_distribution(windows, views):
    """Report routing concentration only for complete, externally supplied EP groups."""
    output = []
    for w in windows:
        if w["axis"] != "ep":
            continue
        entry = dict(window=w["id"], group=w["scope"]["group_id"])
        output.append(entry)
        view = views["ep"]
        if view["source"] != "provided" or w.get("expert_tokens_scope") != "rank_local":
            entry["status"] = "unverified_group_or_counts"
            continue
        ranks = set(view["members"][entry["group"]])
        points = []
        for step in w["steps"]:
            counts = {p["rank"]: p.get("expert_tokens") for p in step["rows"]}
            if set(counts) != ranks or any(type(x) is not int or x < 0 for x in counts.values()):
                entry["status"] = "incomplete_counts"
                break
            total = sum(counts.values())
            peak = max(counts.values())
            points.append(dict(step=step["step_id"], kind=step["kind"], total=total,
                               peak=peak, max_over_mean=peak*len(counts)/total if total else None,
                               peak_ranks=[r for r, n in counts.items() if n == peak] if total else []))
        else:
            entry.update(status="observed", points=points)
    return output
