"""Build an offline, version-scoped reference, not a production classifier."""
import hashlib
import re
from html import escape, unescape
from pathlib import Path

HERE = Path(__file__).resolve()
OUTPUT = HERE.parents[1] / "docs/fault-knowledge.html"
SNAPSHOT = HERE.parents[3] / "docs/references/ascend/网络与拓扑/FaultDiag-诊断项说明.md"
SHA = "80a058b27ad54a649fe27e73af84830cbf7bed83a3db77ebbb432f540759ce74"
TOOLKIT = "https://github.com/Ascend/mind-cluster/blob/e1c32ef724c33fe4be2de226c3ce7e8af204085b/docs/zh/faultdiag/ascend-faultdiag-toolkit/07_references/02_diagnosis_items.md"
UPSTREAM = "https://github.com/Ascend/mind-cluster/blob/v26.2.0/"
PLUGIN = UPSTREAM + "docs/zh/scheduling/06_api/02_ascend_device_plugin.md"
POLICY = UPSTREAM + "component/ascend-device-plugin/build/"
FD = UPSTREAM + "component/ascend-faultdiag/src/ascend_fd/utils/fault_code.py"

from ..src.log_library import SEL, OTHER

# This is a subset of the public tool's symbols, separate from numeric device codes.
INTERNAL = [
    (20, "NORMAL_OR_UNSUPPORTED", "知识图谱", "正常或不支持，无法拆分两种状态"),
    (22, "AISW_CANN_HCCL_017", "HCCL", "套接字异常"),
    (24, "AISW_CANN_HCCL_016", "HCCL", "点对点状态异常"),
    (26, "AISW_CANN_HCCL_004", "HCCL", "根 Rank 套接字错误"),
    (28, "AISW_CANN_HCCL_005", "HCCL", "非根 Rank 套接字错误"),
    (30, "AISW_CANN_HCCL_006", "HCCL", "非根 Rank 接收异常"),
    (32, "AISW_CANN_HCCL_018", "HCCL", "套接字接收异常"),
    (34, "AISW_CANN_HCCL_027", "HCCL", "通知状态异常"),
    (36, "AISW_CANN_Runtime_020", "Runtime", "事件等待超时"),
    (38, "AISW_CANN_Runtime_021", "Runtime", "通知等待超时"),
    (40, "AISW_CANN_Runtime_032", "Runtime", "AI Core 执行失败"),
    (48, "AISW_CANN_HCCL_029", "RoCE", "CQE 0x15 相关错误"),
    (50, "Comp_Network_Custom_01", "网络", "网络端口频繁掉线"),
    (52, "0x81078603", "网络", "工具常量 LINK_STATUS_CHANGE，网络端口状态变化"),
    (56, "AISW_CANN_DRV_Custom_01", "HBM", "工具注释描述容量相对额定值减半"),
    (58, "Comp_Network_Custom_02", "网络", "FEC 模式异常"),
    (60, "Comp_Network_Custom_03", "网络", "一般网络健康异常，可能归并更具体的子项"),
    (63, "Comp_Network_Custom_05", "光模块", "特定非 Pod 板场景的模块不在位"),
    (77, "Comp_NPU_DRV_Custom_01", "NPU", "工具识别到物理掉卡模式"),
    (79, "Comp_NPU_DRV_Custom_02", "NPU", "工具识别到软件掉卡模式"),
    (90, "NODE_RES_ABNORMAL_01", "节点", "NPU 状态异常"),
    (92, "NODE_RES_ABNORMAL_02", "节点", "符号名指 NPU 过温，注释指风扇转速低。语义冲突待核"),
    (97, "NET_CONGESTION_ABNORMAL_01", "网络", "冲突相关的链路拥塞判断"),
    (119, "0x8C2FA001", "系统内存", "工具符号 SYSTEM_MEMORY_EXCEED_FAULT，未据此核实 A3 硬件含义"),
]


