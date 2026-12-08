"""Compare resource telemetry with the same workload's healthy Step samples."""
import math
from collections import defaultdict
from bisect import bisect_right
from datetime import datetime
from statistics import median

from modules.topology.src.fabric_links import evidence_link


# Phase, required labels, direction of degradation, minimum absolute change.
# Counter thresholds apply to the per-second rate, never to the cumulative value.
RULES = {
    "npu_clock_hertz": ("compute", ("node", "device"), -1, 50_000_000),
    "npu_temperature_celsius": ("compute", ("node", "device"), 1, 5),
    "host_cpu_psi_ratio": ("host", ("node",), 1, .05),
    "host_cpu_throttled_ratio": ("host", ("node",), 1, .05),
    "storage_io_latency_seconds": ("data", ("node",), 1, .005),
    "storage_retries_total": ("data", ("node",), 1, .5),
    "network_ecn_marks_total": ("communication", ("node", "port"), 1, 1),
    "network_pfc_pause_total": ("communication", ("node", "port"), 1, .5),
    "network_retransmits_total": ("communication", ("node", "port"), 1, .5),
    "roce_rx_ecn_per_second": ("communication", ("node", "device"), 1, 1),
    "roce_rx_pfc_per_second": ("communication", ("node", "device"), 1, .5),
    "roce_tx_pfc_per_second": ("communication", ("node", "device"), 1, .5),
    "roce_tx_retransmits_per_second": ("communication", ("node", "device"), 1, .5),
    "hccs_crc_errors_per_second": ("communication", ("node", "device"), 1, .1),
    "switch_rx_discards_per_second": ("communication", ("switch", "port"), 1, 1),
    "optical_rx_power_dbm": ("communication", ("switch", "port"), -1, 2),
}
NATIVE_NPU = {
    "npu_chip_info_aicore_current_freq": ("npu_clock_hertz", 1_000_000),
    "npu_chip_info_temperature": ("npu_temperature_celsius", 1),
}
# Output, source counter, optional matching denominator, source labels -> binding fields.
NATIVE_COUNTERS = (
    ("host_cpu_psi_ratio", "node_pressure_cpu_waiting_seconds_total", None, ()),
    ("host_cpu_throttled_ratio", "container_cpu_cfs_throttled_periods_total", "container_cpu_cfs_periods_total",
     (("id", "container_cgroup_id"),)),
    ("storage_io_latency_seconds", "node_disk_read_time_seconds_total", "node_disk_reads_completed_total",
     (("device", "storage_device"),)),
    ("roce_rx_ecn_per_second", "npu_chip_info_rx_ecn_num", None, (("vdie_id", "exporter_vdie_id"),)),
    ("roce_rx_pfc_per_second", "npu_chip_mac_rx_pfc_pkt_num", None, (("vdie_id", "exporter_vdie_id"),)),
    ("roce_tx_pfc_per_second", "npu_chip_mac_tx_pfc_pkt_num", None, (("vdie_id", "exporter_vdie_id"),)),
    ("roce_tx_retransmits_per_second", "npu_chip_roce_new_pkt_rty_num", None, (("vdie_id", "exporter_vdie_id"),)),
)
SWITCH_COUNTER = "sre_a3_switch_interface_rx_discards_total"
SWITCH_OPTICAL = "sre_a3_switch_optical_rx_power_dbm"
HCCS_CRC = "npu_chip_info_hccs_statistic_info_crc_err_cnt_"
NATIVE_NODE_METRICS = {*NATIVE_NPU, *(metric for _, num, den, _ in NATIVE_COUNTERS for metric in (num, den) if metric),
                       *(HCCS_CRC + str(link) for link in range(1, 8))}


def comparison(metric, asset, observed, baseline, sample_time, measurement, **source):
    phase, _, direction, minimum = RULES[metric]
    expected = median(baseline)
    threshold = max(minimum, .20 * abs(expected), max(abs(value - expected) for value in baseline))
    change = direction * (observed - expected)
    relation = "supports" if change > threshold else "contradicts" if change < -threshold else "neutral"
    return dict(metric=metric, phase=phase, asset=asset, sample_time_ms=sample_time, incident_value=observed,
                healthy_median=expected, healthy_samples=len(baseline), measurement=measurement,
                relation=relation, **source)


