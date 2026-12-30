"""Evaluate accepted, pre-compression samples for a single immutable batch.

These facts describe the observed interval, not job impact, causation or coverage.
The caller must supply one binding epoch and one source per batch.
"""
from collections import defaultdict
from itertools import pairwise
from sys import float_info

from . import rule_library as lib

from modules.observability.src.metric_names import SWITCH_COUNTER
from modules.observability.src.npu_metric_catalog import BY_KEY, METRICS

CHIP = BY_KEY["health"].official
NETWORK = BY_KEY["network_health"].official
ECC_DOUBLE = BY_KEY["ecc_double_total"].official
CFS = "container_cpu_cfs_throttled_periods_total"
PERIODS = "container_cpu_cfs_periods_total"
READ_TIME = "node_disk_read_time_seconds_total"
READS = "node_disk_reads_completed_total"
CPU_WAIT = "node_pressure_cpu_waiting_seconds_total"
HEALTH = {CHIP, NETWORK}
RETRIES = BY_KEY["roce_retransmit_total"].official
TX_PACKETS = BY_KEY["roce_tx_total"].official
HBM_USED = BY_KEY["hbm_used_mb"].official
HBM_TOTAL = BY_KEY["hbm_total_mb"].official
PRESENT = BY_KEY["optical_present"].official
OPTICAL = (BY_KEY["optical_temp"].official, BY_KEY["optical_vcc_mv"].official)
COHORTS = ((CHIP, NETWORK, ECC_DOUBLE), (CFS, PERIODS), (READ_TIME, READS),
           (RETRIES, TX_PACKETS), (HBM_USED, HBM_TOTAL), (PRESENT, *OPTICAL), (lib.WRITE_TIME, lib.WRITES))
NPU_COUNTERS = {item.official for item in METRICS if item.counter and not item.official.endswith("_X")}
ERRORS = {BY_KEY[key].official for key in (
    "ecc_single_total", "ecc_double_total", "roce_rx_error_total", "roce_tx_error_total",
    "roce_fcs_total", "sio_rx_total", "sio_tx_total",
)}
DENOMINATORS = {PERIODS, READS, TX_PACKETS, lib.WRITES}
PRESSURE = {CPU_WAIT} | lib.names("pressure")
THROUGHPUT = lib.names("throughput")
RATIOS = {
    RETRIES: (TX_PACKETS, "retries_per_tx_packet"), CFS: (PERIODS, "fraction_of_periods"),
    READ_TIME: (READS, "seconds_per_read"), lib.WRITE_TIME: (lib.WRITES, "seconds_per_write"),
}
REQUIRED = {
    **{name: lib.FIELDS[name].identity for name in lib.names("delta", "latency", "denominator", "pressure", "throughput")},
    **{name: ("node_uid", "vdie_id") for name in HEALTH | NPU_COUNTERS},
    SWITCH_COUNTER: ("switch_uid", "port"),
    CPU_WAIT: ("node_uid",),
    CFS: ("node_uid", "id"), PERIODS: ("node_uid", "id"),
    READ_TIME: ("node_uid", "device"), READS: ("node_uid", "device"),
}


def _inspect(name, identity, rows, start, end, max_gap):
    labels = dict(identity)
    evidence = {"samples": len(rows)}
    result = dict(metric=name, labels=labels, status="unknown", evidence=evidence)

    def verdict(reason, status="unknown"):
        return dict(result, status=status, reason=reason)

    if not all(labels.get(key) for key in ("cluster_id", *REQUIRED[name])):
        return verdict("missing_identity")
    times = [row.get("timestamp_ms") for row in rows]
    values = [row.get("value") for row in rows]
    if any(type(t) is not int or not start <= t <= end for t in times):
        return verdict("invalid_timestamp")
    if any(a >= b for a, b in pairwise(times)):
        return verdict("unordered_or_duplicate")
    if any(type(v) not in (int, float) or not 0 <= v <= float_info.max for v in values):
        return verdict("invalid_value")
    gap = max((b - a for a, b in pairwise(times)), default=0)
    evidence.update(first_ms=times[0], last_ms=times[-1], largest_gap_ms=gap, max_gap_ms=max_gap)
    if name in HEALTH:
        if any(value not in (0, 1) for value in values):
            return verdict("invalid_health")
        evidence["last_value"] = values[-1]
        faults = [t for t, v in zip(times, values) if v == 0]
        if faults:
            evidence["last_signal_ms"] = faults[-1]
            return verdict("health_zero", "signal")
        return verdict("health_one", "observed")

    if len(rows) < 2:
        return verdict("insufficient_points")
    if name not in PRESSURE and name not in (READ_TIME, lib.WRITE_TIME) and any(v >= 2**53 or int(v) != v for v in values):
        return verdict("invalid_count_precision")
    resets = sum(a > b for a, b in pairwise(values))
    if resets:
        evidence["decreases"] = resets
        return verdict("counter_decreased")
    if max_gap is not None and gap > max_gap:
        return verdict("sample_gap")
    delta = values[-1] - values[0]
    evidence["delta"] = delta
    if name in ERRORS and delta > 0:
        index = max(i for i in range(1, len(rows)) if values[i] > values[i - 1])
        evidence.update(last_signal_ms=times[index], interval_start_ms=times[index - 1],
                        interval_end_ms=times[index], interval_delta=values[index] - values[index - 1])
        return verdict("errors_increased", "signal")
    if name in THROUGHPUT:
        evidence.update(ratio=delta / ((times[-1] - times[0]) / 1000), unit="bytes_per_second")
        return verdict("byte_rate", "observed")
    if name in PRESSURE:
        ratio = delta / ((times[-1] - times[0]) / 1000)
        if not 0 <= ratio <= 1:
            return verdict("invalid_wait_fraction")
        evidence.update(ratio=ratio, unit="fraction_of_time")
        return verdict("pressure_fraction", "observed")
    return verdict("counter_delta", "observed")


