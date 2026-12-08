"""Structured device and infrastructure event fixtures for simulated training."""
import json
from datetime import datetime, timedelta

INDEX = "sre-synthetic-device-events"
EVENT_FIELDS = {
    "npu_throttling": ("npu", "device-health", "warning", "NPU 温度升高并进入模拟限频"),
    "hbm_ecc_correctable": ("npu", "device-health", "warning", "HBM 单比特 ECC 增量旁证"),
    "hbm_ecc_uncorrectable": ("npu", "device-health", "error", "HBM 多比特 ECC 增量旁证"),
    "lingqu_rx_power_low": ("lingqu_l2", "switch-log", "warning", "灵衢 L2 接收光功率下降"),
    "lingqu_fec_uncorrectable": ("lingqu_l2", "switch-log", "error", "灵衢 L2 FEC 不可纠计数增长"),
    "roce_congestion": ("roce", "switch-log", "warning", "RoCE 上行队列和 PFC 增长"),
    "rdma_retry": ("npu_nic", "hccn", "warning", "NPU 网口观察到 RDMA 重传"),
    "hccl_wait": ("hccl", "cann", "warning", "通信组出现等待或传输时间上升"),
    "path_unverified": ("topology", "inventory", "warning", "缺少已核验的物理路径"),
    "step_slow": ("training", "application", "warning", "训练 Step 耗时高于基线"),
    "step_normal": ("training", "application", "info", "训练 Step 耗时处于基线"),
    "evidence_cleared": ("training", "application", "info", "回放中的异常信号恢复"),
}


def event_rows(identity, snapshot_time, placement, members, links):
    now = datetime.fromisoformat(snapshot_time)
    case = identity["run_id"]
    suspect = members[8] if case == "card-slow" else members[0]
    card = placement[suspect]
    common = dict(identity, source="synthetic", schema_version=1)

    def event(name, offset, *, asset, status=None, **fields):
        component, log_source, level, message = EVENT_FIELDS[name]
        event_time = now + timedelta(milliseconds=offset)
        return dict(common, event_id=f"{identity['cluster_id']}:{case}:{identity['attempt_id']}:{identity['step_id']}:{name}",
                    **{"@timestamp": event_time.isoformat(),
                       "observed_at": (event_time + timedelta(milliseconds=80)).isoformat()},
                    event_type=name, component=component, log_source=log_source, severity=level, message=message,
                    status=status or ("normal" if level == "info" else "active"), device=asset, **fields)

    def endpoint(link, side):
        here, peer = link[side], link["left" if side == "right" else "right"]
        return {"asset": here["device"], "port": here["port"], "peer_device": peer["device"],
                "peer_port": peer["port"], "superpod": link["superpod"], "segment": link["segment"],
                "plane": str(link["plane"]) if link["plane"] is not None else "scale-out", "link_id": link["link_id"]}

    aliases = {"node": card["node"], "rank": suspect, "physical_npu": card["physical_npu"],
               "superpod": card["node"].split("-leaf-")[0]}
    if case == "card-slow":
        yield event("npu_throttling", -140, asset=card["physical_npu"], **aliases,
                    metric_name="sre_sim_npu_a3_trend_frequency_mhz",
                    metric_match={"run_id": case, "device": card["physical_npu"], "node": card["node"]},
                    details={"frequency_mhz": 1050, "temperature_celsius": 86})
    elif case == "lingqu-fault":
        port = endpoint(links["hccs_optical"], "right")
        for name, offset, metric in (("lingqu_rx_power_low", -170, "optical_rx_power_dbm"),
                                      ("lingqu_fec_uncorrectable", -100, "fec_uncorrectable_total")):
            yield event(name, offset, **port, metric_name=f"sre_sim_a3_trend_{metric}",
                        metric_match={"scenario": "lingqu-optical-degrade", "device": port["asset"],
                                      "port": port["port"], "superpod": port["superpod"]})
    elif case == "switch-fault":
        port = endpoint(links["roce_uplink"], "left")
        yield event("roce_congestion", -150, **port, metric_name="sre_sim_a3_trend_egress_queue_bytes",
                    metric_match={"scenario": "roce-congestion", "device": port["asset"],
                                  "port": port["port"], "superpod": port["superpod"]})
        yield event("rdma_retry", -85, asset=card["physical_npu"], port="sim-roce", **aliases,
                    metric_name="sre_sim_npu_a3_trend_roce_retransmit_total",
                    metric_match={"run_id": case, "device": card["physical_npu"], "node": card["node"]})
    elif case == "unknown-path":
        yield event("path_unverified", -150, asset=card["physical_npu"], **aliases)
        for name, metric in (("hbm_ecc_correctable", "ecc_single_total"),
                             ("hbm_ecc_uncorrectable", "ecc_double_total")):
            yield event(name, -80, asset=card["physical_npu"], **aliases, attribution="unverified",
                        metric_name=f"sre_sim_npu_a3_trend_{metric}",
                        metric_match={"run_id": case, "device": card["physical_npu"], "node": card["node"]})
    if case != "healthy":
        yield event("hccl_wait", -30, asset=card["physical_npu"], **aliases,
                    group_id="dp-window-2-3", sequence_id="8:0")
        yield event("step_slow", 0, asset=None)
        yield event("evidence_cleared", 2000, asset=None, status="cleared")
    else:
        yield event("step_normal", 0, asset=None)


def write_events(directory, rows, seeds):
    rows = list(rows)
    directory.joinpath("device-events.ndjson").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    directory.joinpath("device-events.bulk.ndjson").write_text("".join(
        json.dumps({"index": {"_index": INDEX, "_id": row["event_id"]}}) + "\n" +
        json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    evidence = []
    for row in rows:
        if "metric_name" not in row:
            continue
        matches = [seed for seed in seeds if seed["metric"] == row["metric_name"]
                   and all(seed["labels"].get(key) == value for key, value in row["metric_match"].items())]
        if len(matches) != 1:
            raise ValueError(f"expected a unique metric series for {row['event_id']}")
        seed = matches[0]
        event_time = datetime.fromisoformat(row["@timestamp"])
        evidence.append({"event_id": row["event_id"], "source": "synthetic", "metric": seed["metric"],
                         "labels": seed["labels"], "counter": seed["counter"],
                         "samples": [{"phase": "baseline", "@timestamp": (event_time - timedelta(seconds=8)).isoformat(),
                                      "value": seed["baseline"]},
                                     {"phase": "incident", "@timestamp": row["@timestamp"], "value": seed["incident"]}]})
    directory.joinpath("device-metric-evidence.ndjson").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in evidence))
    return len(rows)


def prometheus_events(rows):
    """Project selected log fields for the Nightingale evidence table."""
    lines = ["# TYPE sre_sim_a3_device_event_info gauge"]
    for row in rows:
        labels = {
            "run_id": row["run_id"], "step_id": row["step_id"], "event_time": row["@timestamp"],
            "event_type": row["event_type"], "severity": row["severity"], "component": row["component"],
            "device": row["device"] or "", "port": row.get("port", ""), "message": row["message"],
            "source": "synthetic",
        }
        tags = ",".join(f"{key}={json.dumps(value, ensure_ascii=False)}" for key, value in labels.items())
        lines.append(f"sre_sim_a3_device_event_info{{{tags}}} 1")
    return "\n".join(lines) + "\n"