def comparable_healthy(healthy_steps, target):
    return {int(step["step_id"]) for step in healthy_steps
            if step["stage"] == target["stage"] and step["config"] == target["config"]
            and step["tokens"] == target["tokens"] and int(step["step_id"]) < int(target["step_id"])}


def compare_resources(samples, timestamps, healthy_steps, target):
    """Reduce time series to verified time-aligned baseline comparisons."""
    series = defaultdict(dict)
    for sample in samples:
        metric = sample["metric"]
        if metric not in RULES:
            continue
        labels = sample["labels"]
        phase, keys, _, _ = RULES[metric]
        if phase == "communication" and labels.get("switch"):
            keys = ("switch", "port")
        if any(not isinstance(labels.get(key), str) or not labels[key] for key in keys):
            continue
        value = sample["value"]
        if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
            continue
        values = series[metric, tuple((key, labels[key]) for key in keys)]
        millis = sample["timestamp_ms"]
        # Losing an ambiguous sample is safer than selecting a Prometheus series arbitrarily.
        values[millis] = None if millis in values else value

    def measurement(metric, values, step):
        observed_at = timestamps.get(step)
        current = values.get(observed_at)
        if current is None or not metric.endswith("_total"):
            return current
        before = timestamps.get(step - 1)
        prior = values.get(before)
        if prior is None or observed_at <= before or current < prior:
            return None
        return (current - prior) / ((observed_at - before) / 1000)

    evidence = []
    target_step = int(target["step_id"])
    healthy = comparable_healthy(healthy_steps, target)
    for (metric, asset), values in sorted(series.items()):
        observed = measurement(metric, values, target_step)
        eligible = sorted(step for step in healthy if not metric.endswith("_total") or step - 1 in healthy)
        baseline = [measurement(metric, values, step) for step in eligible]
        baseline = [value for value in baseline if value is not None]
        if observed is None or len(baseline) < 3:
            continue
        evidence.append(comparison(metric, dict(asset), observed, baseline, timestamps[target_step],
                                   "per_second" if metric.endswith("_total") else "gauge"))
    return evidence


