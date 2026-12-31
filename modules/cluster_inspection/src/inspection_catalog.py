"""Inspection policy data. No online queries or production defaults."""
from dataclasses import dataclass

from . import rule_library, a3_scope

from modules.observability.src.a3_metric_catalog import COUNTERS, PREFIX
from modules.observability.src.metric_names import SWITCH_COUNTER, SWITCH_OPTICAL
from modules.observability.src.npu_metric_catalog import METRICS


@dataclass(frozen=True)
class Check:
    group: str
    name: str
    title: str
    scope: str
    source: str
    kind: str
    rule: str
    follow: str
    status: str


# Inventory provenance, applicability and identity after trustworthy label mapping.
SCOPES = {
    **a3_scope.SCOPES,
    "芯片": ("物理卡与逻辑 Die 分配表，按实际暴露粒度去重", "node_uid,vdie_id"),
    "HBM": ("支持 HBM 的 Die，ECC 项还须核实能力与开关", "node_uid,vdie_id"),
    "HCCS": ("支持 HCCS 的芯片，按芯片汇总", "node_uid,vdie_id"),
    "HCCS链路": ("机型链路表中实际可用的 HDLC 链路，逐编号展开", "node_uid,vdie_id,link"),
    "RoCE": ("启用 RoCE 的 NPU 端点，核实实际 MAC 绑定", "node_uid,vdie_id"),
    "SIO": ("硬件支持且已启用 SIO 的芯片对", "node_uid,vdie_id"),
    "卡侧光口": ("卡侧光口清单，在位以外的读数仅对实装模块检查", "node_uid,vdie_id"),
    "卡侧光道": ("实装光模块已启用的 Lane，按机型展开 X", "node_uid,vdie_id,lane"),
    "交换机": ("设备台账，每个机箱一次，按型号核实传感器", "switch_uid"),
    "交换端口": ("双端链路库存中纳管的交换侧端口，区分管理关闭和应在线", "switch_uid,port"),
    "采样端口": ("双端库存 ∩ 计数器能力 ∩ 本窗采样计划；演示取 selected-links 的交换侧", "switch_uid,port"),
    "RoCE端口": ("已纳管且选中采样的 RoCE 接入或上联端口", "switch_uid,port"),
    "电端口": ("交换侧电互联端口，核对介质和链路规格", "switch_uid,port"),
    "光端口": ("交换侧实装光模块的端口，按模块规格核对", "switch_uid,port"),
    "交换光道": ("双端库存中已接入光功率监测的交换侧 Lane", "switch_uid,port,lane"),
    "主机": ("事故时服务器清单，每个物理节点一次", "node_uid"),
    "容器": ("本轮训练 Pod 和有效容器 cgroup 映射", "node_uid,id"),
    "磁盘": ("训练挂载到实际块设备的有效映射，去除分区与父盘重复", "node_uid,device"),
    "挂载": ("各节点训练数据和检查点实际挂载点", "node_uid,mountpoint"),
    "网卡": ("主机 NIC 清单对应的训练、存储网卡分开核对", "node_uid,device"),
    "作业": ("调度平台的作业清单，按日志核实重启轮次", "namespace,run_id"),
    "阶段": ("作业中已选定上报的 Rank 和阶段；不外推到全体", "namespace,run_id,rank,phase"),
    "采集目标": ("服务发现或抓取配置中的预期实例", "job,instance"),
}

