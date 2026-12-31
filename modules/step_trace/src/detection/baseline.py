"""Comparable slow updates and sustained Step detection."""
import math
import re
from modules.common.step_timing import MIN_HEALTHY, SUSTAINED, StepHistory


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
    tokens = number(row["tokens"], positive=True)
    valid = row.get("valid_tokens")
    if valid is not None and (type(valid) is not int or not 0 < valid <= tokens):
        raise ValueError("invalid effective token count")
    work = row.get("workload_key")
    if work is not None and (not isinstance(work,str) or not work.strip()):
        raise ValueError("invalid workload key")
    return row["config"], tokens, valid if valid is not None else tokens, work


def usable(row):
    return (row["stage"] == "train" and row.get("completed", True) is True
            and not any(row.get(k) for k in ("skipped","warmup","checkpoint","maintenance")))


def distinct(rows, identity):
    result = {}
    for row in rows:
        for field in ("cluster_id","namespace","run_id","attempt_id","job_uid"):
            if field in row and field in identity and row[field] != identity[field]:
                raise ValueError("mixed Step identity")
        step = step_key(row["step_id"])
        if result.setdefault(step, row) != row:
            raise ValueError("conflicting duplicate Step")
    return result


def prior_healthy(window, cutoff):
    identity = window.get("identity", {})
    rows = window["healthy"]
    if any("step_id" in r for r in rows):
        if not all("step_id" in r for r in rows):
            raise ValueError("mixed historical Step identity")
        history = distinct(rows, identity)
        rows = [r for i,r in sorted(history.items()) if i < cutoff]
    elif window.get("source") == "customer_observed":
        rows = []
    return [r for r in rows if usable(r) and r.get("duration_ms") is not None]


def baseline(window, target):
    """Use only pre-incident references and distinct completed updates."""
    identity = window.get("identity", {})
    steps = distinct(window["steps"], identity)
    rows = prior_healthy(window, min(steps,default=target))
    healthy = {}
    for row in rows:
        healthy.setdefault(bucket(row), []).append(number(row["duration_ms"], positive=True))
    streams = {k:StepHistory(v) for k,v in healthy.items() if len(v)>=MIN_HEALTHY}
    previous = None
    for step,row in sorted(steps.items()):
        if step > target:
            break
        if not usable(row) or row.get("duration_ms") is None:
            detail = {"status":"excluded_stage" if not usable(row) else "missing_telemetry"}
            previous = None
        else:
            key = bucket(row)
            stream = streams.get(key)
            actual = number(row["duration_ms"], positive=True)
            detail = dict(status="insufficient_baseline",healthy_samples=len(healthy.get(key,[])))
            if stream:
                if previous != key:
                    stream.interrupt()
                result = stream.observe(step,actual)
                center = result["center"]
                detail.update(status="normal",expected_ms=center,limit_ms=result["limit"],
                              extra_ms=actual-center,residual=(actual-center)/center,
                              healthy_samples=result["history_count"],frozen=result["frozen"])
                if result["pattern"]:
                    detail.update(status="pending",pattern=result["pattern"])
                if result["slow"]:
                    detail["first_slow_step"]=str(result["first"])
                    if len(result["hits"])>=2:
                        detail["diagnostic_steps"]=result["hits"]
                    if result["run"]>=SUSTAINED:
                        detail["status"]="confirmed"
            previous = key
        if step == target:
            return detail
    return {"status": "missing_telemetry"}
