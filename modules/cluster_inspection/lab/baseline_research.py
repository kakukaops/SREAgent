"""Offline examples for the 26 fields outside the first rule set, without online changes."""
from collections import Counter
from dataclasses import dataclass, replace
from html import escape
from math import isfinite, log10
from pathlib import Path
from statistics import median

from modules.cluster_inspection.src.inspection_catalog import catalog
from modules.observability.src.metric_names import SWITCH_OPTICAL
from modules.observability.src.npu_metric_catalog import BY_KEY

OUTPUT = Path(__file__).parents[1] / "docs/baseline-research.html"

# Fixed research cohort. Publication must remain reproducible when production rules advance.
FIELDS = {
    "error_code": ("代码表", "型号、驱动及固件对应的健康管理故障码表", "按全码匹配严重度与激活状态，按设备、代码、时间去重。主字段只报首码。", "Prometheus 最多十码，须补 1–9 后缀并核查原始事件。缺码既不能证明健康，也不能证明缺采。"),
    "ecc_enabled": ("策略", "该硬件和运行模式的 ECC 期望开关", "若策略要求启用且有效读数为 0，判配置不符。值 1 仅确认启用。", "需能力清单、策略版本与变更记录。开关偏差不等于已有位错。"),
    "processes": ("策略", "调度器及容器进程清单，按 Die 的允许进程数区间", "稳定执行期 count 不在 [Pmin,Pmax] 时核对 PID、Pod UID 与异常退出。", "共享设备和弹性作业需要多租户清单。进程数不是 Rank 数，初始化与退出期不比较。"),
    "frequency_mhz": ("双基线", "DCMI 频率类型 7 的 MHz 读数，类型 9 只提供 TDP 参考", "相同功耗档、执行角色和负载下，历史与同类频率双低。查温控及限制原因事件。", "无活跃 AI 负载时不能据低频告警。设备额定频率不能当作持续最低频率。"),
    "core_util": ("辅助", "同型 AI Core 与相同并行角色的历史和同窗读数", "比较利用率向下偏差，联查进程、频率、供数时段和其他资源压力。", "处于等候、重算切换或保存时不能判卡异常。"),
    "cube_util": ("辅助", "同一矩阵计算负载、精度和引擎口径", "低于历史与同组健康带时只报矩阵计算活动变化。", "对照 Vector 不能证明 Cube 异常，算子构成改变须另分桶。"),
    "vector_util": ("辅助", "同一向量负载、计算精度与并行角色", "双低时对照向量占比及实际工作量。", "同一作业不同阶段的向量占比可能不同。"),
    "overall_util": ("辅助", "同一采集器版本、设备及统计周期", "用整体利用率交叉检查活动下降是否局限于单引擎。", "整体值与分项可能源自相同硬件统计，不相加，不作为独立投票。"),
    "temperature": ("规格", "芯片传感器的型号告警线、恢复线与固件事件", "按批准的温度等级触线记录，联查频率和温控日志。", "不得移用 HBM 或光模块温度线。缺型号门限时只报同载温度偏高。"),
    "power": ("双基线", "芯片功率 W、有效功率策略、允许瞬态与持续时长", "同载显著偏低联查频率和利用率。达到设定上限仅说明接近功率预算。", "功率上限不能代替故障线。禁止拿整机、板卡和芯片不同层次的读数相减。"),
    "voltage": ("规格", "芯片 V，按型号、供电域、工作电压档核实 [L,U]", "在对应工作档之外越界并达到允许持续时间，联查供电告警。", "动态调压可正常改变电压。不能套用光模块 mV 规格。"),
    "hbm_total_mb": ("策略", "对应分配模式、切分和固件可见容量 C 与容差 ε，单位按接口 MB", "在分配不变时检查 |total−C| > ε，联查隔离页、重启与资源重分配。", "物料标称容量和业务可用容量可能不同。跨切分变化不得比较。"),
    "hbm_used_mb": ("策略", "与 total 同一 Die、时间点和单位，按业务保留量 R 核对", "先检验 0≤used≤total。余量 total−used < R 时记录低余量，再查分配失败。", "口径不符先报数据矛盾。预留池和碎片会影响可分配量，不以高占用确认故障。"),
    "hbm_util": ("一致性", "实际百分比定义与允许误差 εpp，使用同窗 used、total 复算", "口径一致且 total>0 时，|reported−100×used/total| > εpp 报口径或同步待核实。", "分子、分母和利用率彼此相关。异步更新、保留区不同、分母为零时不作校验。"),
    "hbm_bandwidth_util": ("辅助", "同带宽规格、同负载和相同采集周期", "双高联合吞吐下降可提示带宽压力，双低则查供数与活动变化。", "带宽利用率不代表容量占用。只凭高值不能定位硬件瓶颈。"),
    "hbm_temperature": ("规格", "对应设备 HBM 温度告警及恢复线", "触线时对齐芯片温度、ECC 新增区间与过温事件。", "与 ECC 共现不能证明热导致位错，缺规格只记温度偏离。"),
    "ecc_single_current": ("状态变化", "同一次开机代次，核实 DCMI 单比特当前计数", "有序相邻点增加时记录区间，核实同设备生命周期单比特计数。", "重启后当前数可清零。首点非零不能证明窗内新增，回落不计负增长。"),
    "ecc_double_current": ("状态变化", "同一次开机代次的多比特当前计数", "有效正值优先复核，增加时与生命周期多比特增量和设备事件对齐。", "当前数和生命周期数不能相加。开机代次不明时只保留当前值。"),
    "ecc_single_pages": ("禁止推断", "A3 DCMI 26.1 说明 single_bit_isolated_pages_cnt 是预留字段，固定为 0", "该版本记录 unsupported。即使查到 0 也不能作为页隔离正常的证据。", "只有实际驱动文档明确支持且采集链路能区分有效值和占位值后再启用。"),
    "ecc_double_pages": ("状态变化", "先核实固件对多比特隔离页的支持和字段映射", "同一有效期内页数增长只记新增隔离页，联查多比特 ECC 与可见容量。", "本地 HDK 映射工作簿此行中文说明存在歧义。按 DCMI 结构、Exporter 字段与现场对照确认后使用。"),
    "hccs_rx": ("双基线", "接收总带宽 GB/s，按互联域、启用链路数和接收负载比较", "有接收需求且双低，核查链路状态、方向和同窗对端发送。", "−1 无效。这是带宽量，无需做计数差分。总量不能定位具体链路。"),
    "hccs_tx": ("双基线", "发送总带宽 GB/s，按通信模式和发送角色分桶", "有稳定发送需求且双低，核对本端计算和有效对端接收。", "排除 −1。集合通信角色可不对称，单个设备收发量不必相等。"),
    "optical_present": ("策略", "有效物料表、线缆类型、端口管理意图、维护窗与模块共享关系", "应实装且状态为 0 报在位偏差。缺模块时不继续判定光功率和温压。", "空槽或计划维护不报模块掉线。按模块序列号去重共享读数。"),
    "optical_temp": ("规格", "A3 HCCN 已有光模块信息 Temp Low/High Thres 与温度读数", "同一实际模块、同温标，读数严格低于 L 或高于 U 时记录模块越界。", "铜缆或模块不在位时不适用。应保留模块料号和序列号。"),
    "optical_vcc_mv": ("规格", "模块 Vcc Low/High Thres，换算到与 Exporter 相同的 mV", "比较同一模块的 Vcc 是否低于 L 或高于 U，联查该供电域。", "未核实门限单位或更换过模块时不能比较。"),
    SWITCH_OPTICAL: ("规格", "交换机实际模块和 Lane 的 RX 高低门限，使用同方向 dBm", "检查测值是否超出 RX 区间，联合对端发光、CRC/FEC 与同一物理链路。", "负 dBm 可以正常。不能借用 NPU 侧或 TX 门限，模块级规格不可直接外推给单 Lane。"),
}