NPU_RULES = {
    "health": "1 正常，0 不健康，−1 未知",
    "network_health": "1 可连通，0 不可连通，−1 未知",
    "error_code": "无错误时可无序列；发现错误码时保留全部后缀并查含义",
    "ecc_enabled": "对照部署策略，要求启用却为 0 才提示配置偏差",
    "processes": "与分配进程数一致；非退出期突然减少或异常占用需核查",
    "frequency_mhz": "同负载频率稳定；持续降低时联查温度、功耗和限频",
    "temperature": "在机型允许区间；升温伴随降频或超告警线需复核",
    "power": "同负载功耗稳定；骤降或触及配置功耗上限需复核",
    "voltage": "在硬件额定区间；越界或突变时核实供电",
    "hbm_total_mb": "与卡型和分配容量相符；容量突变查重分配",
    "hbm_used_mb": "不超分配总量；持续增长逼近容量时查内存事件",
    "hbm_util": "同批次占用稳定；持续接近容量上限时查分配失败",
    "hbm_bandwidth_util": "同负载带宽利用率稳定；持续饱和或突降查负载变化",
    "hbm_temperature": "在机型温度范围；超限或升温伴随 ECC 增量需复核",
    "optical_present": "预期实装为 1；应在位却为 0 时核实拔插",
    "optical_temp": "按模块温度规格；越界查散热",
    "optical_vcc_mv": "按模块电压规格；越界查供电",
    "optical_rx_mw": "对照模块接收功率范围；偏弱查对端发光和衰减",
    "optical_tx_mw": "对照模块发射功率范围；越界联查对端接收",
}
for keys, rule in [
    ("core_util cube_util vector_util overall_util", "同阶段利用率稳定；持续偏离同角色时先查等待、供数和负载"),
    ("ecc_single_total ecc_single_current", "单比特错误无新增；增加时查纠错趋势，当前计数须核实重置语义"),
    ("ecc_double_total ecc_double_current", "多比特错误无新增；新增优先核实内存错误事件"),
    ("ecc_single_pages ecc_double_pages", "隔离页数稳定；新隔离页与容量下降需复核"),
    ("hccs_rx hccs_tx", "同流量下带宽稳定；下降或双向失衡时核对对端；−1 无效"),
    ("hccs_crc_total sio_rx_total sio_tx_total roce_rx_error_total roce_tx_error_total roce_fcs_total",
     "错误计数无新增；增加时核实双端、复位和介质状态"),
    ("roce_rx_total roce_tx_total", "有业务时包速率匹配负载；骤降或收发失衡查路径"),
    ("roce_retransmit_total", "重传占发送包比例处于同载基线；明显上升查丢包"),
    ("roce_cnp_rx_total roce_cnp_tx_total roce_ecn_total roce_pfc_rx_total roce_pfc_tx_total",
     "按同流量事件率对照；持续增多且吞吐降低才提示拥塞"),
]:
    NPU_RULES.update(dict.fromkeys(keys.split(), rule))

NETWORK = "查 HCCL / VRP 同窗事件、端口对端和实际路径"
DEVICE = "查 CANN、设备错误码和 Pod 事件，失败 Pod 才可按需调用 FaultDiag"
HOST = "查节点系统日志、容器限额、Pod 事件与同机其他作业"
DISK = "查挂载、内核 I/O 错误、存储服务日志及同后端节点"
JOB = "查训练日志、保存与评估标记、Pod 重启和 MindCluster 作业事件"
NATIVE = "已有字段"
SIM = "仅模拟"
PLAN = "候选接入"


def npu_checks():
    for item in METRICS:
        key = item.key
        scope = next((v for k, v in (
            ("hccs_crc", "HCCS链路"), ("hccs", "HCCS"), ("sio", "SIO"), ("roce", "RoCE"),
            ("optical_rx", "卡侧光道"), ("optical_tx", "卡侧光道"), ("optical", "卡侧光口"),
            ("ecc", "HBM"), ("hbm", "HBM")) if key.startswith(k)), "芯片")
        kind = "累计" if item.counter else "趋势"
        if key in ("health", "network_health", "ecc_enabled", "optical_present"):
            kind = "状态"
        if key == "error_code":
            kind = "事件"
        follow = NETWORK if scope not in ("芯片", "HBM") or key == "network_health" else DEVICE
        yield Check("NPU", item.official, key + " · " + item.label.split(" Lane")[0].replace("模拟链路 2", "链路 CRC").replace("模拟故障码", "错误码"),
                    scope, "MindCluster NPU Exporter", kind, NPU_RULES[key], follow, "接口映射")


