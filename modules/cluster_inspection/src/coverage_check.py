"""Read-only sample coverage for one metric, one inventory slice and one time window."""
from collections import Counter
from math import isfinite


def check_coverage(inventory, samples, *, metric, identity, start_ms, end_ms, query_status):
    """Inventory is independent of telemetry. Samples use the shared normalized row schema.

    The caller selects inventory applicable to this metric at the incident time.
    One finite sample proves presence only, never health or a usable counter rate.
    """
    if not isinstance(metric, str) or not metric.strip():
        raise ValueError("metric required")
    if not isinstance(identity, (tuple, list)) or any(not isinstance(k, str) or not k for k in identity):
        raise ValueError("expected label names")
    if "cluster_id" not in identity or len(identity) < 2 or len(set(identity)) != len(identity):
        raise ValueError("identity requires cluster_id and distinct resource labels")
    if type(start_ms) is not int or type(end_ms) is not int or start_ms > end_ms:
        raise ValueError("invalid observation window")
    if query_status not in ("complete", "truncated", "failed", "not_queried", "unknown"):
        raise ValueError("invalid query status")

    def key(labels):
        values = tuple(labels.get(k) for k in identity)
        if not all(isinstance(v, str) and v.strip() for v in values):
            raise ValueError("incomplete resource identity")
        return values

    seen = {}
    for labels in inventory:
        resource = key(labels)
        if resource in seen:
            raise ValueError("duplicate resource in inventory")
        seen[resource] = None
    if not seen:
        raise ValueError("missing expected inventory")
    rejected = Counter()
    for row in samples:
        if query_status in ("failed", "not_queried"):
            raise ValueError("samples inconsistent with query status")
        if row.get("metric") != metric:
            rejected["other_metric"] += 1
            continue
        resource = key(row["labels"])
        if resource not in seen:
            rejected["outside_inventory"] += 1
            continue
        stamp, value = row.get("timestamp_ms"), row.get("value")
        if type(stamp) is not int or type(value) not in (int, float) or not isfinite(value):
            rejected["invalid"] += 1
            continue
        if not start_ms <= stamp <= end_ms:
            rejected["outside_window"] += 1
            continue
        if seen[resource] is None or stamp > seen[resource]:
            seen[resource] = stamp

    absent = "missing" if query_status == "complete" else query_status
    rows = [dict(labels=dict(zip(identity, resource)), last_sample_ms=stamp,
                 status="observed" if stamp is not None else absent) for resource, stamp in seen.items()]
    counts = Counter(row["status"] for row in rows)
    return dict(metric=metric, start_ms=start_ms, end_ms=end_ms, query_status=query_status,
                expected=len(rows), counts=dict(counts), rejected=dict(rejected), resources=rows,
                complete=query_status == "complete" and counts["observed"] == len(rows) and not rejected["invalid"])
