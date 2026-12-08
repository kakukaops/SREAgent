"""Generate synthetic NPU metric snapshots and trends."""
import json

from modules.observability.src.npu_metric_catalog import BY_KEY, METRICS, PREFIX

INCIDENT_VALUES = {
    "card-slow": {"frequency_mhz": 1050, "core_util": 52, "overall_util": 56, "cube_util": 45,
                  "vector_util": 33, "temperature": 86, "power": 235, "hbm_temperature": 66},
    "lingqu-fault": {"core_util": 54, "overall_util": 59, "cube_util": 42,
                     "hccs_rx": 13, "hccs_tx": 18, "hccs_crc_total": 49},
    "switch-fault": {"core_util": 52, "overall_util": 58, "cube_util": 40, "roce_rx_error_total": 18,
                     "roce_retransmit_total": 55, "roce_cnp_rx_total": 140, "roce_cnp_tx_total": 16,
                     "roce_pfc_rx_total": 76, "roce_pfc_tx_total": 12, "roce_ecn_total": 180},
    "unknown-path": {"health": 0, "error_code": 900001, "hbm_used_mb": 61440, "hbm_util": 93.75, "hbm_bandwidth_util": 86,
                     "ecc_single_total": 12, "ecc_double_total": 2,
                     "ecc_single_current": 12, "ecc_double_current": 2,
                     "ecc_single_pages": 3, "ecc_double_pages": 1},
}


def snapshot_exposition(placements):
    labels = [",".join(f"{key}={json.dumps(value)}" for key, value in placement.items())
              for placement in placements]
    lines = []
    for metric in METRICS:
        if metric.baseline is None:
            continue
        name = PREFIX + metric.key
        kind = "counter" if metric.counter else "gauge"
        lines.append(f"# TYPE {name} {kind}")
        lines.extend(f"{name}{{{tags}}} {metric.baseline}" for tags in labels)
    return "\n".join(lines) + "\n"


def trend_samples(labels, case, affected):
    incident = INCIDENT_VALUES[case] if affected else {}
    for metric in METRICS:
        if metric.key in incident or metric.key in {"frequency_mhz", "core_util"}:
            yield {"metric": PREFIX + "trend_" + metric.key, "labels": labels, "counter": metric.counter,
                   "baseline": metric.baseline, "incident": incident.get(metric.key, metric.baseline),
                   "discrete": metric.key in {"health", "error_code"} or
                   metric.key.endswith(("_current", "_pages"))}
    for direction in ("rx", "tx"):
        yield {"metric": PREFIX + f"trend_roce_{direction}_total", "labels": labels, "counter": True,
               "baseline": 0, "incident": 0, "steady_rate": 1200 if direction == "rx" else 1250}
