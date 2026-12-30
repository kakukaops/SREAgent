"""Semantics for the additional node_exporter fields. Site limits can override built-in candidates.

Keys are fixed catalog names; this registry never accepts expressions from an agent.
Method and unit are shared by the plan validator, evaluator and offline appendix.
"""
from dataclasses import dataclass

from modules.observability.src.npu_metric_catalog import BY_KEY


@dataclass(frozen=True)
class Field:
    method: str
    unit: str
    identity: tuple
    basis: str


HOST = ("node_uid",)
DEVICE = ("node_uid", "device")
MOUNT = ("node_uid", "mountpoint")
WRITE_TIME = "node_disk_write_time_seconds_total"
WRITES = "node_disk_writes_completed_total"
READONLY = "node_filesystem_readonly"
IO_NOW = "node_disk_io_now"
TOTAL = "node_memory_MemTotal_bytes"
FREQUENCY = BY_KEY["frequency_mhz"].official
FIELDS = {
    "node_memory_MemAvailable_bytes": Field("gauge", "B", HOST, "meminfo"),
    TOTAL: Field("gauge", "B", HOST, "meminfo"),
    "node_vmstat_oom_kill": Field("delta", "次", HOST, "vmstat"),
    "node_pressure_memory_waiting_seconds_total": Field("pressure", "0～1", HOST, "pressure"),
    "node_pressure_io_waiting_seconds_total": Field("pressure", "0～1", HOST, "pressure"),
    WRITE_TIME: Field("latency", "秒/次", DEVICE, "diskstats"),
    WRITES: Field("denominator", "次", DEVICE, "diskstats"),
    IO_NOW: Field("gauge", "个", DEVICE, "diskstats"),
    "node_filesystem_avail_bytes": Field("gauge", "B", MOUNT, "filesystem"),
    READONLY: Field("flag", "0/1", MOUNT, "filesystem"),
}
for direction in ("receive", "transmit"):
    for suffix in ("errs", "drop", "bytes"):
        FIELDS[f"node_network_{direction}_{suffix}_total"] = (
            Field("throughput", "B/s", DEVICE, "netdev") if suffix == "bytes"
            else Field("delta", "个", DEVICE, "netdev")
        )


def names(*methods):
    return {key for key, field in FIELDS.items() if field.method in methods}


NPU_TITLES = {
    "frequency_mhz":"AI Core 当前频率（MHz）", "temperature":"芯片温度（℃）",
    "power":"芯片功耗（W）", "voltage":"芯片电压（V）", "hbm_temperature":"HBM 温度（℃）",
    "optical_temp":"光模块温度（℃）", "optical_vcc_mv":"光模块电压（mV）",
    "hccs_rx":"HCCS 接收带宽（GB/s）", "hccs_tx":"HCCS 发送带宽（GB/s）",
    "sio_rx_total":"SIO 接收 CRC 错误", "sio_tx_total":"SIO 发送 CRC 错误",
    "optical_rx_mw":"通道接收光功率（mW）", "optical_tx_mw":"通道发射光功率（mW）",
    "hbm_total_mb":"HBM 总容量（MB）", "hbm_used_mb":"HBM 已用容量（MB）",
    "hbm_util":"HBM 容量利用率（%）", "hbm_bandwidth_util":"HBM 带宽利用率（%）",
    "ecc_single_total":"HBM 单比特累计错误", "ecc_double_total":"HBM 多比特累计错误",
    "ecc_single_current":"HBM 单比特当前错误", "ecc_double_current":"HBM 多比特当前错误",
    "ecc_single_pages":"单比特错误隔离页数", "ecc_double_pages":"多比特错误隔离页数",
    "core_util":"AI Core 利用率（%）", "cube_util":"Cube 利用率（%）",
    "vector_util":"Vector 利用率（%）", "overall_util":"整体利用率（%）",
}
