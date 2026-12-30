"""Build offline recommendations from the inspection catalog. No production policy or I/O to services."""
from collections import Counter
from html import escape
from pathlib import Path

from ..src.publication import library_rows
from modules.cluster_inspection.src.inspection_catalog import SCOPES, catalog
from modules.observability.src.npu_metric_catalog import METRICS as NPU
from .fleet_budget import plan_for
from ..src.fleet import prepare
from ..src import a3_scope

OUTPUT = Path(__file__).parents[1] / "docs/rule-research.html"
KEYS = {item.official: item.key for item in NPU}
RULES = {}


def bind(names, method, scene, condition, guard):
    for key in names.split():
        if key in RULES:
            raise ValueError(key)
        RULES[key] = (method, scene, condition, guard)


bind("health network_health", "状态", "N1", "同一有效样本中 0 记异常，1 记该时点正常。记录最后异常点和最近有效状态。", "−1 或缺样为未知。网络不可达并不能识别故障端。")
bind("error_code", "稀疏事件", "N1", "按设备、代码和事件时间去重，查对应型号及固件的严重度表。", "无错误时可无序列。主字段不含其余 1–9 个后缀，不能声称查全。")
bind("ecc_enabled", "规格", "N2", "策略要求开启而采到 0，报 ECC 配置偏差。", "需核对该设备的 ECC 能力和变更窗口。")
bind("processes", "规格", "N3", "实际进程数偏离调度预期且跨过启动宽限期，核对 PID 与容器。", "共享设备、重启、弹性伸缩可合法改变数量。")
bind("frequency_mhz", "基线", "N3", "在同负载下频率向下越过健康带，并与温度或功耗约束同窗。", "空闲降频、时钟策略变化和上游停供均可形成低值。")
bind("core_util cube_util vector_util overall_util", "辅助", "N3", "保留同角色、同负载利用率低位或突变区间，结合计算或供数时间。", "不同计算引擎不可互为基线，四个读数不可当四票。")
bind("temperature hbm_temperature optical_temp switch_temperature_celsius optical_temperature_celsius", "规格", "N3", "按对应芯片、HBM、机箱或光模块的工作温区判越界，保留持续时间。", "缺机型允许范围只能报告偏离。不同传感器不可共用阈值。")
bind("power voltage optical_vcc_mv switch_power_watts optical_supply_voltage_volts optical_lane_tx_bias_amperes", "规格", "N3", "校验单位与传感器层级，对照额定区间或配置功率封顶，查同时发生的供电告警。", "芯片和板卡功耗不能互换。运行负载变化可导致功耗波动。")
bind("hbm_total_mb node_memory_MemTotal_bytes", "规格", "N2", "与有效容量台账比较。无配置变更时的容量回落需复核。", "逻辑切分、保留内存及 MB 与字节口径先对齐。")
bind("hbm_used_mb hbm_util", "比值", "N2", "同芯片同采样时刻计算已用量 / 可用总量，核对上报百分比。低余量再查分配失败。", "分母须为正且口径一致。高占用可来自预分配。")
bind("hbm_bandwidth_util hccs_rx hccs_tx", "辅助", "N3", "比较同负载带宽利用率或收发速率，识别突降、饱和及失衡。", "HCCS 此两项为带宽读数，不做计数差分。−1 为读取失败。")
bind("ecc_single_total ecc_double_total", "增量", "N2", "同一生命周期中 Δ>0 记新增错误，单比特与多比特分列。多比特优先查事件。", "历史绝对值大不代表本窗新增。与当前数不累加。")
bind("ecc_single_current ecc_double_current ecc_single_pages ecc_double_pages", "状态变化", "N2", "比较相邻有效读数，当前错误数上升或隔离页增加记状态变化。", "计数和页数不等价。未确认单调性时不能按累计计数器求速率。")
bind("hccs_crc_total", "增量", "L1", "按实际 HDLC 编号核实接收 CRC flit 增量，联查同链路对端。", "排除 −1。A3 SuperPoD 编号 1–7，Atlas 9000 A3 为 2–7。")
bind("sio_rx_total sio_tx_total", "增量", "L1", "同一 SIO 端点、同方向新增错包时，核对同机链路与设备事件。", "SIO 与 RoCE 分属不同平面，不能相加或配对。")
bind("roce_rx_total roce_tx_total port_rx_packets_total port_tx_packets_total", "辅助", "L2", "计算各方向包速率并作为同端同向归一化分母。", "空闲期零流量合法，不能除以零或跨层级比较包数。")
bind("roce_rx_error_total roce_tx_error_total roce_fcs_total crc_errors_total fec_uncorrectable_total node_network_receive_errs_total node_network_transmit_errs_total", "增量", "L1", "同端同方向 Δ>0 标记本窗错误，记录速率、对端及链路事件。", "帧错、纠错块和包错口径不同，不直接相加。")
bind("fec_corrected_total", "基线", "L1", "按有效时长或受保护块数归一，持续超越同规格基线才提示信号劣化。", "已纠错不等于丢包。没有总块数时不能宣称误码率。")
bind("roce_retransmit_total retransmits_total", "比值", "L2", "同端同窗重传增量 / 同层发送包增量，升高联查丢弃与队列。", "重传口径需核对分母是否含重发。只表示负担，不等于丢包概率。")
bind("roce_cnp_rx_total roce_cnp_tx_total roce_pfc_rx_total roce_pfc_tx_total roce_ecn_total cnp_total pfc_pause_total ecn_marks_total", "基线", "L2", "保留 RX/TX 与优先级，按同负载事件率比较。联查拥塞标记、队列和有效吞吐。", "PFC 帧数不能换算暂停时长。ECN、CNP 与 PFC 各自有独立启用条件。")
bind("discards_total port_discards_total sre_a3_switch_interface_rx_discards_total node_network_receive_drop_total node_network_transmit_drop_total", "增量", "L2", "按对应端口和方向核实丢弃新增，再比较单位时间或同向包占比。", "不能跨设备、方向或队列求比。区分策略丢弃、拥塞和主机缓冲不足。")
bind("link_down_total", "增量", "L1", "Δ>0 记断链事件，核对端口管理状态与 VRP 日志。", "排除维护及主动重配。最近链路已恢复也要保留历史事件。")
bind("port_link_up optical_present optical_module_present electrical_lane_width port_link_speed_bytes_per_second", "规格", "L1", "按物料和启用状态核对在位、在线、协商速率与宽度，低于预期记偏差。", "未配模块和管理关闭端口不要求在线。不能把电口按光口检查。")
bind("port_rx_bytes_per_second port_tx_bytes_per_second", "比值", "L2", "各方向 B/s 除以同时点协商 B/s，分别观察接近线速与突然回落。", "双工两向不相加。B/s 不等于 bit/s。")
bind("electrical_hilink_snr_db optical_media_snr_db optical_lane_host_snr_db optical_lane_media_snr_db", "规格", "L1", "按介质、通道、速率与调制方式的下限核对 SNR。", "不同链路规格不可套统一阈值。")
bind("optical_rx_mw optical_tx_mw optical_rx_power_dbm optical_tx_power_dbm sre_a3_switch_optical_rx_power_dbm optical_lane_rx_power_dbm optical_lane_tx_power_dbm", "规格", "L1", "按方向和 Lane 对照收发允许功率。仅正 mW 可换算为 10×log10(mW) dBm。", "负 dBm 可以正常。核对发射端与对端接收的实际光路和通道。")
bind("optical_rx_alarm", "状态", "L1", "回放 1 表示接收告警，检查光功率、模块状态和端口时间。", "模拟枚举只能用于回放，生产需按厂商告警位解析。")
bind("switch_health switch_fan_ok switch_psu_ok", "状态", "L3", "回放中 1 为正常，风扇和电源为 0 时检查冗余与告警。", "硬件冗余可能仍有效。生产状态码需匹配型号。")
bind("switch_cpu_utilization_ratio switch_memory_utilization_ratio egress_queue_bytes", "基线", "L3", "同负载下 CPU、内存或端口队列高于基线，结合控制面事件与业务吞吐。", "机箱级指标不能定位具体端口，瞬时队列水位不等于持续拥塞。")
bind("switch_uptime_seconds", "状态变化", "L3", "同设备运行时长回退检查重启、设备身份和维护记录。", "不可跨重启拼接增量，采集端变化不能作为设备重启证据。")
bind("up", "状态", "Q1", "0 表示该目标本次抓取失败，1 表示抓取成功，独立核对服务发现和时效。", "目标消失可无序列。成功抓取也不代表全部业务指标正常。")
bind("sre_training_step_duration_seconds", "基线", "J1", "对比相同训练阶段、配置和工作量下的历史更新，保留超时步的实际结束时间。", "最近值会重复抓取，按实际更新去重。保存、评估与重算切换分开。")
bind("sre_training_last_step_timestamp_seconds", "状态变化", "J1", "用观测时刻减最近完成时间。超过作业允许更新间隔时查采集及进程状态。", "超时不能直接判停滞、节点故障或数据缺失。")
bind("sre_training_phase_duration_seconds sre_training_phase_cpu_seconds", "辅助", "J1", "同一步、同角色比较墙钟和进程 CPU 时间，作为取数、主机或等待方向的线索。", "CPU 时间可能多线程累加。墙钟减 CPU 不能直接当网络等待。")
bind("node_pressure_cpu_waiting_seconds_total node_pressure_memory_waiting_seconds_total node_pressure_io_waiting_seconds_total", "比值", "H1", "分别计算等待秒增量 / 观测秒数。与同类主机健康时段比较压力占时。", "不能跨资源相加。主机压力不能直接归因某个容器。")
bind("container_cpu_cfs_periods_total", "辅助", "H1", "有效调度周期增量为限流比例分母，核实容器仍活跃。", "空闲或重建导致分母为零时比例未知。")
bind("container_cpu_cfs_throttled_periods_total", "比值", "H1", "同 cgroup 限流周期增量 / 调度周期增量。异常升高核对配额。", "结果表示发生限流的周期比例，无法推出 CPU 时间占比。")
bind("node_load1", "辅助", "H1", "用同机型核数与同负载历史比较一分钟负载，联合压力与 I/O 复核。", "负载包含不可中断等待，不能直接当作 CPU 使用率。")
bind("node_memory_MemAvailable_bytes", "比值", "H1", "剩余可用量 / 物理总量，按主机保留策略查低余量与内存压力。", "只凭低余量不能认定 OOM。")
bind("node_vmstat_oom_kill", "增量", "H1", "新增后按内核日志核对受害进程、容器和所属作业。", "其他租户的 OOM 不证明本作业受害。")
bind("node_network_receive_bytes_total node_network_transmit_bytes_total", "辅助", "L2", "同网卡分方向计算字节速率，匹配该接口承载的实际业务流。", "区分存储、训练和管理网，聚合接口与成员口不得重复计数。")
bind("node_disk_reads_completed_total node_disk_writes_completed_total", "辅助", "D1", "读写分别取完成次数增量，作为平均时长分母。", "无完成可能空闲，也可能有在途请求，需查队列。")
bind("node_disk_read_time_seconds_total node_disk_write_time_seconds_total", "比值", "D1", "分别按同设备读或写耗时增量 / 同向完成数增量计算秒/次。", "无完成或分母跨设备时结果未知。块设备平均时延不能代替远端服务耗时。")
bind("node_disk_io_now", "辅助", "D1", "在途请求数高且完成率下降，核对阻塞时间与内核日志。", "这是瞬时量，不能做计数器速率。")
bind("node_filesystem_avail_bytes", "规格", "D1", "对照挂载点剩余空间与作业容量保留线，联查配额及写入失败。", "检查点峰值与长期空间泄漏需分离。")
bind("node_filesystem_readonly", "规格", "D1", "应可写的目标挂载变为只读时查文件系统事件。", "只读数据集是合法配置，先核对挂载用途。")
bind("port_state device_state", "派生展示", "Q1", "回放状态 3 为派生异常，1 为样本正常，设备 0 为未采样。回查对应原始输入。", "来源是已使用的指标，不得作为独立旁证重复投票。")


