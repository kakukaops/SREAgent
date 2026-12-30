"""Comparable slow updates and sustained Step detection."""
import math
import re
from statistics import median


def number(value, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (positive and not value):
        raise ValueError("expected a finite duration or workload value")
    return value


def step_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]{0,17}", value):
        raise ValueError("invalid Step in current window")
    return int(value)


def bucket(row):
    if not isinstance(row["config"], str) or not row["config"]:
        raise ValueError("missing configuration version")
    return row["config"], number(row["tokens"], positive=True)


def baseline(window, target):
    healthy = {}
    for row in window["healthy"]:
        if row["stage"] == "train":
            healthy.setdefault(bucket(row), []).append(number(row["duration_ms"], positive=True))
    consecutive = []
    slow = []
    cohort = None
    previous = None
    steps = {}
    for row in window["steps"]:
        step = step_key(row["step_id"])
        if step in steps:
            raise ValueError("duplicate Step in current window")
        steps[step] = row
    for step, row in sorted(steps.items()):
        if row["stage"] != "train" or row.get("duration_ms") is None:
            state = "excluded_stage" if row["stage"] != "train" else "missing_telemetry"
            detail = {"status": state}
            consecutive = []
        else:
            key = bucket(row)
            if previous != step - 1 or cohort != key:
                slow.clear()
            cohort = key
            samples = healthy.get(key, [])
            actual = number(row["duration_ms"], positive=True)
            detail = {"status": "insufficient_baseline", "healthy_samples": len(samples)}
            if len(samples) >= 5:
                expected = median(samples)
                limit = max(expected * 1.10, sorted(samples)[math.ceil(.95 * len(samples)) - 1])
                detail.update(expected_ms=expected, extra_ms=actual - expected,
                              residual=(actual - expected) / expected, status="normal")
                if actual > limit:
                    if previous != step - 1 or not consecutive or consecutive[-1][1] != key:
                        consecutive = []
                    consecutive.append((step, key))
                    slow.append(step)
                    # Keep the sustained alarm unchanged. Repeated completed slow updates
                    # can initiate investigation without borrowing any normal updates.
                    if step == target and len(slow) >= 2:
                        detail.update(diagnostic_steps=slow, pattern=(
                            "sustained" if len(consecutive) >= 3 else
                            "intermittent" if slow[-1] - slow[-2] > 1 else "short"))
                    detail.update(status="confirmed" if len(consecutive) >= 3 else "pending",
                                  first_slow_step=str(consecutive[0][0]))
                else:
                    consecutive = []
            else:
                consecutive = []
        if detail["status"] in {"excluded_stage", "missing_telemetry", "insufficient_baseline"}:
            slow.clear()
        previous = step
        if step == target:
            return detail
    return {"status": "missing_telemetry"}