def field_name(key):
    return key if key == SWITCH_OPTICAL else BY_KEY[key].official


def admission_matrix():
    specs = {field_name(k): data for k, data in FIELDS.items()}
    candidates = []
    for c in catalog():
        if c.name in specs:
            candidates.append((c, specs[c.name]))
    if len(candidates) != len(specs) or len(candidates) != 26:
        raise ValueError("Research cohort does not match inspection catalog")
    return candidates


@dataclass(frozen=True)
class Sample:
    host: str
    tick: int
    values: tuple
    group: str = "identical-model-firmware-role-stage-load-policy"
    clean: bool = True


def center_and_band(values, delta):
    center = median(values)
    mad = median(abs(v - center) for v in values)
    return center, max(delta, 3 * mad / .6745)


def compare(target, past, others, delta, minimum_hosts=5):
    """Illustrate the one-sided low-frequency check with pre-aligned, equal-duration ticks."""
    def valid(s):
        return (s.clean and s.group == target.group and len(s.values) == 3
                and all(type(x) in (int, float) and isfinite(x) and x > 0 for x in s.values))

    if not valid(target) or type(delta) not in (int, float) or not isfinite(delta) or delta <= 0:
        return "未决"
    history = [s for s in past if valid(s) and s.host == target.host and s.tick < target.tick]
    peers = [s for s in others if valid(s) and s.host != target.host and s.tick == target.tick]
    if len(history) < 20 or len(peers) < minimum_hosts:
        return "未决"
    if len({s.tick for s in history}) != len(history) or len({s.host for s in peers}) != len(peers):
        return "未决"
    # Each timestamp is compared separately against matched windows.
    def low(reference):
        tests = []
        for i, value in enumerate(target.values):
            center, band = center_and_band([s.values[i] for s in reference], delta)
            tests.append(value < center - band)
        return all(tests)

    return {(True, True): "双低候选", (True, False): "仅历史低", (False, True): "仅同类低",
            (False, False): "未达到持续双低"}[low(history), low(peers)]