def _ratio(result, numerator, denominator, support):
    name = result["metric"]
    denom, unit = RATIOS[name]
    evidence = result["evidence"]
    evidence["denominator_metric"] = denom
    if not support:
        result.update(status="unknown", reason="missing_denominator")
    elif support["status"] != "observed":
        result.update(status="unknown", reason="invalid_denominator")
        evidence["denominator_reason"] = support["reason"]
    elif [r["timestamp_ms"] for r in numerator] != [r["timestamp_ms"] for r in denominator]:
        result.update(status="unknown", reason="unaligned_samples")
    else:
        divisor = support["evidence"]["delta"]
        evidence["denominator_delta"] = divisor
        if divisor == 0:
            result.update(status="unknown", reason="zero_denominator")
        elif name == CFS and any(
            b["value"] - a["value"] > d["value"] - c["value"]
            for (a, b), (c, d) in zip(pairwise(numerator), pairwise(denominator))
        ):
            result.update(status="unknown", reason="invalid_period_counts")
        else:
            evidence.update(ratio=evidence["delta"] / divisor, unit=unit)
            result["reason"] = "paired_ratio"


def _correlate(chip, identity, groups, results):
    """Only annotate a verified chip signal. Co-occurrence adds no extra vote."""
    faults = {row["timestamp_ms"] for row in groups[CHIP, identity] if row["value"] == 0}
    linked = []
    for peer in (NETWORK, ECC_DOUBLE):
        if results.get((peer, identity), {}).get("status") != "signal":
            continue
        series = groups[peer, identity]
        if peer == NETWORK:
            matches = [r["timestamp_ms"] for r in series if r["value"] == 0 and r["timestamp_ms"] in faults]
            if matches:
                linked.append(dict(metric=peer, reason="both_health_zero", timestamp_ms=matches[-1]))
        else:
            matches = [(a, b) for a, b in pairwise(series)
                       if b["value"] > a["value"] and b["timestamp_ms"] in faults]
            if matches:
                a, b = matches[-1]
                linked.append(dict(metric=peer, reason="ecc_increase_ends_at_health_zero",
                                   interval_start_ms=a["timestamp_ms"], interval_end_ms=b["timestamp_ms"],
                                   delta=b["value"] - a["value"]))
    if linked:
        chip["evidence"]["correlations"] = linked


def evaluate(metrics, start_ms, end_ms, *, max_gap_ms=None):
    """One result per supported metric and exact label set. Absence is left to coverage.

    An explicit gap budget guards adjacent counter samples. None means only
    their observed span is measured; no scrape cadence or freshness is assumed.
    """
    if type(start_ms) is not int or type(end_ms) is not int or not 0 <= start_ms <= end_ms < 10**14:
        raise ValueError("invalid UTC millisecond window")
    if max_gap_ms is not None and (type(max_gap_ms) is not int or max_gap_ms <= 0):
        raise ValueError("invalid maximum sample interval")
    groups = defaultdict(list)
    for name, samples in metrics.items():
        if name not in REQUIRED:
            continue
        for row in samples:
            labels = row.get("labels")
            if row.get("metric") != name or not isinstance(labels, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in labels.items()):
                raise ValueError("invalid metric or label contract")
            groups[name, tuple(sorted(labels.items()))].append(row)

    results = {key: _inspect(*key, groups[key], start_ms, end_ms, max_gap_ms) for key in sorted(groups)}
    for (name, identity), result in results.items():
        if name in RATIOS and result["status"] == "observed":
            key = (RATIOS[name][0], identity)
            _ratio(result, groups[name, identity], groups.get(key), results.get(key))
        elif name == CHIP and result["status"] == "signal":
            _correlate(result, identity, groups, results)
    return list(results.values())
