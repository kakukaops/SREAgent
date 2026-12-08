"""Find persistent pre-synchronization regressions among comparable ranks."""
import math
from collections import defaultdict
from statistics import median

from modules.fault_isolation.src.fault_isolation import step_key

MIN_BASELINE = 5
MIN_PEERS = 8
MIN_COVERAGE = 0.90
SHORTLIST_LIMIT = 8


def screen_ranks(layout, expected_ranks, healthy, incident_steps, timestamps, series):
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
    wanted = baseline_times | incident_times.keys()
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
            if millis in values or not math.isfinite(value) or value <= 0:
                raise ValueError("invalid rank progress sample")
            values[millis] = value
        samples[rank] = values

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
            peers[cohorts[rank], step].append((rank, extra / expected, expected))

    group_sizes = defaultdict(int)
    for cohort in cohorts.values():
        group_sizes[cohort] += 1
    findings = defaultdict(list)
    compared = defaultdict(set)
    for (cohort, step), rows in peers.items():
        if len(rows) < max(MIN_PEERS, math.ceil(MIN_COVERAGE * group_sizes[cohort])):
            continue
        center = median(residual for _, residual, _ in rows)
        noise = median(abs(residual - center) for _, residual, _ in rows)
        for rank, residual, expected in rows:
            compared[rank].add(step)
            excess = min(residual, residual - center)
            if excess >= max(0.03, 6 * 1.4826 * noise) and excess * expected >= 5:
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
    return {
        "status": ("candidates" if candidates else "no_localized_regression") if sufficient else "insufficient_coverage",
        "expected_ranks": len(cohorts),
        "ranks_with_samples": ranks_with_samples,
        "comparable_ranks": comparable,
        "fully_compared_ranks": sum(len(steps) == len(incident_steps) for steps in compared.values()),
        "baseline_steps": len(baseline_times),
        "incident_steps": list(incident_steps),
        "candidate_count": len(candidates) if sufficient else 0,
        "shortlist": candidates[:SHORTLIST_LIMIT] if sufficient else [],
    }