def examples():
    target = Sample("A", 99, (1490, 1500, 1510))
    def windows(values, peer=False):
        return [Sample(f"P{i}" if peer else "A", 99 if peer else i, (value,)*3) for i, value in enumerate(values)]

    past = windows([1590, 1595, 1600, 1605, 1610] * 4)
    peers = windows([1592, 1596, 1600, 1604, 1608], peer=True)
    low_peers = windows([1490, 1495, 1500, 1505, 1510], peer=True)
    cases = [
        ("三点均低，历史与五台对照机一致", target, past, peers, 50, "双低候选"),
        ("其他主机也整体下移约 100 MHz", target, past, low_peers, 50, "仅历史低"),
        ("本机历史中心原本是 1,500 MHz", target, windows([1500]*20), peers, 50, "仅同类低"),
        ("中间一点回到 1,580 MHz", replace(target, values=(1490,1580,1510)), past, peers, 50, "未达到持续双低"),
        ("三点恰好等于 1,550 MHz 边界", replace(target, values=(1550,)*3), past, peers, 50, "未达到持续双低"),
        ("第五台对照属于不同负载，剩四台可用", target, past, peers[:-1]+[replace(peers[-1], group="other")], 50, "未决"),
        ("同主机另一张卡重复充当对照", target, past, peers[:-1]+[replace(peers[-1], host="P0")], 50, "未决"),
        ("二十个历史中有一个来自未来", target, past[:-1]+[replace(past[-1], tick=101)], peers, 50, "未决"),
        ("健康历史 MAD 为零，未配置最小业务差值", target, windows([1600]*20), peers, None, "未决"),
        ("对照中心稳定，但本机历史离散大", target, windows([1500,1550,1600,1650,1700]*4), peers, 50, "仅同类低"),
    ]
    for desc, current, history, cohort, delta, expected in cases:
        actual = compare(current, history, cohort, delta)
        if actual != expected:
            raise AssertionError((desc, actual, expected))
        yield desc, actual


def optical(power_mw, lower, upper, same_lane):
    if not same_lane or power_mw <= 0 or lower >= upper:
        return "未决"
    power_dbm = 10 * log10(power_mw)
    return "越界" if power_dbm < lower or power_dbm > upper else "范围内"


def controls():
    for args, expected in [((.1, -12, 2, True), "范围内"), ((.1, -9, 2, True), "越界"),
                           ((0, -12, 2, True), "未决"), ((.1, -12, 2, False), "未决")]:
        if optical(*args) != expected:
            raise AssertionError(args)