PORT_RULES = {
    "crc_errors_total": ("CRC 错误", "无新增；增加查介质、光功率和对端"),
    "fec_corrected_total": ("已纠正 FEC", "按流量归一后稳定；持续增加查信号质量"),
    "fec_uncorrectable_total": ("不可纠正 FEC", "无新增；增加优先查物理层"),
    "link_down_total": ("链路断开", "无计划外新增；排除维护和端口重配置"),
    "ecn_marks_total": ("ECN 标记", "标记率接近同载基线；升高时联查队列"),
    "cnp_total": ("CNP 报文", "事件率接近同载基线；持续升高查拥塞"),
    "pfc_pause_total": ("PFC 暂停", "同载暂停率稳定；持续增多查流控传播"),
    "retransmits_total": ("重传", "重传比例稳定；升高查丢包和拥塞"),
    "discards_total": ("RoCE 丢弃", "无异常增长；按方向、队列和流量复核"),
    "port_rx_packets_total": ("收包", "同流量接收速率稳定；突降查对端发送"),
    "port_tx_packets_total": ("发包", "同流量发送速率稳定；突降查上游供数"),
    "port_discards_total": ("端口丢弃", "无异常增长；增量与收发流量和队列同查"),
}


def fabric_checks():
    for key in sorted(COUNTERS):
        title, rule = PORT_RULES[key]
        scope = "RoCE端口" if key in ("ecn_marks_total", "cnp_total", "pfc_pause_total", "retransmits_total", "discards_total") else "采样端口"
        yield Check("网络", PREFIX+"trend_"+key, title, scope, "A3 趋势回放", "累计", rule, NETWORK, SIM)
    for name, title, scope, kind, rule in [
        ("port_link_up", "在线状态", "交换端口", "状态", "应在线为 1；计划外为 0 查端口事件"),
        ("port_link_speed_bytes_per_second", "协商速率", "交换端口", "趋势", "符合设计速率；降速查介质和协商"),
        ("port_rx_bytes_per_second", "接收流量", "交换端口", "趋势", "同载稳定；突降或接近上限查对端"),
        ("port_tx_bytes_per_second", "发送流量", "交换端口", "趋势", "同载稳定；突降或接近上限查对端"),
        ("electrical_hilink_snr_db", "电链路信噪比", "电端口", "趋势", "对照线路规格，持续偏低联查 FEC"),
        ("optical_rx_power_dbm", "端口接收光功率", "光端口", "趋势", "按接收规格复核低光和衰减"),
        ("optical_tx_power_dbm", "端口发送光功率", "光端口", "趋势", "按发射规格复核越界和对端接收"),
    ]:
        yield Check("网络", PREFIX+"live_"+name, title, scope, "A3 端口回放", kind, rule, NETWORK, SIM)
    for name, title, rule in [
        ("health", "机箱健康", "1 正常，其他值查状态定义和告警"),
        ("temperature_celsius", "机箱温度", "规格内；超限查风扇与环境温度"),
        ("power_watts", "机箱功率", "供电预算内；突变查电源"),
        ("cpu_utilization_ratio", "交换 CPU", "同载稳定；持续高占用查控制面"),
        ("memory_utilization_ratio", "交换内存", "同载稳定；不断增长查资源告警"),
        ("fan_ok", "风扇", "1 正常，0 查风扇告警"),
        ("psu_ok", "电源", "1 正常，0 查供电冗余"),
        ("uptime_seconds", "运行时间", "连续递增；回落查重启与维护"),
    ]:
        yield Check("网络", PREFIX+"switch_"+name, title, "交换机", "A3 机箱回放",
                    "状态" if name in ("health", "fan_ok", "psu_ok") else "趋势", rule, NETWORK, SIM)
    yield Check("网络", SWITCH_COUNTER, "入向丢弃", "采样端口", "交换机映射适配器", "累计",
                "丢弃无异常增长；增量与接收流量同查", NETWORK, NATIVE)
    yield Check("网络", SWITCH_OPTICAL, "接收光功率 dBm", "交换光道", "交换机映射适配器", "趋势",
                "按模块规格判越界；负 dBm 本身不表示异常", NETWORK, NATIVE)