def source_rows(text):
    """Read only row labels, evidence paths and exact positions from the pinned local snapshot."""
    tables = list(re.finditer(r"<tbody>(.*?)</tbody>", text, re.S))
    if len(tables) != 7:
        raise ValueError("unrecognized source tables")
    for table in tables:
        active = {}
        rows = []
        for row in re.finditer(r"<tr>(.*?)</tr>", table[1], re.S):
            cols = []
            for cell in re.finditer(r"<td([^>]*)>(.*?)</td>", row[1], re.S):
                while len(cols) in active:
                    cols.append(active[len(cols)][0])
                count = re.search(r'rowspan="(\d+)"', cell[1])
                value = unescape(re.sub(r"<[^>]+>", "", cell[2]).strip())
                if count:
                    active[len(cols)] = (value, int(count[1]))
                cols.append(value)
            active = {k: (v, n - 1) for k, (v, n) in active.items() if n > 1}
            rows.append((text.count("\n", 0, table.start(1) + row.start(1)) + 2, cols))
        yield rows


def verified():
    raw = SNAPSHOT.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError("A source revision requires manual review")
    src = raw.decode()
    tables = list(source_rows(src))
    if [len(t) for t in tables] != [23, 15, 8, 21, 15, 17, 3]:
        raise ValueError("review changed diagnostic items")
    if [row[1][1].upper()[2:] for row in tables[3]] != [entry[0] for entry in SEL]:
        raise ValueError("BMC SEL list differs from pinned source")
    for _, code, _, _, _, line in OTHER:
        if "0X"+code not in src.splitlines()[line - 1].upper():
            raise ValueError("review displaced code reference")
    return tables


def qualification(group, i):
    if group == 0:
        if i in (19, 20):
            return "仅解释已有、明确标注测试模式与时间的环回结果。不得在训练中自动执行。"
        if i == 9:
            return "该快照使用连续三次读数均大于 10。须核同口、同时间序列及工具版本。"
        if i == 16:
            return "该工具快照的 24 小时内断链次数达 3 提示亚健康，达 5 提示异常。需去重及排除维护。"
        if i == 17:
            return "先确认真实 LLDP 对端。任一侧 auto 时该项不报配置不一致。"
        if i == 18:
            return "缺 LLDP 表明对端信息不足，不能直接判定断链。"
        if i == 10:
            return "读数为 IIC 寄存器状态，不能作为设备事件码查询。"
        if i in (14, 15) or i >= 21:
            return "按当时的双端连接、方向和端口角色复核，缺对端时至多报告本端。"
        return "确认光模块实际在位要求、型号、速率及 Lane。仅对支持项使用部件规格。"
    if group == 2:
        return {1: "查询 SEL 码表，事件时间与清除标志应单列。",
                2: "历史 linkdown 可为闪断，不能代表当前仍 Down。",
                7: "0x28000049 需 CPU、UBC、macro 与端口文本。",
                8: "验证该 L1 交换芯片的全部 CPU 端口异常。漏采不能当作全端口异常。"
                }.get(i, "保留传感器、通道、单位和驱动版本。核实是否仅为主机采集的同源副本。")
    if group == 4:
        return {1: "该工具快照比较 BER > 5×10⁻⁶。不能用于 CRC 错误数量判定。",
                2: "0x081300BC，需 CRC 快增的端口与对端。",
                3: "0xF10509，核实实际宽度与协商结果。",
                4: "0x8130059，核对 RX 或 TX 以及告警原因。",
                5: "按通道核实告警位，正常态为 Normal。示例 0x03 是 Flag。",
                6: "关注通道能否回到 Active，排除初始化过渡期。",
                7: "关注模块 Ready 状态，区分功率管理策略。",
                15: "原表提及 950 系列跳转路径，离线暂不支持。此处不推断 A3 支持。"
                }.get(i, "按模块及通道核对工况、规格和时间。双端对照须有实际端口映射。")
    if group == 5:
        if i <= 4:
            return {1: "hilink_type=4 下检查 cdr_los 字段。不要与光模块 LOS 混用。",
                    2: "hilink_type=1 下匹配 csr119_data 的 0x380 前缀，示例 0x3802 并非设备告警码。",
                    3: "核对源端实际端口与 Lane 的 SNR。",
                    4: "目的端需核对 XPU 类型和映射。"}[i]
        if i in (5, 13):
            return "只确认超时统计。需后续分支和对端证据才能缩小范围。"
        if i == 17:
            return "排除式结论。链路和端口检查不完整时不能推断对端 XPU 异常。"
        return "同一次超时与对应方向、端口状态或队列证据联合核实。不可从单次超时反推故障端。"
    return "同一端口相同方向计算各 Lane 最大最小值差。快照描述 3 dB，交换侧还需核实速率和 800G 专用配置。"


