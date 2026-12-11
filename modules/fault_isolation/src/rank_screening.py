"""Find persistent pre-synchronization regressions among comparable ranks."""
import math
from collections import defaultdict
from statistics import median

from modules.fault_isolation.src.fault_isolation import step_key

MIN_BASELINE = 5
MIN_PEERS = 8
MIN_COVERAGE = 0.90
SHORTLIST_LIMIT = 8
DISPLAY_STEPS = 12
DISPLAY_RANKS = 1536


def screen_ranks(layout, expected_ranks, healthy, incident_steps, timestamps, series, *, visualization=False):
    cohorts = {}
    for group in layout:
        role, group_id = group["role"], group["group_id"]
        if not all(isinstance(value, str) and value for value in (role, group_id)):
            raise ValueError("missing rank cohort identity")
        for rank in group["members"]:
            if type(rank) is not int or rank < 0 or rank in cohorts:
                raise ValueError("invalid or duplicate rank in layout")
            cohorts[rank] = role, group_id
    if not cohorts or set(cohorts) != set(expected_ranks):
        raise ValueError("rank layout does not cover expected ranks")

    baseline_times = {timestamps[step_key(row["step_id"])] for row in healthy}
    incident_times = {timestamps[step]: step for step in incident_steps}
    samples = timing_samples(series, cohorts, baseline_times | incident_times.keys())
    display_steps = incident_steps[-DISPLAY_STEPS:]
    captured = set(display_steps)

    peers = defaultdict(list)
    ranks_with_samples = 0
    for rank, values in samples.items():
        history = [values[millis] for millis in baseline_times if millis in values]
        if len(history) < MIN_BASELINE:
            continue
        current = [(step, values[millis]) for millis, step in incident_times.items() if millis in values]
        if len(current) >= 2:
            ranks_with_samples += 1
        expected = median(history)
        for step, value in current:
            extra = value - expected
            peers[cohorts[rank], step].append((rank, extra / expected, expected, value))

    group_sizes = defaultdict(int)
    for cohort in cohorts.values():
        group_sizes[cohort] += 1
    findings = defaultdict(list)
    compared = defaultdict(set)
    models = {}
    for (cohort, step), rows in peers.items():
        if len(rows) < max(MIN_PEERS, math.ceil(MIN_COVERAGE * group_sizes[cohort])):
            continue
        center = median(residual for _, residual, _, _ in rows)
        noise = median(abs(residual - center) for _, residual, _, _ in rows)
        relative_limit = max(0.03, 6 * 1.4826 * noise)
        for rank, residual, expected, value in rows:
            compared[rank].add(step)
            excess = min(residual, residual - center)
            hit = excess >= relative_limit and excess * expected >= 5
            if step in captured:
                models.setdefault(rank, {})[step] = (value, expected, center, noise,
                                                     excess * expected, max(5, relative_limit * expected), hit)
            if hit:
                findings[rank].append((step, excess * expected))

    comparable = sum(len(steps) >= 2 for steps in compared.values())
    candidates = []
    for rank, hits in findings.items():
        if len(hits) < 2:
            continue
        role, group_id = cohorts[rank]
        candidates.append({"rank": rank, "role": role, "group_id": group_id,
                           "first_detected_step": str(min(step for step, _ in hits)),
                           "supporting_steps": sorted(step for step, _ in hits),
                           "peer_adjusted_extra_ms": round(median(extra for _, extra in hits), 3)})
    candidates.sort(key=lambda row: (-row["peer_adjusted_extra_ms"], row["rank"]))
    sufficient = comparable >= math.ceil(MIN_COVERAGE * len(cohorts))
    shortlist = candidates[:SHORTLIST_LIMIT] if sufficient else []
    for item in shortlist:
        item["step_evidence"] = evidence_points(models.get(item["rank"], {}))
    result = {
        "status": ("candidates" if candidates else "no_localized_regression") if sufficient else "insufficient_coverage",
        "expected_ranks": len(cohorts),
        "ranks_with_samples": ranks_with_samples,
        "comparable_ranks": comparable,
        "fully_compared_ranks": sum(len(steps) == len(incident_steps) for steps in compared.values()),
        "baseline_steps": len(baseline_times),
        "incident_steps": list(incident_steps),
        "candidate_count": len(candidates) if sufficient else 0,
        "shortlist": shortlist,
    }
    if visualization:
        priority = [item["rank"] for item in shortlist]
        shown = set((priority + sorted(set(cohorts) - set(priority)))[:DISPLAY_RANKS])
        groups = defaultdict(list)
        for rank in sorted(shown):
            points = models.get(rank, {})
            groups[cohorts[rank]].append([rank, [
                round(points[step][4], 2) if step in points else None for step in display_steps
            ], [step for step in display_steps if step in points and points[step][-1]], bool(findings.get(rank))])
        result["visualization"] = {"steps": display_steps, "shown_ranks": len(shown),
                                   "groups": [{"role": role, "group_id": group, "rows": rows}
                                              for (role, group), rows in sorted(groups.items())]}
    return result