def metric_key(name):
    key = name.removeprefix("sre_sim_a3_")
    return KEYS.get(name, key.removeprefix("trend_").removeprefix("live_"))


for name, field in a3_scope.FIELDS.items():
    scene = {"存储":"D1","训练":"J1","Kubernetes":"J1","网络":"L2","主机":"H1","NPU":"N1"}[field.group]
    bind(name,field.method,scene,field.rule,field.guard)


def checks():
    items = list(catalog())
    keys = [metric_key(c.name) for c in items]
    if len(keys) != len(set(keys)) or set(keys) != set(RULES):
        raise ValueError(f"Unmapped or duplicate catalog entries: {set(keys) ^ set(RULES)}")
    classes = {r["metric"]:r["source"] for r in library_rows()}
    for c, key in zip(items, keys):
        yield c, classes[c.name], RULES[key]

SCENES = {
    "Q1": ("采集与事件完整性", "按 job、instance、设备和时间核对发现清单、预期频率、抓取结果与最新样本时间。出现丢目标、up=0 或截断，先记录采集异常。", "仅标记对应数据源缺口。设备采集失败时，另一来源的有效硬件告警仍可独立展示。", "一台采集机覆盖多节点，整片同时空白不能判为多机故障。"),
    "J1": ("训练真的变慢了吗", "同一作业与尝试，按已完成更新去重。对照配置、实际工作量和相同训练阶段的健康窗口，检查耗时、吞吐、最近更新时间与作业日志。", "确认作业时间窗。节点信号应能与作业有效部署对应，确有依赖路径才列作相关对象。", "计划保存、数据切换或评估变慢时单列。无新完成记录时不能给出持续慢步已确认结论。"),
    "N1": ("NPU 或网络状态异常", "单卡状态 0 已是局部异常。若同一物理 Die 的错误码、CANN 复位或链路事件在有效时间区间内，再标注事件关联。", "已核实的卡与节点 UID，可同时列多台。网卡不可达时还需查实际对端。错误日志可能与状态来自同一次底层报告，需标同源。", "−1 未知。主机日志无卡号时只能匹配主机。故障后重建的 Pod 不继承旧卡结论。"),
    "N2": ("HBM 纠错与容量", "同 Die 生命周期多比特错误增量 > 0，核对当前错误数、隔离页变化与设备事件。另行比较 HBM 已用比例、预期容量和分配失败日志。", "错误新增与容量不足分别报告。设备异常能定位到卡时附节点。分配失败本身无法证明硬件故障。", "单次读取历史累计数无法证明当期异常。训练预分配带来的高占用不能作为硬件故障的独立证据。"),
    "N3": ("频率、散热与供给", "同负载频率持续低，芯片或 HBM 温度超过批准规格，核对温控或功率限制事件。同步查看实际工作量和利用率。", "报告该 Die 的降频和温度共现。只有明确限制事件才能称为限频记录。多设备同机时也核对机箱与主机。", "取数停顿可先使利用率下降，再使频率降低。没有同载对照时仅保留数值。"),
    "H1": ("主机或容器资源压力", "同 cgroup 限流比例升高，主机 CPU PSI 上升，容器所在节点与训练进程吻合。内存方向按可用比例下降、内存 PSI 与 OOM 日志核对。", "分别报告容器配额或主机压力。按出事时的 Pod UID、cgroup 与 node_uid 回查。", "主机 PSI 升高不代表某训练容器必定限流。Pod 重建切段。其他租户的 OOM 不归到本作业。"),
    "D1": ("本地 I/O 或共享存储", "同块设备读时增量 / 完成增量升高，联合 I/O PSI、队列积压、训练读阶段和内核超时日志。多台同挂载异常时核实同一后端与服务端记录。", "定位到客户机卷或共享服务范围。不应把共享故障的全部客户机认定为自身异常。", "零完成无平均时延。远端文件系统与本地盘无明确映射时，不得套用本地盘证据。"),
    "L1": ("链路与光模块", "按事故时双端库存匹配 fabric、端口、Lane、方向。接收光功率越界并伴本端 CRC 或不可纠正 FEC 新增，核对对端发送、VRP 告警和掉线。", "输出双端链路、端口和关联主机，不能从单侧误码决定究竟哪端损坏。缺显式业务路径时不绑定到具体任务流。", "功率为负 dBm 可以正常。仅有已纠错 FEC 或未连接端口 Down 不能证明异常链路。"),
    "L2": ("RoCE 拥塞与重传", "同一已验证路径与优先级，核实队列和 ECN 标记上升、接收端回发 CNP、发送端收到 CNP，联查 PFC、丢弃、重传及吞吐变化。", "按实际可得字段列出拥塞线索和共享影响域。状态有方向，PFC 需结合实际启用情况。", "ECN 可正常工作而无故障。暂停帧传播方向不足以证明源头。仅有邻近端口不能推断该作业流量经过。"),
    "L3": ("交换机机箱异常", "同 switch_uid 上风扇、电源或重启告警，核对温度、运行时间和多个端口同窗掉线。检查维护计划及供电域。", "机箱或已知故障部件。受影响节点只作为拓扑范围展示。", "机箱 CPU 高但数据平面流量正常时只能报控制面压力。单条上行故障可能影响多端口。")
}