def source_link(url, label):
    return f'<a href="{url}">{escape(label)}</a>'


def row(group, state, name, what, guard, source):
    return (f'<tr data-group="{group}" data-state="{state}"><td><b>{escape(group)}</b><br>{escape(name)}</td>'
            f'<td>{escape(what)}</td><td>{escape(guard)}</td><td>{escape(state)}<br>{source}</td></tr>')


def entries():
    tables = verified()
    for (code, obj, text, guard), (n, _) in zip(SEL, tables[3], strict=True):
        yield row("BMC SEL", "工具码义", "0x"+code, obj+" · "+text, guard, source_link(TOOLKIT+f"#L{n+1}", f"TK L{n+1}"))
    for family, code, obj, what, guard, line in OTHER:
        yield row(family, "工具码义", "0x"+code, obj+" · "+what, guard, source_link(TOOLKIT+f"#L{line}", f"TK L{line}"))
    for code, text, guard in [
        ("80E01801", "Device Plugin 描述为片上内存多比特故障", "插件策略示例中 FaultTimeout 为 30 秒。需核实部署策略，不将其作为告警去重窗。"),
        ("81078603", "Device Plugin 描述为参数面网络故障", "插件策略示例中 FaultTimeout 为 20 秒。另有工具常量 LINK_STATUS_CHANGE，不能靠码值推断当前链路方向。"),
    ]:
        yield row("插件文档", "版本明示", code, text, guard, source_link(PLUGIN, "DP · FaultTimeout"))
    for line, code, obj, text in INTERNAL:
        caution = "只确认 26.2.0 诊断器符号与上下文。需实际输入、版本和绑定，不能单凭报告确定故障节点。"
        state = "工具内部" if line not in (92, 119) else "需核实"
        yield row("ascend-fd", state, code, obj+" · "+text, caution, source_link(FD+f"#L{line}", f"FD L{line}"))
    for code, category, guard in [
        ("80C98001", "RestartNPUCodes", "项目模拟的 npu-throttle 样例引用该值。未核实其精确硬件含义，严禁据此翻译成降频。"),
        ("8C1F8608", "NotHandleFaultCodes", "另见 Kubernetes 静默配置示例。策略或举例不能证明具体硬件含义。"),
        ("80E01801", "RestartBusinessCodes", "另有 DP 与 BMC 语义。策略项不能用来确定告警是否仍激活。"),
        ("81078603", "NotHandleFaultCodes", "须结合版本、是否自定义以及事件原文。见 DP 与 FD 两行。"),
        ("80E18402", "SeparateNPUCodes", "BMC 报告另有自己的键。不能把处置分类当作现场授权。"),
        ("80CB8009 / 80CB800A", "RestartRequestCodes", "相邻两个码的处理类相同，但 BMC 语义不同。"),
    ]:
        yield row("插件策略", "仅策略", code, "发行配置 · "+category, guard, source_link(POLICY+"faultCode.json", "DP · 配置"))
    yield row("插件策略", "仅策略", "0x00F10509", "SwitchFaultCode 配置按附加信息细分", "132332 与 132333 在 L2 及 CPU/NPU 端点上的分类不同。须匹配完整元组。", source_link(POLICY+"SwitchFaultCode.json", "DP · 交换配置"))
    for table_id, group in [(0, "主机"), (2, "BMC 检查"), (4, "交换机"), (5, "HCCS"), (6, "通用")]:
        for i, (line, cells) in enumerate(tables[table_id], 1):
            state = "仅离线复核" if table_id == 0 and i in (19, 20) else (
                "需核实" if table_id == 4 and i == 15 else "诊断项")
            paths = cells[2].replace("；", "、")
            paths = re.sub(r"(?<!^)(V[123]:)", r" / \1", paths)
            yield row(group, state, cells[0], paths, qualification(table_id, i),
                      source_link(TOOLKIT+f"#L{line}", f"TK L{line}"))


