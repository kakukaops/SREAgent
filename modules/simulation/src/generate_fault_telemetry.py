"""Generate deterministic, cross-source telemetry for fault isolation replay."""
import argparse
import json
import random
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from modules.common.json_file import save_json
from modules.step_trace.src.evidence.resource_evidence import (
    HCCS_CRC, NATIVE_NPU, SWITCH_COUNTER, compare_resources,
)
from modules.observability.src.a3_native_logs import bulk_lines, normalize_line
from modules.observability.src.a3_switch_telemetry import switch_samples
from modules.topology.src.fabric_links import link_id
from modules.topology.src.import_rank_snapshots import import_snapshot

CASES = ("healthy", "workload-change", "checkpoint", "npu-throttle", "host-contention",
         "storage-slow", "network-slow", "unknown-path", "missing-clock", "missing-rank",
         "stalled", "collection-gap", "rescheduled", "transient-slow", "missing-transfer",
         "dual-npu-throttle", "graph-bad-fit", "rescheduled-unverified", "hccs-crc")
RESCHEDULE_CASES = {"rescheduled", "rescheduled-unverified"}
SWITCH_MAPPING = {"model": "synthetic-vrp", "firmware": "synthetic", "fields": {
    "rx_discards": ["counters", "ingress_discard"], "rx_power_dbm": ["optics", "rx_dbm"],
}}
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
RANKS = range(4)
METRICS = {
    "training_step_duration_seconds": "训练 Step 耗时",
    "training_tokens": "当前 Step 有效 tokens",
    "training_tokens_per_second": "有效吞吐",
    "training_sequence_length": "输入序列长度",
    "training_expected_ranks": "预期 rank 数",
    "training_reported_ranks": "上报 rank 数",
    "training_collection_delay_seconds": "采集延迟",
    "training_last_completed_step_timestamp_seconds": "最近成功步的 Unix 时间",
    "training_collector_up": "采集器可用",
    "training_job_running": "作业仍在运行",
    "training_stage_info": "训练阶段",
    "npu_compute_active_ratio": "NPU 计算活跃占比",
    "npu_clock_hertz": "NPU 实际频率",
    "npu_power_watts": "设备功耗",
    "npu_temperature_celsius": "设备温度",
    "npu_hbm_bytes_per_second": "HBM 吞吐",
    "npu_errors_total": "设备错误累计数",
    "host_cpu_psi_ratio": "CPU 压力占比",
    "host_cpu_runqueue": "运行队列深度",
    "host_cpu_throttled_ratio": "CPU 配额限流占比",
    "host_pcie_bytes_per_second": "主机 PCIe 传输速率",
    "storage_io_latency_seconds": "存储读延迟",
    "storage_queue_depth": "存储队列深度",
    "storage_retries_total": "存储重试累计数",
    "network_port_bytes_per_second": "端口实际吞吐",
    "network_port_speed_bytes_per_second": "端口标称速率",
    "network_ecn_marks_total": "ECN 标记累计数",
    "network_pfc_pause_total": "PFC 暂停累计数",
    "network_retransmits_total": "网络重传累计数",
    "hccl_collective_bytes": "同次 collective 消息量",
    "hccl_collectives_total": "已报告 collective 累计次数",
    "hccl_transfer_seconds": "传输耗时",
    "hccl_arrival_skew_seconds": "组内到达偏差",
    "hccl_clock_error_seconds": "跨 rank 时钟误差边界",
}