# Scope, field, meaning, comparison, policy. Candidate names are disabled until verified.
EXTRA = [
    ("采集目标", "up", "抓取成功", "状态", "1 成功，0 抓取失败；实例消失另查服务发现"),
    ("作业", "sre_training_step_duration_seconds", "已完成 Step 耗时", "趋势", "在可比历史中筛查作业耗时偏移，独立步数需核对步号"),
    ("作业", "sre_training_last_step_timestamp_seconds", "最近完成时间", "状态", "对照历史推进间隔，延迟时先查日志与采集心跳"),
    ("阶段", "sre_training_phase_duration_seconds", "阶段耗时", "趋势", "同角色同负载稳定；拉长时查取数、计算或通信记录"),
    ("阶段", "sre_training_phase_cpu_seconds", "阶段 CPU 时间", "趋势", "与阶段墙钟联合观察，显著偏离查调度和等待"),
    ("主机", "node_pressure_cpu_waiting_seconds_total", "CPU 等待", "累计", "等待秒数增量除以窗口秒数；持续高于同载基线查争用"),
    ("容器", "container_cpu_cfs_periods_total", "调度周期", "累计", "活跃时有增量；无增量不能计算限流比例"),
    ("容器", "container_cpu_cfs_throttled_periods_total", "限流周期", "累计", "除以同期调度周期增量，高于配额基线查限流"),
    ("主机", "node_load1", "主机负载", "趋势", "按核数和工作量比较，持续偏高查运行队列和 I/O"),
    ("主机", "node_memory_MemAvailable_bytes", "可用内存", "趋势", "高于主机保留量；持续下降查回收与 OOM"),
    ("主机", "node_memory_MemTotal_bytes", "物理内存", "趋势", "与台账相符；变化时复核重启及资产"),
    ("主机", "node_vmstat_oom_kill", "OOM 终止", "累计", "无新增；新增核对被终止的进程与容器"),
    ("主机", "node_pressure_memory_waiting_seconds_total", "内存等待", "累计", "单位时间增量稳定；持续上升查内存回收"),
    ("主机", "node_pressure_io_waiting_seconds_total", "I/O 等待", "累计", "单位时间增量稳定；上升查块设备与挂载"),
    ("网卡", "node_network_receive_errs_total", "主机收包错误", "累计", "无新增；增加核对网卡和交换机对端"),
    ("网卡", "node_network_transmit_errs_total", "主机发包错误", "累计", "无新增；增加查驱动复位与对端"),
    ("网卡", "node_network_receive_drop_total", "主机接收丢弃", "累计", "丢弃率稳定；升高时查网卡缓冲和 CPU"),
    ("网卡", "node_network_transmit_drop_total", "主机发送丢弃", "累计", "丢弃率稳定；升高查队列与限速"),
    ("网卡", "node_network_receive_bytes_total", "主机接收字节", "累计", "同负载速率稳定；骤降或饱和查业务流向"),
    ("网卡", "node_network_transmit_bytes_total", "主机发送字节", "累计", "同负载速率稳定；骤降或饱和查业务流向"),
    ("磁盘", "node_disk_reads_completed_total", "读完成次数", "累计", "有读请求时持续推进；无完成时不算平均时延"),
    ("磁盘", "node_disk_read_time_seconds_total", "累计读时长", "累计", "时长增量除以完成次数增量；高于同负载基线查读延迟"),
    ("磁盘", "node_disk_writes_completed_total", "写完成次数", "累计", "有写请求时持续推进；无完成时不算平均时延"),
    ("磁盘", "node_disk_write_time_seconds_total", "累计写时长", "累计", "时长增量除以写完成次数增量；升高查检查点写入"),
    ("磁盘", "node_disk_io_now", "在途 I/O", "趋势", "同负载稳定；持续排队且完成率下降查阻塞"),
    ("挂载", "node_filesystem_avail_bytes", "可用空间", "趋势", "高于容量保留线；低位查写满及配额"),
    ("挂载", "node_filesystem_readonly", "只读状态", "状态", "可写目标为 0；预期可写却只读时查挂载故障"),
]

PROBES = {"node_pressure_cpu_waiting_seconds_total", "node_disk_reads_completed_total",
          "node_disk_read_time_seconds_total"}


