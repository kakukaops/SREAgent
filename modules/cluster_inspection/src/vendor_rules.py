"""Version-pinned FaultDiag predicates, adapted to scoped, read-only evidence.

Upstream revisions, line references and deliberate differences are listed in
docs/system/inspection-rule-sources.html. Do not infer a model's guaranteed clock from a fallback.
"""
import argparse
import json
import math
from pathlib import Path

from modules.observability.src.npu_metric_catalog import BY_KEY

PROFILE = "A3-FaultDiag-v26.2.0"
FREQ, TEMP, UTIL, POWER = INPUTS = tuple(BY_KEY[k].official for k in
                                       ("frequency_mhz", "temperature", "core_util", "power"))
FALLBACK_MHZ = 1000
HOT_C = 105
MIN_POINTS = 4
DAY_MS = 86400000
BER_LIMIT = 5e-6
BER_BANDS = ((2e-4, "operations_error"), (5e-5, "operations_warning"), (5e-6, "delivery_error"))


# Explicit optical profile, direction and unit. Do not mix NIC/LPO with standard optics.
# Values in order: low alarm, low warning, high warning, high alarm.
OPTICS = {
    ("base", "rx", "dBm"): (-10, -6.5, 5.5, 7),
    ("base", "tx", "dBm"): (-9.6, -7, 5.5, 7),
    ("base", "rx", "mW"): (.1445, .6, None, 2.3),
    ("base", "tx", "mW"): (.2, None, None, 2.5),
    ("800G", "rx", "dBm"): (-9.4, -6.4, 5.5, 7),
    ("800G", "tx", "dBm"): (-7.6, -4.6, 5.5, 7),
}


def validate(plan, devices):
    """Operator confirms the profile once for a homogeneous plan."""
    spec = plan["faultdiag"]
    if (not isinstance(spec, dict) or set(spec) - {"rated_mhz"} != {"profile", "source_ref"}
            or spec["profile"] != PROFILE or not isinstance(spec["source_ref"], str)
            or not 0 < len(spec["source_ref"].strip()) <= 120 or not plan.get("max_gap_ms")):
        raise ValueError("expected A3 FaultDiag profile, bounded source reference and max_gap_ms")
    if "rated_mhz" in spec and (type(spec["rated_mhz"]) is not int or not 0 < spec["rated_mhz"] < 100000):
        raise ValueError("invalid verified rated frequency")
    targets = [names for names in devices.values() if FREQ in names]
    if not targets or any(not set(INPUTS) <= names for names in targets):
        raise ValueError("each FaultDiag target requires frequency, temperature, AI Core utilization and power")


def frequency(spec, series, end, gap):
    """Use only exact, same-device ticks. Preserve the most severe qualifying run."""
    limit = spec.get("rated_mhz", FALLBACK_MHZ)
    out = dict(profile=PROFILE, source_ref=spec["source_ref"], rule="FD-NPU-01",
               limit_mhz=limit, reference="rated" if "rated_mhz" in spec else "tool_fallback",
               status="unknown")
    if not all(series.get(name) for name in INPUTS):
        return dict(out, reason="fd_missing_input")
    times = [p["timestamp_ms"] for p in series[FREQ]]
    if any([p["timestamp_ms"] for p in series[k]] != times for k in INPUTS[1:]):
        return dict(out, reason="fd_unaligned")
    if len(times) < MIN_POINTS:
        return dict(out, reason="fd_insufficient_points")
    if times[-1] > end or end - times[-1] > gap:
        return dict(out, reason="fd_stale")
    current = best = None
    active = 0
    broken = False
    for i, (freq, temp, util, power) in enumerate(zip(*(series[k] for k in INPUTS))):
        t = times[i]
        f, c, u, w = (v["value"] for v in (freq, temp, util, power))
        if not (f > 0 and 0 <= u <= 100 and w >= 0 and c >= 0 and
                all(math.isfinite(v) for v in (f, c, u, w))):
            return dict(out, reason="fd_invalid_input")
        if i and not 0 < t - times[i-1] <= gap:
            current = None
            broken = True
        active += int(int(u) > 0)
        if f >= limit or int(u) == 0:
            current = None
            continue
        if current is None:
            current = dict(start_ms=t, points=0, min_mhz=f, peak_c=c)
        current.update(end_ms=t, points=current["points"]+1, min_mhz=min(current["min_mhz"], f),
                       peak_c=max(current["peak_c"], c))
        if current["points"] >= MIN_POINTS and (best is None or current["peak_c"] >= HOT_C or best["peak_c"] < HOT_C):
            best = current.copy()
    if best:
        reason = "fd_low_frequency_hot" if best["peak_c"] >= HOT_C else "fd_low_frequency"
        return dict(out, status="candidate", reason=reason, **best)
    if broken or active < MIN_POINTS:
        return dict(out, reason="fd_gap" if broken else "fd_insufficient_load")
    return dict(out, status="not_met", reason="fd_not_met")