def binding(rank, case, step):
    suffix = "c" if case in RESCHEDULE_CASES and rank == 2 and step >= 9 else "ab"[rank // 2]
    asset = {
        "node": f"node-{suffix}", "physical_npu": f"{suffix}-{rank % 2}",
        "node_uid": f"sim-{case}-node-{suffix}",
        "exporter_vdie_id": f"sim-{case}-{suffix}-{rank % 2}",
        "storage_device": "nvme0n1", "container_cgroup_id": f"/sim/{suffix}/rank-{rank}",
        "pod_uid": f"pod-{suffix}-{rank}",
        "nic": f"nic-{suffix}", "port": f"100GE1/0/{ord(suffix) - 96}",
        "switch": "lingqu-l2-1" if case == "hccs-crc" else "leaf-1",
        "switch_uid": f"sim-{case}-switch", "hccs_link": "2", "optical_lane": "0",
        "fabric_plane": "hccs" if case == "hccs-crc" else "roce",
        "rack": f"rack-{suffix}",
        "verified_paths": [] if case == "unknown-path" else ["fabric-a"],
    }
    asset["physical_links"] = physical_links(asset, rank)
    return asset


def physical_links(asset, rank):
    """Two-end link inventory, using the same schema as the large A3 replay."""
    hccs = asset["fabric_plane"] == "hccs"
    card = {"device": asset["physical_npu"], "node_uid": asset["node_uid"],
            "port": "sim-hccs-p2" if hccs else "sim-roce"}
    switch = asset["switch"]
    first = f'{asset["node"]}/l1-p2' if hccs else switch
    first_port = f"sim-chip-{rank % 2 + 1}" if hccs else f"100GE1/0/{10 + rank}"
    first_end = {"device": first, "port": first_port}
    witness = {"device": switch, "port": asset["port"], "device_uid": asset["switch_uid"]}
    if not hccs:
        first_end["device_uid"] = asset["switch_uid"]
    pairs = [
        ("hccs_electrical" if hccs else "roce_access", card, first_end),
        ("hccs_optical" if hccs else "roce_uplink",
         {"device": first, "port": "sim-uplink-p2"} if hccs else witness,
         witness if hccs else {"device": "roce-spine-a", "port": f'sim-from-{asset["node"]}'}),
    ]
    links = []
    for segment, left, right in pairs:
        row = {"superpod": "sim-a3-01", "segment": segment, "plane": 2 if hccs else None,
               "source": "synthetic", "left": left, "right": right,
               "source_ref": "synthetic/fabric-inventory/links.ndjson"}
        links.append(dict(row, link_id=link_id(row)))
    return links


def prometheus_text(samples):
    groups = {}
    for sample in samples:
        groups.setdefault(sample.split("{", 1)[0], []).append(sample)
    lines = []
    for name, description in METRICS.items():
        metric = "sre_sim_" + name
        values = groups.get(metric)
        if values:
            kind = "counter" if name.endswith("_total") else "gauge"
            lines.extend([f"# HELP {metric} {description}", f"# TYPE {metric} {kind}", *values])
    return "\n".join(lines) + "\n"


def write_openmetrics(path, samples):
    grouped = {}
    for row in samples:
        grouped.setdefault(row["metric"], []).append(row)
    with path.open("w") as output:
        for metric, rows in sorted(grouped.items()):
            family = metric.removesuffix("_total")
            output.write(f"# TYPE {family} {'gauge' if family == metric else 'counter'}\n")
            for row in rows:
                labels = ",".join(f"{key}={json.dumps(value)}" for key, value in sorted(row["labels"].items()))
                output.write(f'{metric}{{{labels}}} {row["value"]} {row["timestamp_ms"] / 1000:.3f}\n')
        output.write("# EOF\n")


def write_native(directory, name, samples):
    write_openmetrics(directory / f"{name}.openmetrics", samples)
    (directory / f"{name}-index.ndjson").write_text("".join(json.dumps(row) + "\n" for row in samples))


def rank_snapshot(base, case, step, observed):
    servers, nodes, pods, inventory = {}, {}, [], []
    links = {}
    namespace = base["namespace"]
    uid = f"sim-{case}-workload"
    for rank in RANKS:
        asset = binding(rank, case, step)
        node = asset["node"]
        host = f"192.0.2.{ord(node[-1]) - 96}"
        server = servers.setdefault(host, {"server_id": host, "device": []})
        server["device"].append({"device_id": str(rank % 2), "rank_id": str(rank)})
        nodes[node] = {"metadata": {"name": node, "uid": asset["node_uid"]}}
        token = f"Ascend910-{rank % 2}"
        pods.append({"metadata": {"namespace": namespace, "uid": asset["pod_uid"],
                                  "ownerReferences": [{"uid": uid}],
                                  "annotations": {"huawei.com/AscendReal": token}},
                     "spec": {"nodeName": node}, "status": {"phase": "Running", "hostIP": host}})
        physical = asset.pop("physical_links")
        links.update((row["link_id"], row) for row in physical)
        inventory.append(dict(asset, device_id=str(rank % 2), allocation_token=token,
                              fabric_link_ids=[row["link_id"] for row in physical]))
    return {"identity": base, "workload_uid": uid, "expected_ranks": list(RANKS),
            "source": "synthetic", "observed_at": observed.isoformat(), "pods": {"items": pods},
            "nodes": {"items": list(nodes.values())}, "inventory": inventory,
            "rank_table": {"kind": "ConfigMap", "metadata": {"namespace": namespace,
                           "ownerReferences": [{"uid": uid}]},
                           "data": {"hccl.json": json.dumps({"status": "completed",
                                                            "server_list": list(servers.values())})}},
            "communication_groups": [{"id": "dp0", "members": list(RANKS)}],
            "fabric_links": list(links.values())}


def execution_graph(phases, bindings, collective, *, bad_fit):
    activities = []
    rank_ends = []
    for evidence in phases:
        rank, phase = evidence["rank"], evidence["phase"]
        activity_id = f"{rank}:{phase}"
        asset = bindings[rank]
        resource = f"physical_npu:{asset['physical_npu']}" if phase == "compute" else f"node:{asset['node']}"
        first_phase = phase == "compute"
        activities.append({"id": activity_id, "after": [] if first_phase else [activities[-1]["id"]],
                           "duration_ms": evidence["duration_ms"], "healthy_ms": evidence["healthy_ms"],
                           "resource": resource})
        if phase == "data":
            rank_ends.append(activity_id)
    activities.append({"id": collective["sequence_id"], "after": rank_ends,
                       "duration_ms": collective["transfer_ms"],
                       "healthy_ms": collective["healthy_transfer_ms"], "resource": "path:fabric-a"})
    if bad_fit:
        # Deliberately supply a graph whose dependency timing disagrees with the measured Step.
        activities.append({"id": "tail", "after": [collective["sequence_id"]], "duration_ms": 40})
    return {"verified_dependencies": True, "activities": activities}


def create_case(root, case, seed, namespace):
    rng = random.Random(f"{seed}:{case}")
    base = {"cluster_id": "synthetic-a3", "namespace": namespace, "run_id": case, "attempt_id": "attempt-1"}
    identity = dict(base, step_id="8")
    current, healthy, events, metrics, index, scrapes = [], [], [], [], [], {}
    native_samples, raw_events, raw_sources, switch_rows = [], [], [], []
    last_complete = int(START.timestamp())
    counters, native_counters = {}, {}
    timestamps = {}

    for step in range(1, 11):
        ts = START + timedelta(seconds=2 * step)
        elapsed = int(ts.timestamp() * 1000)
        scrapes[step] = []
        active = step == 8 if case == "transient-slow" else 6 <= step <= 8
        abnormal = active and case in {
            "npu-throttle", "host-contention", "storage-slow", "network-slow", "unknown-path",
            "missing-clock", "missing-rank", "transient-slow", "missing-transfer",
            "dual-npu-throttle", "graph-bad-fit", "hccs-crc", *RESCHEDULE_CASES,
        }
        missing = active and case in {"stalled", "collection-gap"}
        missing_rank = active and case == "missing-rank"
        coverage = [] if missing else [0, 1, 2] if missing_rank else list(RANKS)
        stage = "checkpoint" if active and case == "checkpoint" else "train"
        workload = (active and case == "workload-change") or (step >= 9 and case == "rescheduled-unverified")
        tokens = 200 if workload else 100
        path_slow = abnormal and case in {"network-slow", "unknown-path", "hccs-crc"}
        host_slow = abnormal and case == "host-contention"
        storage_slow = abnormal and case == "storage-slow"
        throttled = abnormal and not (path_slow or host_slow or storage_slow or missing_rank
                                      or case == "missing-transfer")
        duration = None if missing else (140 if abnormal or workload or stage == "checkpoint" else 100) + rng.randrange(-1, 2)
        if not missing:
            last_complete = int(ts.timestamp())
            timestamps[step] = elapsed
        step_data = {"step_id": str(step), "stage": stage, "config": "a3-dp4", "tokens": tokens,
                     "duration_ms": duration}
        step_labels = dict(base, source="synthetic")
        sample_labels = dict(step_labels, step_id=str(step))

        def event(kind, **data):
            events.append(dict(sample_labels, **{"@timestamp": ts.isoformat(), "kind": kind}, **data))

        def metric(name, value, **labels):
            if value is None:
                return
            fields = dict(step_labels, **labels)
            rendered = ",".join(f"{key}={json.dumps(str(val), ensure_ascii=False)}" for key, val in sorted(fields.items()))
            line = f"sre_sim_{name}{{{rendered}}} {value}"
            metrics.append(f"{line} {elapsed}")
            scrapes[step].append(line)
            index.append({"timestamp_ms": elapsed, "step_id": str(step), "metric": f"sre_sim_{name}",
                          "labels": fields, "value": value})

        def counter(name, delta, **labels):
            key = name, tuple(sorted(labels.items()))
            counters[key] = counters.get(key, 0) + delta
            metric(name, counters[key], **labels)

        event("step", **{key: value for key, value in step_data.items() if key != "step_id"},
              baseline=step <= 5, expected_ranks=list(RANKS), reported_ranks=coverage, completed=not missing,
              collected_at=(ts + timedelta(milliseconds=80)).isoformat() if not missing else None)
        for name, value in {
            "training_step_duration_seconds": duration / 1000 if duration else None,
            "training_tokens": tokens if not missing else None,
            "training_tokens_per_second": tokens * 1000 / duration if duration else None,
            "training_sequence_length": tokens,
            "training_expected_ranks": len(RANKS), "training_reported_ranks": len(coverage),
            "training_collection_delay_seconds": .08 if not missing else None,
            "training_last_completed_step_timestamp_seconds": last_complete,
            "training_collector_up": int(not (active and case == "collection-gap")),
            "training_job_running": 1,
        }.items():
            metric(name, value)
        metric("training_stage_info", 1, stage=stage)

        bindings = {rank: binding(rank, case, step) for rank in RANKS}

        def add_native(name, value, *, cumulative=False, **labels):
            if cumulative:
                key = name, tuple(sorted(labels.items()))
                native_counters[key] = native_counters.get(key, 0) + value
                value = native_counters[key]
            native_samples.append({"metric": name, "value": value, "timestamp_ms": elapsed - 250,
                                   "labels": dict(labels, cluster_id=base["cluster_id"])})

        ready = {}
        phases = []
        for rank, asset in bindings.items():
            node = asset["node"]
            slow_rank = throttled and (rank == 2 or (case == "dual-npu-throttle" and rank == 0))
            slow_host = host_slow and node == "node-b"
            slow_storage = storage_slow and node == "node-b"
            if rank in coverage:
                phase_values = {"compute": (95 if slow_rank else 55, 55),
                                "host": (50 if slow_host else 10, 10),
                                "data": (55 if slow_storage else 15, 15)}
                ready[str(rank)] = sum(timing[0] for timing in phase_values.values())
                for phase, (actual, baseline) in phase_values.items():
                    evidence = {"rank": rank, "phase": phase, "duration_ms": actual,
                                "healthy_ms": baseline, "wait_excluded": True, "comparable": stage == "train" and not workload}
                    event("rank_phase", **evidence, **{key: value for key, value in asset.items()
                                                        if key != "physical_links"})
                    phases.append(dict(evidence, **{key: asset[key] for key in
                                                    ("node", "node_uid", "pod_uid", "physical_npu")}))
            npu_values = {
                "npu_compute_active_ratio": .51 if slow_rank else .66 if abnormal else .82,
                "npu_clock_hertz": 1_050_000_000 if slow_rank else 1_600_000_000,
                "npu_power_watts": 305 if slow_rank else 260,
                "npu_temperature_celsius": 88 if slow_rank else 62,
                "npu_hbm_bytes_per_second": 340_000_000_000 if slow_rank else 520_000_000_000,
            }
            for name, value in npu_values.items():
                metric(name, value, node=node, device=asset["physical_npu"])
            counter("npu_errors_total", 0, node=node, device=asset["physical_npu"])
            device_labels = {"node_uid": asset["node_uid"], "vdie_id": asset["exporter_vdie_id"], "id": str(rank % 2)}
            for native, (normalized, scale) in NATIVE_NPU.items():
                add_native(native, npu_values[normalized] / scale, **device_labels)
            # Per-rank cgroup and device streams have separate identities and units.
            cgroup = {"node_uid": asset["node_uid"], "id": asset["container_cgroup_id"]}
            for name, delta in (("container_cpu_cfs_periods_total", 200),
                                ("container_cpu_cfs_throttled_periods_total", 62 if slow_host else 1)):
                add_native(name, delta, cumulative=True, **cgroup)
            for name, delta in (("npu_chip_info_rx_ecn_num", 120), ("npu_chip_mac_rx_pfc_pkt_num", 14),
                                ("npu_chip_mac_tx_pfc_pkt_num", 6), ("npu_chip_roce_new_pkt_rty_num", 4)):
                add_native(name, delta if path_slow and case != "hccs-crc" else 0,
                           cumulative=True, **device_labels)
            add_native(HCCS_CRC + "2", 10 if path_slow and case == "hccs-crc" else 0,
                       cumulative=True, **device_labels)

        for node in sorted({asset["node"] for asset in bindings.values()}):
            hot = node == "node-b"
            asset = next(asset for asset in bindings.values() if asset["node"] == node)
            uid = asset["node_uid"]
            port = asset["port"]
            add_native("node_pressure_cpu_waiting_seconds_total", 1.04 if hot and host_slow else .04,
                       cumulative=True, node_uid=uid)
            add_native("node_disk_reads_completed_total", 100, cumulative=True,
                       node_uid=uid, device=asset["storage_device"])
            add_native("node_disk_read_time_seconds_total", 6 if hot and storage_slow else .4, cumulative=True,
                       node_uid=uid, device=asset["storage_device"])
            switch_key = SWITCH_COUNTER, port
            native_counters[switch_key] = native_counters.get(switch_key, 0) + (
                16 if path_slow and case != "hccs-crc" else 0)
            switch_row = dict(model=SWITCH_MAPPING["model"], firmware=SWITCH_MAPPING["firmware"],
                              cluster_id=base["cluster_id"], switch_uid=asset["switch_uid"],
                              port=port, lane=asset["optical_lane"],
                              event_time=(ts - timedelta(milliseconds=250)).isoformat(),
                              data={"counters": {"ingress_discard": native_counters[switch_key]},
                                    "optics": {"rx_dbm": -12 if path_slow and case == "hccs-crc" else -3}})
            switch_rows.append(switch_row)
            native_samples.extend(switch_samples(switch_row, SWITCH_MAPPING))
            for name, value in {
                "host_cpu_psi_ratio": .52 if hot and host_slow else .02,
                "host_cpu_runqueue": 28 if hot and host_slow else 3,
                "host_cpu_throttled_ratio": .31 if hot and host_slow else .005,
                "host_pcie_bytes_per_second": 2_000_000_000 if hot and host_slow else 8_000_000_000,
                "storage_io_latency_seconds": .06 if hot and storage_slow else .004,
                "storage_queue_depth": 32 if hot and storage_slow else 2,
                "network_port_bytes_per_second": 11_000_000_000 if path_slow else 26_000_000_000,
                "network_port_speed_bytes_per_second": 50_000_000_000,
            }.items():
                scope = {"switch": asset["switch"], "port": port} if name.startswith("network_") else {}
                metric(name, value, node=node, **scope)
            counter("storage_retries_total", 7 if hot and storage_slow else 0, node=node)
            for name, delta in (("network_ecn_marks_total", 120), ("network_pfc_pause_total", 14),
                                ("network_retransmits_total", 4)):
                counter(name, delta if path_slow and case != "hccs-crc" else 0,
                        node=node, port=port, switch=asset["switch"])

        collective = {
            "group_id": "dp0", "sequence_id": f"{step}:0", "members": list(RANKS),
            "ready_ms": ready, "clock_error_ms": None if active and case == "missing-clock" else 1,
            "clock_alignment_ref": None if active and case == "missing-clock" else "synthetic-clock",
            "healthy_arrival_skew_ms": 5,
            "transfer_ms": None if active and case == "missing-transfer" else 60 if path_slow else 20,
            "healthy_transfer_ms": 20,
            "same_operation_and_bytes": not workload,
        }
        if case in {"network-slow", "unknown-path", "hccs-crc"}:
            collective["transport"] = "hccs" if case == "hccs-crc" else "roce"
        if case in {"network-slow", "hccs-crc"}:
            collective.update(verified_paths=["fabric-a"], path_evidence_ref=f"synthetic/{case}/{step}")
            collective["path_links"] = {"fabric-a": {
                str(rank): [link["link_id"] for link in asset["physical_links"]] for rank, asset in bindings.items()
            }}
        if not missing:
            known_skew = len(ready) == len(RANKS) and collective["clock_error_ms"] is not None
            skew = max(ready.values()) - min(ready.values()) if known_skew else None
            event("collective", **collective, bytes=4_194_304 * (2 if workload else 1),
                  arrival_skew_ms=skew)
            metric("hccl_collective_bytes", 4_194_304 * (2 if workload else 1), group="dp0")
            counter("hccl_collectives_total", 1, group="dp0")
            metric("hccl_arrival_skew_seconds", skew / 1000 if skew is not None else None, group="dp0")
            clock_error = collective["clock_error_ms"]
            transfer = collective["transfer_ms"]
            metric("hccl_clock_error_seconds", clock_error / 1000 if clock_error is not None else None, group="dp0")
            metric("hccl_transfer_seconds", transfer / 1000 if transfer is not None else None, group="dp0")

        if abnormal and case in {"dual-npu-throttle", "graph-bad-fit", "network-slow"}:
            graph = execution_graph(phases, bindings, collective, bad_fit=case == "graph-bad-fit")
            step_data["execution_graph"] = graph
            event("execution_graph", **graph)

        if step == 8:
            observed = ts - timedelta(milliseconds=250)
            cann_clock = observed.strftime("%Y-%m-%d-%H:%M:%S.%f")
            cann_clock = cann_clock[:-3] + "." + cann_clock[-3:]
            port = bindings[2]["port"]
            logs = {
                "npu-throttle": ("cann", f"[EVENT] RUNTIME(123,trainer):{cann_clock} [runtime.cc:11] simulated event_id=0x80C98001"),
                "hccs-crc": ("hccl", f"[INFO] HCCL(123,trainer):{cann_clock} [hccl.cc:11] [LocalRank Key Info]userRank[2] hostIp[192.0.2.2] devicePhyId[0] deviceIp[192.0.2.102] superPodId[0]"),
                "network-slow": ("vrp", f"{observed:%Y-%m-%d %H:%M:%S}.750+00:00 leaf-1 %%01IFNET/4/INBWRATEEXCEED(l): Interface {port} simulated congestion"),
            }
            if case in logs:
                family, line = logs[case]
                source = dict(bindings[2], family=family, source="synthetic", timezone="UTC",
                              cluster_id=base["cluster_id"], collected_at=ts.isoformat(),
                              source_ref=f"{case}/{family}.log")
                raw_sources.append((family, line, source))
                raw_events.append(normalize_line(line, source, 1))
            scenario_events = {
                "npu-throttle": ("npu_health", "npu_throttling", "warning", "NPU 热降频"),
                "host-contention": ("host", "cpu_pressure", "warning", "主机 CPU 压力升高"),
                "storage-slow": ("storage", "read_latency", "warning", "存储读延迟和重试增长"),
                "network-slow": ("network", "roce_congestion", "warning", "拥塞和重传上升"),
                "collection-gap": ("collector", "scrape_gap", "warning", "采集器缺报"),
                "stalled": ("training", "step_stalled", "error", "训练无新 Step"),
            }
            if case in RESCHEDULE_CASES:
                scenario_events[case] = ("runtime", "device_unavailable", "error", "NPU 不可用并触发模拟重调度")
            if case in scenario_events:
                component, event_type, severity, message = scenario_events[case]
                event("device_event", component=component, event_type=event_type,
                      severity=severity, message=message, **bindings[2])
            if case == "dual-npu-throttle":
                for rank in (0, 2):
                    event("device_event", component="npu_health", event_type="npu_throttling",
                          severity="warning", message="NPU 热降频", **bindings[rank])

        if stage == "checkpoint" or step == 9:
            event("checkpoint", checkpoint_id="ckpt-9" if step == 9 else "scheduled", valid=True)
        if case in RESCHEDULE_CASES and step == 9:
            verified = case == "rescheduled"
            event("device_event", component="runtime", event_type="device_reassigned", severity="info",
                  message="恢复后 rank 绑定到备用设备", previous_device=binding(2, case, 8)["physical_npu"],
                  **bindings[2])
            recovery = {"checkpoint_valid": True, "spare_capacity": True, "compatible_placement": True,
                        "operator_approved": verified, "same_workload_verified": verified}
            if verified:
                recovery["verified_recovery_step_ms"] = duration
            event("restart", restart_id="restart-2", checkpoint_id="ckpt-9",
                  incident_step_id="8", excluded_resources=["node-b/b-0"], recovery_step_ms=duration, **recovery)
        if step <= 5:
            healthy.append(step_data)
        else:
            current.append(dict(step_data, rank_phases=phases, collectives=[collective] if not missing else []))

    directory = root / case
    directory.mkdir(parents=True)
    (directory / "prometheus.prom").write_text(prometheus_text(metrics))
    scrape_dir = directory / "scrapes"
    scrape_dir.mkdir()
    for step, samples in scrapes.items():
        (scrape_dir / f"step-{step:02}.prom").write_text(prometheus_text(samples))
    (directory / "metric-index.ndjson").write_text("".join(json.dumps(row) + "\n" for row in index))
    write_native(directory, "npu-exporter", [row for row in native_samples if row["metric"] in NATIVE_NPU])
    write_native(directory, "native-resource", native_samples)
    save_json(directory / "switch-mapping.json", SWITCH_MAPPING)
    (directory / "switch-telemetry.ndjson").write_text("".join(json.dumps(row) + "\n" for row in switch_rows))
    for family, line, source in raw_sources:
        (directory / f"{family}.log").write_text(line + "\n")
        save_json(directory / f"{family}.source.json", source)
    if raw_events:
        (directory / "native-events.bulk.ndjson").write_text("".join(line + "\n" for line in bulk_lines(raw_events)))
    bulk = []
    case_id = case if namespace == "training" else f"{namespace}-{case}"
    for position, event_data in enumerate(events):
        bulk.extend([{"index": {"_index": "sre-synthetic-training", "_id": f"{case_id}-{position}"}}, event_data])
    (directory / "elasticsearch.bulk.ndjson").write_text("".join(json.dumps(row) + "\n" for row in bulk))

    path = Path(*base.values())
    snapshots = [rank_snapshot(base, case, 8, START)]
    if case in RESCHEDULE_CASES:
        snapshots.append(rank_snapshot(base, case, 9, START + timedelta(seconds=18)))
    for position, snapshot in enumerate(snapshots):
        save_json(directory / "rank-snapshots" / f"{position:02}.json", snapshot)
        import_snapshot(root / "input/topology", snapshot)
    links = {}
    for snapshot in snapshots:
        observed = snapshot["observed_at"]
        active = {row["link_id"]: row for row in snapshot["fabric_links"]}
        for identifier in links.keys() - active.keys():
            if links[identifier]["valid_to"] is None:
                links[identifier]["valid_to"] = observed
        for identifier, row in active.items():
            links.setdefault(identifier, dict(row, valid_from=observed, valid_to=None))
    fabric = directory / "fabric-inventory"
    fabric.mkdir()
    (fabric / "links.ndjson").write_text("".join(json.dumps(row) + "\n" for row in links.values()))
    window = {"identity": identity, "source": "synthetic", "healthy": healthy, "steps": current,
              "topology": {str(rank): binding(rank, case, 8) for rank in RANKS}}
    target_step = next(item for item in current if item["step_id"] == identity["step_id"])
    target_step["resource_evidence"] = compare_resources(
        (dict(sample, metric=sample["metric"].removeprefix("sre_sim_")) for sample in index),
        timestamps, healthy, target_step,
    )
    if case in RESCHEDULE_CASES:
        window["recovery"] = recovery
    save_json(root / "input/fault-windows" / path / "8.json", window)
    target = START + timedelta(seconds=16)
    return {"case": case, "identity": identity, "event_time": target.isoformat(), "es_documents": len(events),
            "prometheus_samples": len(metrics)}


def generate(output, cases, seed, *, namespace="training"):
    if not re.fullmatch(r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?", namespace):
        raise ValueError("invalid Kubernetes namespace")
    output.mkdir(parents=True)
    metadata = [create_case(output, case, seed, namespace) for case in cases]
    save_json(output / "manifest.json", {"source": "synthetic", "seed": seed, "cases": metadata,
                                        "native_npu_reference": {"product": "Atlas 900 A3 SuperPoD",
                                                                 "hdk_family": "26.1.x", "npu_exporter": "26.2.0"},
                                        "metric_catalog": {f"sre_sim_{key}": val for key, val in METRICS.items()}})


def bundle_backends(output, cases):
    backend = output / "backend"
    backend.mkdir()
    samples = []
    with (backend / "events.bulk.ndjson").open("w") as logs:
        for case in cases:
            directory = output / case
            for name in ("metric-index.ndjson", "native-resource-index.ndjson"):
                with (directory / name).open() as rows:
                    samples.extend(json.loads(row) for row in rows)
            for name in ("elasticsearch.bulk.ndjson", "native-events.bulk.ndjson"):
                path = directory / name
                if path.is_file():
                    logs.write(path.read_text())
    write_openmetrics(backend / "metrics.openmetrics", samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New output directory")
    parser.add_argument("--case", action="append", choices=CASES, help="Repeat to generate a subset")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--namespace", default="training", help="Namespace used to register replay evidence")
    parser.add_argument("--backend-bundle", action="store_true", help="Bundle all samples for backend import")
    args = parser.parse_args()
    try:
        cases = tuple(dict.fromkeys(args.case or CASES))
        generate(args.output, cases, args.seed, namespace=args.namespace)
        if args.backend_bundle:
            bundle_backends(args.output, cases)
    except FileExistsError:
        parser.exit(2, "Output directory already exists; choose a new path.\n")
    except ValueError as error:
        parser.error(str(error))
    print(args.output / "manifest.json")