def compare_native_resources(samples, bindings, timestamps, healthy_steps, target, max_age_ms=15_000):
    """Compare independent scrapes using the applicable resource binding epoch."""
    incident = timestamps.get(int(target["step_id"]))
    if incident is None:
        return []
    healthy = sorted(comparable_healthy(healthy_steps, target))
    sources = defaultdict(list)
    for sample in samples:
        sources[sample["metric"]].append(sample)

    def read_series(metric, labels):
        values = {}
        for sample in sources[metric]:
            if any(sample["labels"].get(name) != value for name, value in labels.items()):
                continue
            millis, value = sample["timestamp_ms"], sample["value"]
            valid = math.isfinite(value) and (metric == SWITCH_OPTICAL or value >= 0)
            values[millis] = value if valid and millis not in values else None
        return values

    evidence = []
    seen = set()
    assets = defaultdict(set)
    for binding in bindings:
        if binding.get("exporter_vdie_id"):
            assets[binding.get("node_uid"), binding["exporter_vdie_id"]].add(binding["physical_npu"])
    for binding in bindings:
        start = round(datetime.fromisoformat(binding["valid_from"].replace("Z", "+00:00")).timestamp() * 1000)
        end = binding["valid_to"]
        end = round(datetime.fromisoformat(end.replace("Z", "+00:00")).timestamp() * 1000) if end else math.inf
        node = binding.get("node_uid")
        uuid = binding.get("exporter_vdie_id")
        rules = [(metric, native, None, (("vdie_id", "exporter_vdie_id"),), scale)
                 for native, (metric, scale) in NATIVE_NPU.items()]
        rules.extend((*rule, None) for rule in NATIVE_COUNTERS)
        if binding.get("hccs_link") in {str(link) for link in range(1, 8)}:
            rules.append(("hccs_crc_errors_per_second", HCCS_CRC + binding["hccs_link"], None,
                          (("vdie_id", "exporter_vdie_id"),), None))
        rules.append(("switch_rx_discards_per_second", SWITCH_COUNTER, None, (("port", "port"),), None))
        rules.append(("optical_rx_power_dbm", SWITCH_OPTICAL, None,
                      (("port", "port"), ("lane", "optical_lane")), 1))
        for metric, native, denominator, keys, scale in rules:
            switch = native in {SWITCH_COUNTER, SWITCH_OPTICAL}
            scope = {"switch_uid": binding.get("switch_uid")} if switch else {"node_uid": node}
            scope.update({label: binding.get(field) for label, field in keys})
            if not all(scope.values()) or ("vdie_id" in scope and len(assets[node, uuid]) != 1):
                continue
            identity = (native, tuple(scope.items()), start, end)
            if identity in seen:
                continue
            seen.add(identity)
            values = read_series(native, scope)
            divisor = read_series(denominator, scope) if denominator else {}
            ordered = sorted(values)

            def previous(anchor):
                if anchor is None or not start <= anchor < end:
                    return None
                index = bisect_right(ordered, anchor) - 1
                if index < 0:
                    return None
                millis = ordered[index]
                if millis < start or anchor - millis > max_age_ms or values[millis] is None:
                    return None
                if scale is not None:
                    return millis, values[millis] * scale
                if index < 1:
                    return None
                earlier = ordered[index - 1]
                elapsed = millis - earlier
                old = values[earlier]
                if earlier < start or elapsed > 2 * max_age_ms or old is None or old > values[millis]:
                    return None
                delta = values[millis] - old
                if denominator:
                    before, after = divisor.get(earlier), divisor.get(millis)
                    if before is None or after is None or after <= before:
                        return None
                    rate = delta / (after - before)
                    if metric == "host_cpu_throttled_ratio" and rate > 1:
                        return None
                else:
                    rate = delta / (elapsed / 1000)
                    if metric == "host_cpu_psi_ratio" and rate > 1:
                        return None
                return millis, rate

            latest = previous(incident)
            baseline = {previous(timestamps.get(step)) for step in healthy}
            baseline.difference_update((None, latest))
            if latest is None or len(baseline) < 3:
                continue
            asset = {"node": binding["node"]}
            if "vdie_id" in scope:
                asset["device"] = binding["physical_npu"]
            if switch:
                asset = {"switch": binding["switch"], "port": binding["port"]}
                if "lane" in scope:
                    asset["optical_lane"] = scope["lane"]
            if "id" in scope:
                asset["container_cgroup_id"] = scope["id"]
            if "device" in scope:
                asset["storage_device"] = scope["device"]
            source = {"source_metric": native, "sample_age_ms": incident - latest[0]}
            if denominator:
                source["denominator_metric"] = denominator
            if metric.startswith("roce_") or native == SWITCH_COUNTER:
                source["transport"] = "roce"
            elif native == SWITCH_OPTICAL:
                source["transport"] = binding.get("fabric_plane") or "unknown"
            elif metric.startswith("hccs_"):
                source["transport"] = "hccs"
            measurement = "gauge" if scale is not None else "counter_ratio" if denominator else "per_second"
            evidence.append(comparison(metric, asset, latest[1], [value for _, value in baseline], latest[0],
                                       measurement, **source))
    return evidence


def candidate_evidence(evidence, phases, bindings):
    matched = []
    for item in evidence:
        phase = item["phase"]
        if phase not in phases:
            continue
        for binding in bindings:
            asset = {"node": binding.get("node"), "device": binding.get("physical_npu"),
                     "port": binding.get("port"), "switch": binding.get("switch"),
                     "container_cgroup_id": binding.get("container_cgroup_id"),
                     "storage_device": binding.get("storage_device"), "optical_lane": binding.get("optical_lane")}
            if all(asset.get(key) == value for key, value in item["asset"].items()):
                link = None
                if phase == "communication":
                    if "port" in item["asset"]:
                        link = evidence_link(binding)
                    elif "device" in item["asset"] and binding.get("physical_links"):
                        link = binding["physical_links"][0]["link_id"]
                matched.append(dict(item, link_id=link) if link else item)
                break
    relations = {item["relation"] for item in matched}
    if "contradicts" in relations:
        confidence = "conflicting_evidence"
    elif "supports" in relations:
        confidence = "corroborated"
    else:
        confidence = "timing_only"
    matched.sort(key=lambda item: (item["relation"] == "neutral", "switch" not in item["asset"]))
    return {"confidence": confidence, "matched_signals": len(matched), "signals": matched[:12]}