def counterexample():
    """The production summary removes sample order. Compare two synthetic input histories."""
    from ..src.batch import run_batch
    name = "node_disk_reads_completed_total"
    plan = dict(batch_id="research", cluster_id="lab", source="synthetic", start_ms=1000, end_ms=4000,
                inventory=[dict(node_uid="A", device="sda")], metrics=[name])

    def project(values):
        def fetch(source, path, fields, timeout):
            if source == "es":
                return dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                            hits=dict(total=dict(value=0, relation="eq"), hits=[]))
            series = dict(metric=dict(__name__=name, cluster_id="lab", **plan["inventory"][0]),
                          values=[[i, str(v)] for i, v in enumerate(values, 1)])
            return dict(status="success", data=dict(resultType="matrix", result=[series]))

        resource = run_batch(plan, fetch=fetch, trusted_prom=True)["metrics"][0]["resources"][0]
        return {k: v for k, v in resource.items() if k != "rule"}  # Original projection before rule evaluation.

    a, b = project([0, 5, 10, 20]), project([0, 10, 5, 20])
    if a != b:
        raise RuntimeError("Sample projection changed; review the counterexample before publishing")


def counts():
    for size in (1024, 8192):
        for unique in (False, True):
            plan = plan_for(size)
            if unique:
                for i, row in enumerate(plan["groups"][0]["inventory"]):
                    row["vdie_id"] = f"die-{i:05d}"
            _, jobs, _, _ = prepare(plan, 128)
            yield (size, "跨主机唯一" if unique else "复用槽号", len(jobs["prom"]),
                   sum(len(j[2]) for j in jobs["prom"]))