def attach(plan, reports, by_metric):
    if FREQ not in reports:
        return
    spec = plan["faultdiag"]
    for resource in reports[FREQ]["resources"]:
        key = tuple(sorted(resource["labels"].items()))
        series = {n: by_metric.get(n, {}).get(key) for n in INPUTS
                  if reports.get(n, {}).get("query_status") == "complete"}
        labels = resource["labels"]
        if (labels["node_uid"], labels["vdie_id"]) in plan.get("_excluded", ()):
            resource["faultdiag"] = dict(profile=PROFILE, rule="FD-NPU-01", source_ref=spec["source_ref"],
                                         status="unknown", reason="fd_unverified_binding_or_load")
        else:
            resource["faultdiag"] = frequency(spec, series, plan["end_ms"], plan["max_gap_ms"])


def network_check(data):
    """Offline-only checks for normalized, single-port observations."""
    if (not isinstance(data, dict) or data.get("profile") != PROFILE or data.get("verified") is not True
            or any(not isinstance(data.get(k), str) or not data[k].strip()
                   for k in ("object_id", "port", "source_ref"))):
        raise ValueError("expected verified A3 source, object and port")
    result = {k:data[k] for k in ("profile", "object_id", "port", "source_ref", "rule") if k in data}
    if data.get("rule") == "FD-OPT-01":
        key = data.get("optics"), data.get("direction"), data.get("unit")
        v = data.get("value")
        if (not all(isinstance(k, str) for k in key) or key not in OPTICS or data.get("present") is not True
                or not isinstance(data.get("lane"), str) or not data["lane"].strip()
                or type(v) not in (int, float) or not math.isfinite(v) or (key[2] == "mW" and v < 0)):
            raise ValueError("verified module profile, presence, lane, direction and valid power required")
        lo, warn_lo, warn_hi, hi = OPTICS[key]
        status = "not_met"
        if v < lo or v > hi:
            status = "low_alarm" if v < lo else "high_alarm"
        elif warn_lo is not None and v < warn_lo:
            status = "low_warning"
        elif warn_hi is not None and v > warn_hi:
            status = "high_warning"
        return dict(result, status=status, value=v, lane=data["lane"], optics=key[0], direction=key[1], unit=key[2])
    if data.get("rule") == "FD-BER-01":
        v = data.get("ber")
        if type(v) not in (int, float) or not 0 <= v <= 1 or data.get("unit") != "ratio":
            raise ValueError("expected a measured BER fraction, not a counter")
        if data.get("mode") == "diagnosis":
            status = "candidate" if v > BER_LIMIT else "not_met"
        elif data.get("mode") == "default_inspection":
            status = next((label for limit, label in BER_BANDS if v >= limit), "not_met")
        else:
            raise ValueError("choose diagnosis or default_inspection")
        return dict(result, mode=data["mode"], ber=v, status=status)
    if data.get("rule") != "FD-LINK-01":
        raise ValueError("unsupported offline check")
    records = data.get("down_events")
    if not isinstance(records, list) or data.get("complete") is not True:
        raise ValueError("verified complete HCCN history required")
    seen = {}
    for event in records:
        if (not isinstance(event, dict) or type(event.get("time_ms")) is not int or event["time_ms"] <= 0
                or not isinstance(event.get("id"), str) or not event["id"].strip()
                or event.get("status") != "DOWN" or seen.setdefault(event["id"],event["time_ms"]) != event["time_ms"]):
            raise ValueError("invalid or conflicting HCCN event")
    stamps = sorted(seen.values())
    left = maximum = 0
    for right, stamp in enumerate(stamps):
        while stamp - stamps[left] > DAY_MS:
            left += 1
        if right - left + 1 > maximum:
            maximum = right - left + 1
            result.update(first_ms=stamps[left], last_ms=stamp)
    return dict(result, count=maximum, status="abnormal" if maximum >= 5 else
                "subhealthy" if maximum >= 3 else "not_met")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read normalized single-port evidence JSON; no live queries.")
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(network_check(json.loads(args.input.read_text())), ensure_ascii=False))
    except (OSError, ValueError) as error:
        parser.error(str(error))