def catalog():
    yield from npu_checks()
    yield from fabric_checks()
    for name, title, scope, kind, rule in [
        ("electrical_lane_width", "电链路宽度", "电端口", "趋势", "符合设计宽度；降宽查训练与误码"),
        ("optical_temperature_celsius", "光模块温度", "光端口", "趋势", "规格内；越界查散热"),
        ("optical_supply_voltage_volts", "光模块电压", "光端口", "趋势", "规格内；越界查供电"),
        ("optical_module_present", "光模块在位", "光端口", "状态", "应在位为 1；缺失查拔插"),
        ("optical_rx_alarm", "接收告警", "光端口", "状态", "0 正常；1 核对接收光功率"),
        ("optical_media_snr_db", "光路信噪比", "光端口", "趋势", "规格内；降低查光路与误码"),
        ("optical_lane_rx_power_dbm", "通道接收功率", "交换光道", "趋势", "对照模块范围，低光查对端发射"),
        ("optical_lane_tx_power_dbm", "通道发送功率", "交换光道", "趋势", "对照模块范围，异常查激光器"),
        ("optical_lane_tx_bias_amperes", "发射偏置电流", "交换光道", "趋势", "对照模块范围，漂移查温度与器件"),
        ("optical_lane_host_snr_db", "主机侧信噪比", "交换光道", "趋势", "规格内；降低查电侧接口"),
        ("optical_lane_media_snr_db", "介质侧信噪比", "交换光道", "趋势", "规格内；降低查光纤和介质"),
        ("egress_queue_bytes", "出口排队", "RoCE端口", "趋势", "同流量队列稳定；积压查 ECN 与 PFC"),
    ]:
        yield Check("网络", PREFIX+name, title, scope, "A3 端口快照", kind, rule, NETWORK, SIM)
    for scope, name, title, kind, rule in EXTRA:
        if scope in ("作业", "阶段"):
            group, source, status, follow = "训练", "CPU Demo", SIM, JOB
        elif scope == "采集目标":
            group, source, status, follow = "采集", "Prometheus", PLAN, "查抓取目标、授权、错误和采集心跳"
        else:
            group, source, status, follow = "主机", "node_exporter", PLAN, HOST
            if scope in ("磁盘", "挂载"):
                group, follow = "存储", DISK
            elif scope == "网卡":
                group, follow = "网络", NETWORK
            elif scope == "容器":
                source = "cAdvisor"
            if name in rule_library.FIELDS:
                status = "按策略接入"
            if name in PROBES or scope == "容器":
                status = "已有回放"
        yield Check(group, name, title, scope, source, kind, rule, follow, status)
    for scope, key, title in (("采样端口", "port_state", "端口回放状态"), ("交换机", "device_state", "设备回放状态")):
        yield Check("网络", PREFIX+key, title, scope, "A3 派生状态", "状态",
                    "仅用于回放。1 为样本正常，3 为有异常信号，设备 0 为未采样；不重复计为独立证据", NETWORK, SIM)

    for name, field in a3_scope.FIELDS.items():
        kind = ("累计" if field.method.startswith("rate_") or field.method in ("cpu","increase") else
                "状态" if field.method in ("one","zero","fall","rise","condition","waiting") else "趋势")
        yield Check(field.group, name, field.title, field.scope, field.source, kind, field.rule,
                    field.guard, "需现场映射" if field.source=="训练日志适配" else "接口映射")


WINDOWS = {
    "状态": "查最近 3 个抓取周期，核实最新时刻及状态变化",
    "事件": "查事故前后各 5 分钟，保留事件时间和全部错误码",
    "趋势": "若按窗内偏移检查，至少 23 点。独立阈值或双基线按登记条件",
    "累计": "增量至少两点，按相邻速率或比值检查窗内偏移需 24 点",
}


def selector(check):
    """Return a scoped placeholder selector, not an executable query against a live system."""
    if check.source.startswith("A3 "):
        keys = ["superpod", "device"]
        if check.scope != "交换机":
            keys.append("port")
        if check.scope == "交换光道":
            keys.append("lane")
        if check.source in ("A3 端口快照", "A3 趋势回放", "A3 派生状态"):
            keys.append("scenario")
        if check.source == "A3 端口快照":
            keys.append("phase")
    else:
        keys = ["cluster_id"] + [k for k in SCOPES[check.scope][1].split(",")
                                 if k not in ("link", "lane") or not check.name.endswith("_X")]
    labels = ",".join(f'{key}="${{{key}}}"' for key in keys)
    return check.name + "{" + labels + "}"