def timing_samples(series, cohorts, wanted, *, allow_zero=False):
    samples = {}
    for row in series:
        labels = row["metric"]
        rank = int(labels["rank"])
        if rank not in cohorts or cohorts[rank] != (labels["role"], labels["group_id"]) or rank in samples:
            raise ValueError("unexpected rank or ambiguous rank series")
        values = {}
        for sample_time, raw in row["values"]:
            millis = round(sample_time * 1000)
            if millis not in wanted:
                continue
            value = float(raw) * 1000
            if millis in values or not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
                raise ValueError("invalid rank timing sample")
            values[millis] = value
        samples[rank] = values
    return samples


def evidence_points(points):
    return [{"step": step, "actual_ms": round(value, 3), "baseline_ms": round(expected, 3),
             "peer_median_percent": round(center * 100, 4), "peer_mad_percent": round(noise * 100, 4),
             "screening_excess_ms": round(excess, 3), "threshold_ms": round(limit, 3), "hit": hit}
            for step, (value, expected, center, noise, excess, limit, hit) in sorted(points.items())]


def add_wait_comparison(plot, shortlist, layout, healthy, timestamps, progress, waits):
    """Select an observed non-hit rank with repeated excess wait for display only."""
    cohorts = {rank: (group["role"], group["group_id"]) for group in layout for rank in group["members"]}
    steps = plot["steps"]
    baseline_times = {timestamps[step_key(row["step_id"])] for row in healthy}
    wanted = baseline_times | {timestamps[step] for step in steps}
    values = timing_samples(waits, cohorts, wanted, allow_zero=True)
    progress_values = timing_samples(progress, cohorts, wanted)
    controls = []
    for group in plot["groups"]:
        for rank, deviations, _, any_hit in group["rows"]:
            if any_hit or sum(value is not None for value in deviations) < 2:
                continue
            samples = values.get(rank, {})
            history = [samples[millis] for millis in baseline_times if millis in samples]
            if len(history) < MIN_BASELINE:
                continue
            expected = median(history)
            measured = [samples.get(timestamps[step]) for step in steps]
            excesses = [actual - expected for actual in measured if actual is not None]
            if sum(extra >= 5 for extra in excesses) < 2:
                continue
            same_group = bool(shortlist and cohorts[rank] == (shortlist[0]["role"], shortlist[0]["group_id"]))
            controls.append((same_group, median(excesses), -rank))
    if not controls:
        plot["wait_comparison"] = {"status": "no_wait_control"}
        return
    _, _, negative_rank = max(controls)
    control_rank = -negative_rank

    def trace(rank, label, baseline_ms):
        wait = values.get(rank, {})
        progress_row = progress_values.get(rank, {})
        wait_history = [wait[millis] for millis in baseline_times if millis in wait]
        return {"rank": rank, "label": label, "role": cohorts[rank][0], "group_id": cohorts[rank][1],
                "progress_baseline_ms": round(baseline_ms, 3),
                "wait_baseline_ms": round(median(wait_history), 3) if len(wait_history) >= MIN_BASELINE else None,
                "progress_ms": [progress_row.get(timestamps[step]) for step in steps],
                "wait_ms": [wait.get(timestamps[step]) for step in steps]}

    history = [progress_values[control_rank][millis] for millis in baseline_times
               if millis in progress_values[control_rank]]
    rows = [trace(control_rank, "等待对照", median(history))]
    if shortlist:
        candidate = shortlist[0]
        candidate_history = [progress_values[candidate["rank"]][millis] for millis in baseline_times
                             if millis in progress_values[candidate["rank"]]]
        rows.insert(0, trace(candidate["rank"], "首选候选", median(candidate_history)))
    plot["wait_comparison"] = {"status": "available", "series": rows}