HEAD = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>26 项巡检指标 · 阈值来源、双基线与联合推断</title>
<style>
body{background:#f4f7fa;color:#17374a;max-width:1280px;margin:auto;padding:3vw;font:16px/1.7 system-ui,sans-serif}
header{background:#11354c;color:white;padding:20px 26px;border-radius:16px}
h1,h2{line-height:1.32}h1{font-size:clamp(24px,4vw,38px)}h2{margin-top:1.7em}a{color:#065d80}nav a{display:inline-block;margin:0 14px 10px 0}
header strong{color:#a1ead6}section{background:white;overflow:auto;border:1px solid #d1e1eb;border-radius:12px;margin:14px 0}
table{border-collapse:collapse;table-layout:fixed;min-width:840px;width:100%}
th,td{vertical-align:top;text-align:left;padding:12px;border-bottom:1px solid #e0e8ed;overflow-wrap:anywhere}
th{background:#dceedf}tr:nth-child(even){background:#f8fafc}td b{color:#025d58}code{display:block;font:14px/1.5 monospace;overflow-wrap:anywhere}small{color:#475f75}
pre{overflow:auto;padding:14px;background:#deedf5;border-radius:10px}aside{background:#fff1da;padding:16px;border-radius:12px}
li{margin:.5em 0}form{position:sticky;top:0;background:#f4f7fa;padding:8px 0}input,button,select{padding:9px;border:1px solid #a7becb;border-radius:6px;font-size:15px;margin:2px}
@media print{form,nav{display:none}body{font-size:11px}code{font-size:10px}table{min-width:0}section{overflow:visible}tr{break-inside:avoid}tr[hidden]{display:table-row}}
</style>
<nav><a href="index.html">模块首页</a><a href="#sources">阈值来源</a><a href="#baseline">同类对照</a><a href="#cases">计算与反例</a><a href="#fields">26 项明细</a><a href="#joins">联合推断</a><a href="#gaps">未接入项</a></nav>
<header>2026-12-26　/　夜莺 v9.4.0　/　子运维智能体专项研究
<h1>剩余 26 项，先确定阈值从哪里来</h1>
<p>以 49 个可读名称、首批 23 项已有规则为截面。<strong>硬件规格与配置优先，连续偏移再看本机历史和同类设备。</strong>三类证据可以独立陈述，不应把它们合成统一分数。本页为离线研究，没有写入在线判定或生产阈值。</p>
<p>@@COUNTS@@</p></header>
<h2 id="sources">一、先排除三个会改变结论的版本问题</h2>
<section><table><tr><th>证据</th><th>查到的边界</th><th>实施决策</th></tr>
<tr><td><a href="https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3DCMI/dcmia3_047.html">A3 DCMI 26.1 · ECC 接口</a>，对照 <a href="../../../docs/references/ascend/计算与设备/NPU-Exporter调用的HDK接口.xlsx">HDK 映射工作簿</a> 的 DCMI 接口表</td>
<td>当前单、多比特错误计数在系统重启之后清零。生命周期计数另列。该版本的单比特隔离页数明确为预留，固定输出 0。工作簿的双比特隔离页英文名与中文描述有歧义。</td>
<td>首项默认禁判。多比特隔离页需确认实际固件支持与字段归属。发现重启先切段。不得把当前和生命周期计数相加。</td></tr>
<tr><td><a href="https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3DCMI/dcmia3_049.html">A3 DCMI 26.1 · 频率</a> 与 <a href="https://www.hiascend.com/doc_center/source/zh/CANNCommunityEdition/910beta2/devaids/Profiling/atlasprofiling_16_0059.html">AI Core 频率变化说明</a></td>
<td>当前与额定频率有不同的接口类型。额定值对应特定功耗条件。空闲节能和温度保护都可能降频。</td>
<td>频率偏低要先排除低负载。实际限制原因须有固件事件或明确的限制状态。不能把模拟样本 1,600 MHz 设为报警线。</td></tr>
<tr><td><a href="https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-036.html">A3 HCCN 26.0.RCx · 光模块信息</a> 和 <a href="https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ce/cn/content/ce/07_edesk_dc_fiber_interface_down/edesk_dc_fiber_interface_down_edesk002.html">交换侧收发功率核对</a></td>
<td>卡侧已有查询输出可包含模块身份与警告上下限。铜缆场景有不支持项。交换侧应按其自身模块的 RX 与 TX 分别检查。</td><td>优先使用已授权的设备资产快照和模块诊断输出。以型号、料号、序列号、端口、方向、Lane 与有效期匹配。跨模块复制数字会误判。</td></tr></table></section>
<p>上述资料分属不同组件版本，供核对语义与来源。目标环境必须独立确认驱动、固件、Exporter、设备型号与当前采集组。使用版本快照核对 <a href="../../../docs/references/ascend/计算与设备/npu-exporter-Prometheus-接口-v26.2.0.md">Exporter 接口</a>、<a href="https://raw.githubusercontent.com/Ascend/mind-cluster/v26.2.0/docs/zh/scheduling/06_api/00_npu_exporter/01_prometheus_metrics_api.md">官方定义</a>及 <a href="https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3DCMI/dcmia3_050.html">HBM 结构</a>。资料里出现字段名不能证明生产提供有效读数。</p>
<h3>建议登记一条可审计的阈值记录</h3>
<pre>metric / unit / asset_scope / model / firmware / exporter_version
component_serial / direction / lane / valid_from / valid_to / binding_revision
threshold_source / source_ref / policy_revision / comparator / lower / upper
minimum_effect / duration / recovery_boundary / approved_by</pre>
<p>先核实阈值对应的对象、单位与判定层级。传感器限定值与客户预警可同时存在，必须分开输出。相同来源同一时段有两份冲突配置时停止自动认定。过期阈值不能延续到新模块。任何配置示例均无授权变更含义。</p>
<h2 id="baseline">二、同类设备怎么选</h2>
<ol><li><b>冻结输入。</b>确定目标、事故 UTC 窗口、来源、资产绑定和策略版本。仅在同一绑定有效期内比较。把当前事故窗和已知故障、维护、重启、告警恢复过渡期排除出健康历史。历史版本在本次调查开始时冻结。</li>
<li><b>区分历史和横向。</b>历史 H 取同一物理对象的更早健康窗口。横向 P 取同一时段、相同硬件型号、驱动、频率或功耗策略、采样方法、业务角色、精度、执行阶段、实际工作量档位的其他主机。工作量依据业务计划或已验证的输入计数，不能按待判断的频率、利用率或吞吐结果挑选对照。</li>
<li><b>控制权重。</b>排除目标主机所有卡。预先选择每台主机的相同位置目标，或先在机内对等价目标聚合再按主机比较。两者选定一套并固定。链路样本按介质、平面、启用宽度、方向、链路角色和负荷匹配。模块共享、多个 Lane 和重复抓取均不能增加独立主机数。</li>
<li><b>防止同域污染。</b>分开看域内与域外匹配对照。例如同一机柜多台同时降频，对照组应另查独立供电与散热域。域外不可比时只报告本域相对历史共同偏移。不能为凑数量混入不同角色。</li>
<li><b>严格时间对齐。</b>按实际采样时间和误差上界建立固定时间格。每格只用一个独立有效观测，时间误差大于格宽、跨阶段、复用上一读数、过期、哨兵值和填充零均不准入。预期成员缺失或查询截断会限制结论，即使可见样本数量充足，也要核对缺口是否有选择偏差。</li></ol>
<h3>离线低频试验公式</h3>
<pre>每个对齐位置 t，分别计算历史 H 与同类 P 的中心和尺度
mᵣ = median(xᵣ)     MADᵣ = median(|xᵣ − mᵣ|)
bᵣ = max(δ, 3 × MADᵣ / 0.6745)                         r ∈ {H, P}
低位条件 x(t) &lt; mᵣ − bᵣ     高位条件 x(t) &gt; mᵣ + bᵣ
每点都低于两个下界且持续三个有效点 → 双低候选</pre>
<aside>研究初值为 20 个不重叠的历史窗、至少 5 台其他主机、连续 3 个对齐点。3 倍尺度和业务最小差值 δ 均需现场校准。δ 按原单位登记，百分比指标用百分点。历史不足、同类不足、未配置 δ 或未核实准入条件时，联合判别未决。存在可核实规格越界时仍保留该单项事实。<a href="https://www.itl.nist.gov/div898/software/dataplot/refman2/auxillar/mad.htm">NIST 的 MAD 说明</a>仅支持尺度定义。该方法没有给出误报概率，多个设备同时偏移时中位数亦会移动。</aside>
<h2 id="cases">三、例子和反例</h2>
<p>合成输入。健康历史每个位置的频率由 [1590,1595,1600,1605,1610] MHz 重复四次构成。五台对照主机为 [1592,1596,1600,1604,1608] MHz。两者中位数均为 1,600，MAD 分别为 5 和 4。设示例 δ 为 50 MHz，两条下界均为 1,550。目标依次为 1,490、1,500、1,510 MHz，三个点均满足双低。仅将其提交为偏移候选。</p>
<section><table id="cases-table"><tr><th>单一条件变化</th><th>复算结果</th></tr>@@EXAMPLES@@</table></section>
<p>光功率例子。0.1 mW 折合 −10 dBm。若模拟的 RX 范围是 [−12,2] dBm，则读数在范围内。若实际模块门限改成 [−9,2] dBm，则低于下限。零 mW 或 Lane 不匹配时不做这个换算判定。同一个数值可能得到不同结果，不能设置通用的 −10 dBm 故障线。</p>
<p>HBM 例子。若同一 Die 总量为 65,536 MB，已用 61,440 MB，可见余量 4,096 MB，占用率 93.75%。当批准的业务保留量为 5,120 MB 时可报低余量。当保留量为 2,048 MB 时不触发。没有保留策略时只报读数。即使分配失败，也需核对预留池和碎片情况。</p>
<h2 id="fields">四、26 项逐字段准入与判定</h2>
<p>每项都要求来源可追溯、身份绑定有效、样本可用。以下行说明还需要什么。规则只定义候选结论，未给在线服务增加判定字段。</p>
<form onsubmit="return false"><input id="q" type="search" placeholder="字段、阈值或缺口" aria-label="检索"><select id="method" aria-label="判定方法"><option value="">全部方法</option>@@OPTIONS@@</select><button type="button" id="clear">全部显示</button><strong id="count">26 项</strong></form>
<section><table><thead><tr><th style="width:24%">对象与字段</th><th>阈值来源</th><th>候选判据</th><th>阻塞或反例</th></tr></thead><tbody id="rules">@@ROWS@@</tbody></table></section>"""


END = """<h2 id="joins">五、跨指标组合能支持到哪一层</h2>
<section><table><tr><th>同实体、时间与必要输入</th><th>满足后可输出</th><th>反例或阻塞</th></tr>
<tr><td>同 Die 频率双低，活跃工作量稳定，温度超过有版本的门限，限制原因事件覆盖相同区间</td><td>保留低频和温度事件。只有设备明确标记温控限制才列温控限制事实。功率限制按独立事件类型核实。</td><td>频率下降先于利用率恢复，或同机供数中断时只报各自线索。缺事件不能断言降频原因。</td></tr>
<tr><td>同一启动代次当前 ECC 多比特计数上升，生命周期多比特计数在重叠区间增长，核对该设备故障码</td><td>按一次错误过程聚合多项证据，保留方向和发生区间。获取卡级绑定后记录节点。</td><td>当前和生命周期数可能同源，不能重复计票。跨重启或只见历史累计非零时不报当期新增。</td></tr>
<tr><td>分配不变、容量按策略降低，核实多比特隔离页变化及对应硬件事件</td><td>报告同卡容量变化和隔离线索。仅在页大小与实际分配改变可核实时计算容量影响。</td><td>单比特预留字段、容器切分变化、容量单位错误都不能认定为隔离或硬件退化。</td></tr>
<tr><td>同一光路交换侧 Lane 的 RX 低于本模块下限，核对对端 TX 与同向新增 CRC／不可纠正 FEC 及 VRP 事件</td><td>保留接收端与链路异常线索，关联双端。对端 TX 越界时单列其自身偏差。</td><td>对端 TX 正常不能排除传输介质或接收端问题。未接入端口计数和历史路径时仅报单端越界。</td></tr>
<tr><td>同互联角色、有通信需求的 HCCS 总带宽双低，同时观察已知物理链路的 CRC 增量</td><td>区分总量偏移和具体链路错误。仅有实际通信经过该路的证据时才关联作业影响。</td><td>任务通信量减少或 HCCS 读数 −1 时不判带宽故障。总带宽不能反推出损坏的链路号。</td></tr>
<tr><td>应运行的进程数减少、该 Pod 出现退出事件、同窗利用率下降</td><td>报告进程与作业状态变化，计算利用率作为后续现象。已核实失败 Pod 时走独立中断诊断。</td><td>弹性缩容、计划重启及其他租户进程退出均不能归为卡故障。</td></tr></table></section>
<p>当前三类信息缺口仍会阻止自动组合。批次可能缺少可比历史与角色元数据。仅留首末、极值和样本数不能判断连续三点。日志投影缺失具体卡、端口或历史路径时，不能从同一主机或交换机推断同一物理对象。建议仅在程序内保留固定数量的按时段计算结果、有效样本数、基线版本和证据引用。</p>
<h2 id="gaps">六、其余 66 项的重开条件</h2>
<section><table><tr><th>阻塞类别</th><th>何时重开</th><th>验收反例</th></tr>
<tr><td>3 个 X 结尾字段<br>HCCS CRC、卡侧 RX 与 TX 光功率</td><td>用机型能力和实际端口表展开有效编号，保留原始名称、物理 Die、链路或 Lane 映射与失效时间。HCCS 与光道分别建表。</td><td>同一设备两个编号不能合并为一条。空槽、无效值或未支持编号不报缺采。</td></tr>
<tr><td>45 个仅模拟字段<br>41 个网络与设备字段，4 个训练字段</td><td>取得真实采集名称、标签、类型、查询权限、上报周期、单调或枚举语义。模拟派生状态只能作展示。训练字段另需实际更新口径和作业身份。</td><td>用计划内外端口和一组有重启的训练数据验证。模拟名不得直接替代现场名。</td></tr>
<tr><td>18 个候选接入<br>1 个采集目标、6 个主机、6 个网卡、3 个磁盘、2 个挂载</td><td>核实发现目标到 UID、网卡到业务平面、盘到挂载及共享服务的映射，取得可核实的完整与失败样本。</td><td>验证消失目标、聚合口重算、父盘与分区重复、只读数据集和远程挂载不误判。</td></tr></table></section>
<h2>如何在现场确定参数</h2>
<ol><li>先核对版本、料号、阈值来源和样本间隔。对照已有告警线与恢复线。无来源时停止硬阈值判定。</li>
<li>根据业务可感知的最小损失确定 δ 的候选范围，不能拿本次故障拟合后再验收同一事故。用独立时间段校验正常波动、已知异常和同域共同变化。逐场景记录误纳、遗漏、未决数量、检测时间和新增查询成本。</li>
<li>对同一主机同类型异常合并连续事件。明确恢复条件与维持时长，缺测不能自动恢复。未取得现场批准前维持只读研究状态。</li></ol>
<p>复现命令 <code>python3 -m modules.cluster_inspection.lab.baseline_research</code> 。<a href="../lab/baseline_research.py">独立脚本</a>只依赖项目指标目录和标准库，重新生成此页并校验 26 项绑定、10 个低频对照及 4 个光功率条件。HBM 算例与联合场景为说明性推演。未接入生产或运行模型。</p>
<p><a href="rule-engine.html">首批规则与测试</a> · <a href="inspection-catalog.html">原始矩阵</a> · <a href="rule-research.html">前期研究</a></p>
<script>
const el=id=>document.getElementById(id), rows=[...document.querySelectorAll('#rules tr')];
function update(){let n=0;for(const row of rows){
row.hidden=!!((el('method').value && row.dataset.method!==el('method').value)||!row.textContent.toLowerCase().includes(el('q').value.trim().toLowerCase()));if(!row.hidden)n++}
el('count').textContent=n+' 项'}
for(const id of ['method','q'])el(id).addEventListener('input',update);
el('clear').onclick=()=>{el('method').value='';el('q').value='';update()};
</script></html>"""


def render():
    controls()
    cases = ''.join(f'<tr><td>{desc}</td><td>{verdict}</td></tr>' for desc, verdict in examples())
    records = admission_matrix()
    types = Counter(spec[0] for c, spec in records)
    rows = []
    for item, (method, origin, rule, limit) in records:
        rows.append(f'<tr data-method="{method}"><td><b>{method}</b> · {item.scope}'
                    f'<code>{escape(item.name)}</code></td><td>{origin}</td><td>{rule}</td><td>{limit}</td></tr>')
    options = ''.join(f'<option>{k}</option>' for k in types)
    summary = ' · '.join(f'{k} {n} 项' for k, n in types.items())
    return (HEAD.replace('@@COUNTS@@', summary).replace('@@EXAMPLES@@', cases)
            .replace('@@OPTIONS@@', options).replace('@@ROWS@@', '\n'.join(rows)) + END)


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