HEAD = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>昇腾 A3 · 故障码与 FaultDiag 诊断项核对库</title>
<style>
body{font:16px/1.68 system-ui,sans-serif;color:#16384a;background:#f4f8fa;margin:auto;max-width:1360px;padding:3vw}
header{background:#12374d;color:white;padding:18px 24px;border-radius:15px}header b{color:#b0f3de}
h1,h2{line-height:1.3}h1{font-size:clamp(25px,4vw,38px)}
h2{margin-top:1.6em}nav a{display:inline-block;margin-right:15px;margin-bottom:10px}a{color:#065e79}
section{background:white;border:1px solid #d7e5eb;margin:12px 0;border-radius:14px;overflow:auto}
table{border-collapse:collapse;table-layout:fixed;width:100%;min-width:900px}td,th{vertical-align:top;text-align:left;padding:12px;border-bottom:1px solid #dce7ec;overflow-wrap:anywhere}
tr:nth-child(even){background:#f7fafc}th{background:#d2eae8}td b{color:#036451}aside{background:#ffefcc;border-radius:12px;padding:14px}
form{background:#f4f8fa;position:sticky;top:0;padding:8px 0}button,input,select{max-width:100%;font-size:15px;padding:9px;margin:2px;border:1px solid #9eb0bd;border-radius:7px}
input{width:min(90%,320px)}button{color:#143f52;background:white;cursor:pointer}
[data-state="需核实"] td:last-child,[data-state="仅策略"] td:last-child{color:#884708;background:#fff0d6}
li{margin:.6em 0}code{font:14px/1.5 monospace;overflow-wrap:anywhere}small{color:#446175}strong{color:#065b50}
@media print{form,nav,.pick{display:none}body{font-size:11px}table{min-width:0}section{overflow:visible}tr{break-inside:avoid}tr[hidden]{display:table-row}}
</style>
<nav><a href="index.html">巡检首页</a><a href="#query">按码检索</a><a href="#cases">反例</a><a href="#limits">未决项</a><a href="#refs">版本依据</a><a href="log-correlation-research.html">日志关联</a></nav>
<header>夜莺 v9.4.0　/　巡检知识参考　/　2026-12-26
<h1>昇腾 A3 故障码与 FaultDiag 诊断项</h1>
<p>先选原始来源，再查同版本定义。<b>25 条完整告警码定义来自工具箱的 BMC 与交换机诊断规则。</b>另列 Device Plugin 的 2 条明示含义、24 个诊断器内部符号、7 条策略辨误和 66 条诊断项。共 124 条检索记录，存在同值异源与同源多视图。不能据此推算 A3 故障码总量、发生率或已支持的生产规则数。</p></header>
<p>可查的对象包括 HBM ECC、AIV、掉卡、HCCS、供电与散热、RoCE 端口、光模块、交换机和通信异常。根据公开文档与项目快照选取，未获得客户故障频次或当期完整硬件故障手册。没有给任何条目附加自动处置。</p>
<h2 id="query">按编码、告警现象或诊断项查询</h2>
<aside>输入十六进制码可省略 0x，检索忽略大小写和前导零。归一化只用于查找，同值命中可能分属不同来源。纯数字仍按文本或十六进制检索，不自动把 Prometheus 十进制值转换为另一编码。只有已确认编码体系、位宽、值类型和版本才可另行换算。无需网络，外链仅供核对。</aside>
<p class="pick">试查 <button data-q="80E01801">多比特 ECC</button><button data-q="0x00f10509">降 Lane</button><button data-q="80C98001">模拟降频码</button><button data-q="AISW_CANN_HCCL_029">HCCL CQE</button><button data-q="SNR">信噪比</button><button data-q="液冷">液冷</button></p>
<form onsubmit="return false"><input type="search" id="q" aria-label="搜索" placeholder="例如 0x56000005、掉卡、端口"><select id="group" aria-label="来源范围"><option value="">全部来源与对象</option>@@GROUPS@@</select><select id="state" aria-label="核实范围"><option value="">全部核实范围</option>@@STATES@@</select><button type="button" id="reset">清空</button> <strong id="count" aria-live="polite">124 条</strong></form>
<p id="empty" hidden>未找到对应记录。保留原始值、产品、固件和事件上下文，标记为未核实。不得按最接近的编码猜测含义。</p>
<section><table><thead><tr><th style="width:21%">来源 / 原码或检查名</th><th style="width:29%">含义或离线证据路径</th><th>还需核实什么</th><th style="width:16%">限用范围 / 来源</th></tr></thead><tbody id="items">@@ITEMS@@</tbody></table></section>
<p><b>来源标注</b>　TK 为 ascend-fd-tk 固定提交 e1c32ef7，L 为原文行号。DP 为 MindCluster Device Plugin v26.2.0。FD 为 ascend-fd v26.2.0 源码内部常量。完整出处见<a href="#refs">版本依据</a>。线上报告必须同时带上来源、原码和版本，不能只展示名称。</p>
<h2 id="cases">三个容易误判的例子</h2>
<ol>
<li><strong>80E01801 在三行中出现。</strong> BMC SEL 与 Device Plugin 文档对多比特 ECC 的解释相符。插件策略表还将该值归为一项处理类别。先按服务器序列号、芯片身份、启动代次、发生与清除时间查原始事实。插件刷新与报告转述可能来自同一底层事件，不能把三条检索结果当成三次独立错误。Device Plugin 配置里的 FaultTimeout 只影响相应处理流程，不是采样间隔、关联窗或持续时长实测值。</li>
<li><strong>F10509 和 00F10509 可同时被查到。</strong> 工具箱交换机活动告警以 0xF10509 识别降 Lane。另一个命名空间的 SwitchFaultCode.json 中，<code>[0x00f10509,132332,L2,na]</code> 在 NotHandleFaultCodes，<code>[0x00f10509,132332,npu,na]</code> 在 SubHealthFaultCodes。端点和附加字段会改变策略。不能把补零结果直接当作匹配键，更不能将插件中的 L2 与任意物理交换机等同。</li>
<li><strong>80C98001 在项目模拟中与降频同现。</strong> <a href="../../simulation/src/generate_fault_telemetry.py">模拟生成器</a>人为将它放入 npu-throttle。已核实的 Device Plugin 规则只给出处置分类。尚无对应型号的原始硬件文档证实其为降频码。保留原始码，并独立核对有效工作量、频率、温度和实际限制事件。</li>
</ol>
<h2>哪些数值能作为判据</h2>
<section><table><tr><th>字段来源</th><th>能确认的内容</th><th>不能外推的结论</th></tr>
<tr><td>BMC 告警表与交换机诊断逻辑</td><td>能核对 21 个 SEL 事件码、1 个 BMC 当前事件码和 3 个交换机活动告警码的具体检查方向。</td><td>不覆盖完整 DCMI、驱动、CANN 或所有 VRP 型号。BMC 事件有时还依赖电压轨、槽位与文本。</td></tr>
<tr><td>工具箱诊断逻辑列</td><td>该快照明示部分阈值，例如主机侧 24 小时断链计数、BER 条件、连续三次不可纠正码字计数及 Lane 间功率差。</td><td>这些属于特定版本算法。上线还需核实硬件产品、数据窗口、采集能力、参数覆盖与部署版本。</td></tr>
<tr><td>工具箱的异常输出示例列</td><td>例如 −15 dBm、8 dB、90 mA 或 CRC 统计阈值 1,000 是样例中展示的数值。</td><td>不能直接设置为全站默认值。优先对照部件与端口的实际规格，参见<a href="baseline-research.html">阈值来源研究</a>。</td></tr>
<tr><td>HCCS 的 csr119_data、IIC 状态、光模块 Flag</td><td>0x380 是特定寄存器前缀，0x3802 是示例。0x40、0x10 或 0x03 也可能是寄存器状态或位组合。</td><td>不能把寄存器样例录入完整事件码表。解析前核实字段位置、位宽与子类型。</td></tr>
<tr><td>FaultDiag 内部常量或配置</td><td>例如工具内部有针对 CQE 状态、Socket 异常和网络拥塞的分类。AI Core 报错分析配置还可能按多个寄存器组成的元组解释。</td><td>常量名与说明只证明有该分类，不能证明本次确实触发。不能把三元组中任一数值直接当成设备故障码。</td></tr></table></section>
<h2 id="limits">适用条件与未决项</h2>
<ul>
<li><b>设备型号。</b> 工具箱资料面向多个产品。主机通用 23 项、BMC 8 项、交换机 15 项、HCCS 17 项和通用 3 项为文档索引。未纳入明确列为 Ascend 950PR/950DT 主机额外诊断的 15 项。交换机表的 QoS Credit 项标记为待核，未确认可用于 A3。BMC 液冷与风冷只匹配实际部署部件。环回项仅解释已有结果，训练中禁止自动发起。</li>
<li><b>来源分流。</b> BMC SEL 对照 sel.txt，链路降级事件查 current_event.txt。交换机活动告警需要实际告警码和端口对象。普通 syslog 助记符如 IF_STATE 不能映射为以上三个交换机码。FaultDiag 文件表里的“故障码”也可能仅为工具内部定义，不能直接在 BMC 表查义。</li>
<li><b>Device Plugin。</b> 按 v26.2.0 的 Event 文档，type 固定为 Warning，reason 区分 Occur、Recovery、Notice，action 给故障级别。绑定对象指向插件 Pod。当前 <a href="../src/diagnostics.py">query_k8s</a> 只查作业和训练 Pod 的 UID，且投影未保留全部插件字段。因此这些查询没有返回插件事件时不能宣布设备无故障。需独立获授权地核对插件事件、节点与芯片分配。</li>
<li><b>码表与部署。</b> 应记录产品型号、驱动、固件、插件、工具箱版本、实际策略文件摘要、原始日志和解析时间。DCMI 返回码、错误码列表元素、设备日志正文中的事件号和归一化 event_id 四者用途不同。若缺真实部署版《健康管理故障定义》或《黑匣子错误码信息列表》，无法凭一个数值核实完整 DCMI 语义。未知或冲突项保持未决。</li>
<li><b>处置边界。</b> 本页不提交工具任务、不启用在线规则、不建议自动隔离、压测、拔插、更换或重启。只报告有时间、身份和原始引用依据的对象。已恢复的历史事件单列。看到检测项或案例不能推断当前任务发生了该故障。</li>
</ul>
<h2 id="refs">版本、证据与复现</h2>
<ul>
<li><b>TK。</b> 本地 <a href="../../../docs/references/ascend/网络与拓扑/FaultDiag-诊断项说明.md">诊断项快照</a>、<a href="../../../docs/references/ascend/网络与拓扑/FaultDiag-日志采集.md">日志输入</a>、<a href="../../../docs/references/ascend/网络与拓扑/FaultDiag-故障分析报告.md">报告字段</a> 与 <a href="@@TOOLKIT@@">固定上游提交</a>。生成时检查快照 SHA-256、表结构、21 条 SEL 和另外 4 条完整码的原文位置。文中所有诊断项路径仅用于查找已有制品。</li>
<li><b>DP。</b> MindCluster v26.2.0，提交 6cb6683c8b73d1c26341bb81a2c1cefe12a855ca。<a href="@@PLUGIN@@">插件事件与 FaultTimeout</a>、<a href="@@POLICY@@faultCode.json">芯片默认分类</a>、<a href="@@POLICY@@SwitchFaultCode.json">交换默认分类</a>。部署方可能自定义策略，查到默认类别不构成现场指令。</li>
<li><b>FD。</b> 同版本 <a href="@@FD@@">工具符号</a> 与 <a href="@@AI@@">AI Core 寄存器配置</a>。DP 和 FD 部分为人工核查后的静态摘录，离线再生成不会联网更新。</li>
<li><b>A3 HDK 26.1。</b> <a href="https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3DCMI/dcmia3_029.html">设备故障码来源</a>、<a href="https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3DCMI/dcmia3_032.html">故障类型解释的边界</a>。更多身份核验见<a href="log-correlation-research.html">日志关联报告</a>。</li>
</ul>
<p>从仓库根目录运行 <code>python3 -B -m modules.cluster_inspection.lab.fault_knowledge</code> 可用标准库和本地快照重新构建当前页。<a href="../lab/fault_knowledge.py">生成程序</a>未接触真实设备或客户数据。</p>
<script>
const el=id=>document.getElementById(id), rows=[...document.querySelectorAll('#items tr')];
function key(s){return s.toLowerCase().replace(/^0x/,'').replace(/^0+(?=[0-9a-f])/,'')}
function update(){
 const q=el('q').value.toLowerCase().trim(), exact=/^(?:0x)?[0-9a-f]{5,8}$/.test(q);
 let n=0;
 for(const r of rows){
 const codes=r.cells[0].textContent.match(/(?:0x)?[a-f0-9]{5,8}/gi)||[];
 const hit=exact?codes.some(c=>key(c)===key(q)):r.textContent.toLowerCase().includes(q);
 r.hidden=!(hit&&(!el('group').value||el('group').value===r.dataset.group)&&(!el('state').value||el('state').value===r.dataset.state));
 if(!r.hidden)n++}
 el('count').textContent=n+' 条';el('empty').hidden=n!==0;
}
function reset(){for(const k of ['q','group','state'])el(k).value='';update()}
for(const id of ['q','group','state'])el(id).addEventListener('input',update);
el('reset').onclick=reset;
for(const b of document.querySelectorAll('[data-q]'))b.onclick=()=>{reset();el('q').value=b.dataset.q;update()};
</script></html>"""


def render():
    rows = list(entries())
    if len(rows) != 124:
        raise ValueError("check record counts")
    result = HEAD.replace("@@ITEMS@@", "\n".join(rows))
    for tag in ("group", "state"):
        options = dict.fromkeys(re.findall(f'data-{tag}="([^"]+)"', result))
        result = result.replace(f"@@{tag.upper()}S@@", "".join(f"<option>{v}</option>" for v in options))
    return (result.replace("@@TOOLKIT@@", TOOLKIT).replace("@@PLUGIN@@", PLUGIN).replace("@@FD@@", FD)
            .replace("@@POLICY@@", POLICY).replace("@@AI@@", UPSTREAM+"component/ascend-faultdiag/src/ascend_fd/configuration/aicore-error-code-config-zh.json"))


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