INTRO = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>巡检 · 162 项判定及跨指标关联</title>
<style>
body{font:16px/1.7 system-ui,sans-serif;color:#16334a;background:#f2f6fa;margin:auto;max-width:1340px;padding:3vw}
nav a{margin-right:1em}a{color:#065c7b}a:hover{text-decoration-thickness:2px}header{margin-top:1em;padding:1.6em;color:white;background:#123451;border-radius:14px}header b{color:#adf0db}h1,h2{line-height:1.35}h2{margin-top:1.7em}section{overflow:auto;border:1px solid #d2e0e9;background:white;border-radius:12px;margin:1em 0}
td,th{padding:12px;border-bottom:1px solid #dbe5ed;vertical-align:top;overflow-wrap:anywhere;text-align:left}th{background:#d6ecea}table{border-collapse:collapse;min-width:830px;width:100%;table-layout:fixed}tr:nth-child(even){background:#f8fafb}
code{font:14px/1.5 monospace;display:block;overflow-wrap:anywhere}small{color:#47637d}tr:target{background:#ffefc8}
form{background:#f2f6fa;position:sticky;top:0;padding:.45em 0}select,input,button{max-width:100%;font-size:15px;padding:.55em;margin:2px;border:1px solid #90a7b4;border-radius:6px}li{margin:.6em 0}
.flow{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;padding:1em}.flow div{background:#e7f4ee;border-radius:8px;padding:1em}aside{background:#fff1d8;padding:14px;border-radius:8px}
@media print{form,nav{display:none}body{font-size:10px}code{font-size:9px}table{min-width:0}section{overflow:visible}tr{break-inside:avoid}tr[hidden]{display:table-row}}
</style>
<nav><a href="index.html">巡检首页</a><a href="inspection-catalog.html">查询矩阵</a><a href="#join">10 项关联场景</a><a href="#rules">逐项检索</a><a href="#proof">验证反例</a><a href="#source">证据</a></nav>
<header>2026-12-28　/　夜莺 v9.4.0　/　规则研究与离线对照
<h1>一个异常信号，能支持什么结论？</h1>
<p>直接信号覆盖健康状态与错误计数新增。本页记录关联思路。各项实际判定和来源见<a style='color:white' href='../../../docs/system/inspection-rule-sources.html'>规则台账</a>，现场阈值与采集覆盖仍待核验。</p>
<p>@@COUNTS@@</p></header>
<h2>先判断证据，再判断对象</h2>
<section class="flow"><div><b>1　核实范围</b><br>库存、对象适用性、采样计划、有效期与来源</div><div><b>2　判断单项</b><br>状态、事件、增量、比值、规格或基线偏移</div><div><b>3　对齐多项</b><br>同一实体、同一时间、同一负载与真实依赖</div><div><b>4　限定输出</b><br>设备异常、节点证据、共享域、独立线索或未决</div></section>
<p>假设某卡在 10:02 上报健康 0，10:03 恢复 1。保留窗口内异常和最近有效状态，两者分开报告。若 10:04 又出现 −1 或采样中断，当前状态未知。该主机可能存在硬件异常，但尚不能据此认定这是作业变慢的原因。</p>
<ol>
<li><b>身份。</b>同一 cluster_id、source、inventory_revision，以及样本时刻满足 valid_from ≤ t &lt; valid_to 的绑定。生产与合成分开。Die、端口、交换机、块设备或容器必须有各自的稳定键。对作业再匹配 namespace、run_id、attempt_id、Pod UID。跨重启、迁移或设备重置须分段，不沿用当前部署。</li>
<li><b>时间。</b>固定 UTC 事件窗。保留原始采样时间、来源时钟误差、采集周期 T 和入库延迟。状态读数仅证明采样时点，累计变化只定位在相邻有效点之间。按各自误差和已核实的报告延迟扩展区间，区间相交仅称“可能同窗”。只有前一区间上界早于后一区间下界时才能报告先后。无误差界不得排序。不能因为落在同一 5 分钟查询窗就建立因果。</li>
<li><b>缺证。</b>先分计划内、计划外、范围未知。只有计划内且完整查询无有效样本才可记缺测。状态未知、采集失败和截断要分别标注。若有效异常点已经出现，即使其他批失败也保留局部事实，并声明不完整。未覆盖的设备不记正常。未上报错误码属稀疏事件语义。</li>
<li><b>结论。</b>按实体、事件种类和重叠时间窗去重。不同 Die 同一节点只计一个 node_uid，并保留全部卡证据。同一底层事件生成的指标、日志和派生面板保留共同来源，不能重复计票。节点异常、受影响对象及共享域分栏。缺业务归属时只报物理事实。遇到训练中断交独立流程，现有 FaultDiag 仅为已核实的失败 Pod 申请。</li>
</ol>
<h2>判定方法与阈值来源</h2>
<section><table><tr><th>方法</th><th>可实现的判据</th><th>取舍与未决条件</th></tr>
<tr><td>状态与稀疏事件</td><td>仅按对应版本的字典解析。NPU 健康和网络状态的有效 0 可记一次本地异常。无需等待其他指标投票。</td><td>最近值只在新鲜度达标时代表当前。错误码须查型号和严重度定义，不能把数值大小当严重度。</td></tr>
<tr><td>规格和配置</td><td>以厂商型号、固件、模块级别、端口用途、分配配额和维护窗口确定边界。保存规格的版本与来源。</td><td>缺规格不设统一温度、频率、光功率、限流或时延阈值。示例值不得直接进入报警配置。</td></tr>
<tr><td>计数器增量</td><td>同序列至少两个有效原始点，分段计算 Δc = c₂ − c₁，速率为 Δc / Δt。新增错误与长期累计分开。Prometheus 用 rate 时先逐序列再聚合。</td><td>相邻下降要核实复位、回绕或换绑。跨界增量未知。rate 与 increase 含外推，不用于精确声称发生 N 次。对接口只写“次数”的字段需先核实单调性、清零周期及无效值。</td></tr>
<tr><td>比值与基线</td><td>分子分母必须同窗、同方向、同层级、同实体。检查分母正且满足现场最小业务量。可比基线按型号、角色、训练阶段、负载、配置分桶，比较当前与健康窗口差值。</td><td>低流量、不同时间跨度、状态量被当计数器、业务切换均不判断。可用吞吐或负荷归一化但不跨不相关对象求比。</td></tr>
<tr><td>辅助与派生</td><td>补充工作量、阶段变化、同域关联和排查方向。派生标签应能追溯原始输入。</td><td>利用率低、只见单端等待、PFC 增量或面板标红均不能单独确认为异常节点。</td></tr></table></section>
<aside><b>以下初值仅用于离线试验。</b>复用已有 5 分钟观察窗。建议以采集周期 T 为单位，超过 3T 没有新点时当前状态标为未知。对连续型偏移，至少找 20 个同负载健康窗，按与当前点相同粒度采样，以中位数 m 为中心，MAD 为绝对偏差中位数。建议当有害方向变化超过 max(经批准的最小业务差值 δ，3 × 1.4826 × MAD)，且连续三个独立有效点成立时才标偏移候选。没有 δ、历史不足或采样间断时保留趋势，不自动报异常。复用同一个末值不能计作多点。状态 0、错误码及明确故障事件单独保留，不套连续条件。现场必须以标注事件和正常时段核验。</aside>
<h2 id="join">10 项跨指标关联场景</h2>
<p>每行说明证据支持的最大范围。规则只引用已接入数据。条件不足时返回未决。下方指标行点击场景编号即可回查。</p>
<section><table><tr><th style="width:17%">场景</th><th>组合与顺序</th><th>允许的结论</th><th>反例与降级</th></tr>@@SCENES@@</table></section>
<h2 id="proof">可复核的工程反例</h2>
<h3>只看首末值会漏掉计数回退</h3>
<p>调用现有 run_batch 的合成后端，输入同一分钟内的四个连续读完成计数。序列 A 为 [0, 5, 10, 20]，序列 B 为 [0, 10, 5, 20]。仅保留旧版统计摘要时两个样本完全相同，均为四点、首 0、末 20、最小 0、最大 20。B 的中间回退使完整增量不可直接判定。现行规则在本地压缩前核对相邻点，发生回退时保留未决。无需把明细发给模型。</p>
<h3>真实身份布局可能改变覆盖预算</h3>
<p>MindCluster v26.2.0 的 vdie_id 可作为 NPU 唯一标识。使用 fleet.prepare 做两组本地计划试算，每主机八个目标、每目标八项指标，每批最多 128 个目标。只有标识布局发生变化，未对数据源发请求。</p>
<section><table><tr><th>目标数</th><th>vdie_id 布局</th><th>指标批次</th><th>指标请求</th></tr>@@COST@@</table></section>
<p>全局唯一标识布局下 8,192 个目标需要 8,192 次指标请求。默认 512 次配额在此例最多覆盖 6.25% 的目标指标对，还未扣除超时。实际值由现场映射决定。应先按授权库存预估覆盖，不得为减少批次而改写或省略真实 UID。</p>
<h3>仅有主机或交换机日志时不能自动下钻</h3>
<p>当前 batch.log_request 的字段投影和 parse_logs 输出只保留节点或交换机范围、事件时间、分类和引用等。即使原始日志解析器获得了 physical_npu、端口或 Pod 信息，此处仍不足以关联到唯一卡或 Lane。应在受控范围内按引用回查原始对象标识和有效路径，缺失时保持主机或交换机级别。缺时间、样本覆盖不足与证据相互矛盾均应保留未决原因。</p>
<h2 id="rules">162 项指标逐项判定</h2>
<p>实现状态来自实际执行库。场景建议补充人工核对条件。含 X 的字段按库存展开。<a href="inspection-catalog.html">查询矩阵</a>列出适用对象与映射要求。</p>
<form onsubmit="return false"><input type="search" id="q" placeholder="指标、场景或条件" aria-label="检索指标"><select id="stage" aria-label="实现状态"><option value="">全部状态</option>@@STAGES@@</select><select id="method" aria-label="判定方法"><option value="">全部方法</option>@@METHODS@@</select><button type="button" id="reset">清空条件</button> <strong id="count">162 项</strong></form>
<section><table><thead><tr><th style="width:25%">指标 / 适用对象</th><th style="width:17%">实现状态及方法</th><th>候选规则</th><th>不能据此下结论的情况</th></tr></thead><tbody id="items">@@ITEMS@@</tbody></table></section>"""

END = """<h2 id="source">实施顺序与依据</h2>
<ol><li>先落实观测可信性。区分当前状态、窗内事件、未知与未查范围，核实 UID、有效期、样本间隔与型号。保留已有健康信号，拒绝混用历史绑定。</li>
<li>在原始点仍在程序内时验证计数单调、同窗分母、基线可比性与连续性。优先对照当前已可读的 ECC 生命周期、CPU PSI、限流周期、磁盘读完成与耗时。通过合成复位、零分母和迁移反例后再接现场样本。</li>
<li>按上述场景组合必要条件。每次输出对象身份、时间窗、规则版本、原始证据引用、关联键、反例排除情况与未决原因。离线试验应覆盖同机多卡、多机、共享域、缺测、错时、重启与维护。没有现场样本前不启用经验阈值或自动处置。</li></ol>
<p>本页离线可读。项目规则与代码在 <a href="../src/inspection_catalog.py">指标源</a>、<a href="../src/batch.py">批次读取</a>、<a href="../src/fleet.py">调度</a>、<a href="../../topology/src/fabric_links.py">有效链路</a>。复现命令 <code>python3 -m modules.cluster_inspection.lab.rule_research</code>仅使用合成数据进行计划试算与反例校验，生成本页。跨指标场景为设计建议，未在客户集群实测。</p>
<ul><li>华为 <a href="../../../docs/references/ascend/计算与设备/npu-exporter-Prometheus-接口-v26.2.0.md">MindCluster v26.2.0 本地接口快照</a> 与 <a href="https://raw.githubusercontent.com/Ascend/mind-cluster/v26.2.0/docs/zh/scheduling/06_api/00_npu_exporter/01_prometheus_metrics_api.md">官方版本</a>，核对健康、稀疏错误码、ECC、带宽、编号和 vdie_id。</li>
<li><a href="../../../docs/references/ascend/网络与拓扑/A3-HCCN-统计字段-26.0.RCx.html">A3 HCCN 本地快照</a> 与 <a href="https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html">官方字段</a>，核对网络方向和计数范围。部署版本以现场为准。</li>
<li>Prometheus <a href="https://prometheus.io/docs/prometheus/latest/querying/functions/#rate">rate、increase 与 resets</a>和<a href="https://prometheus.io/docs/concepts/jobs_instances/">抓取目标 up</a>，核实计数器与抓取状态语义。</li>
<li>Linux 内核 <a href="https://docs.kernel.org/accounting/psi.html">PSI</a>、<a href="https://docs.kernel.org/admin-guide/iostats.html">块设备计数</a>、<a href="https://github.com/google/cadvisor/blob/master/docs/storage/prometheus.md">cAdvisor 周期指标</a> 及 <a href="https://github.com/prometheus/node_exporter/blob/master/collector/pressure_linux.go">node_exporter 压力指标实现</a>。上述资料提供语义，不提供本项目生产阈值。</li></ul>
<script>
const el=id=>document.getElementById(id),rows=[...document.querySelectorAll('#items tr')];
function filterRows(){let n=0;for(const r of rows){
 r.hidden=!!((el('stage').value && r.dataset.stage!==el('stage').value)||
 (el('method').value && r.dataset.method!==el('method').value)||
 !r.textContent.toLowerCase().includes(el('q').value.trim().toLowerCase()));
 if(!r.hidden)n++}
 el('count').textContent=n+' 项'}
for(const id of ['q','stage','method'])el(id).addEventListener('input',filterRows);
el('reset').onclick=()=>{for(const id of ['q','stage','method'])el(id).value='';filterRows()};
</script></html>
"""


def render():
    counterexample()
    rows = list(checks())
    if len(rows) != len(RULES):
        raise ValueError("Reconcile catalog and documentation before publishing")
    states = Counter(s for _, s, _ in rows)
    scenes = "".join(f'<tr id="{k}"><td><b>{k}　{scene[0]}</b></td>' +
                     "".join(f"<td>{text}</td>" for text in scene[1:]) + "</tr>"
                     for k, scene in SCENES.items())
    counts_table = "".join("<tr>"+"".join(f"<td>{x}</td>" for x in row)+"</tr>" for row in counts())
    items = []
    for check, status, (method, scene, rule, guard) in rows:
        scope = SCOPES[check.scope][1]
        if scene not in SCENES:
            raise ValueError(scene)
        items.append(f'<tr data-stage="{status}" data-method="{method}"><td><b>{escape(check.title)}</b>'
                     f'<code>{escape(check.name)}</code>{check.scope}<small> · {scope}</small></td>'
                     f'<td>{status}<br>{method} · <a href="#{scene}">{scene}</a></td>'
                     f'<td>{rule}</td><td>{guard}</td></tr>')

    def options(values):
        return "".join(f"<option>{v}</option>" for v in sorted(values))

    return INTRO.replace("@@COUNTS@@", "　·　".join(f"{s} {n} 项" for s, n in states.items())).replace(
        "@@SCENES@@", scenes).replace("@@COST@@", counts_table).replace(
        "@@ITEMS@@", "\n".join(items)).replace("@@STAGES@@", options(states)).replace(
        "@@METHODS@@", options({r[2][0] for r in rows})) + END


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
