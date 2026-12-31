"""Build the self-contained source register from the exact inspection inventory."""
from collections import Counter
from html import escape as e
import json
from pathlib import Path
from urllib.parse import quote

from . import fault_knowledge as knowledge, rule_appendix as appendix, rule_research
from ..src import catalog_checks as checks, baseline, policy, publication, rules, vendor_rules as fd
from ..src.inspection_catalog import SCOPES

ROOT = Path(__file__).parents[1]
OUTPUT = ROOT.parents[1]/"docs/system/inspection-rule-sources.html"
META = json.loads(Path(__file__).with_name("vendor_sources.json").read_text())
HUAWEI = "https://github.com/Ascend/mind-cluster/blob/v26.2.0/"
NPU = HUAWEI + "docs/zh/scheduling/06_api/00_npu_exporter/01_prometheus_metrics_api.md"
BOOK = "https://raw.githubusercontent.com/Ascend/mind-cluster/e1c32ef724c33fe4be2de226c3ce7e8af204085b/docs/zh/resource/"
EXPORTER = "https://github.com/prometheus/node_exporter/blob/v1.8.2/collector/"
OP = {"gt":">","ge":"≥","lt":"<","le":"≤","ne":"≠"}


def link(url, name):
    return f'<a href="{e(url)}">{e(name)}</a>'


def upstream(file, lines):
    return link(HUAWEI+META["files"][file]["path"]+"#L"+lines.replace("-", "-L"), file+" · "+lines)


def origin(c):
    n = c.name
    if n in META["npu"]:
        m = META["npu"][n]
        first = link(NPU+"#L"+str(m["doc_line"]), "Exporter L"+str(m["doc_line"]))
        return (f'{first} · {e(m["unit"] or c.kind)}<br><code>{e(m["hdk"])}</code>'
                f'<small><a href="#workbooks">HDK · {m["sheet"]} 第 {m["row"]} 行<br>数据字典 · labels 第 {m["dictionary_row"]} 行</a></small>')
    if c.source == "node_exporter":
        module = {"load1":"loadavg_linux", "memory":"meminfo_linux", "pressure":"pressure_linux",
                  "vmstat":"vmstat_linux", "network":"netdev_common", "filesystem":"filesystem_common",
                  "disk":"diskstats_common", "nfs":"nfs_linux", "cpu":"cpu_linux"}[n.split("_")[1]]
        if n == "node_disk_io_now":
            module = "diskstats_linux"
        return link(EXPORTER+module+".go","node_exporter · "+module)+f"<small>{c.kind} · 按现场版本核对</small>"
    if c.source == "kube-state-metrics":
        file = "cluster/node" if n.startswith("kube_node_") else "workload/pod"
        return link("https://github.com/kubernetes/kube-state-metrics/blob/v2.15.0/docs/metrics/"+file+"-metrics.md", c.source)
    if c.source == "kubelet":
        return link("https://kubernetes.io/docs/reference/instrumentation/metrics/#"+n.replace("_","-"),"kubelet · 卷统计")
    if c.source == "训练日志适配":
        return "项目定义 · 按作业尝试从训练日志归一，须现场映射与去重"
    if c.source == "cAdvisor":
        return link("https://github.com/google/cadvisor/blob/master/docs/storage/prometheus.md", "cAdvisor · 容器指标")
    if n == "up":
        return link("https://prometheus.io/docs/concepts/jobs_instances/", "Prometheus · 抓取目标状态")
    if c.source == "交换机映射适配器":
        return '站点交换机遥测 → 统一字段<small>metric_names.py · 原始 MIB、路径或设备命令需现场提供</small>'
    return e(c.source)+"<small>项目模拟 · inspection_catalog.py<br>尚无现场原始字段绑定</small>"


def basis(n, status):
    if n in rules.HEALTH:
        return "官方枚举＋项目窗口规则", "rules._inspect", "接口定义健康码。窗内出现过异常就保留是项目策略。"
    if n in rules.ERRORS:
        return "项目增量规则", "rules._inspect", "官方定义计数含义。增量大于零只证实发生错误，不等于厂商故障线。"
    if n in policy.BUILTIN:
        return "项目内置候选", "policy.BUILTIN", "判据来自项目，按有效现场值或计划例外优先覆盖。"
    if n in checks.CHECKS:
        evidence = "项目窗内筛查" if status=="窗内变化" else "项目状态与变化规则"
        if n in checks.DERIVED:
            evidence = "项目回放检查"
        ref = "catalog_checks.evaluate"
        if n==checks.STEP_DURATION:
            ref += " / catalog_checks.step_window / step_timing.StepHistory.observe"
        if n==checks.LAST_STEP:
            ref += " / step_timing.progress_limit"
        if n in baseline.DIRECTION:
            ref += " / baseline.sustained"
        if n in policy.SUPPORTED:
            ref += " / policy.threshold"
        return evidence, ref, "与现场策略和双基线分开核验。单独偏移不能证明训练受影响。"
    if status in ("辅助分母","事件证据"):
        return "项目证据处理", "rules._ratio" if status == "辅助分母" else "batch.CODE_FIELDS", "不单独计作故障。"
    raise ValueError(f"no registered source for {n}")


def metrics():
    from .catalog_replay import verify
    from .metric_samples import SHAPES
    results = verify()
    counts = Counter()
    rows = []
    for i,(c, _, (_, _, method, guard)) in enumerate(rule_research.checks(), 1):
        n = c.name
        status, decision = appendix.metric_method(c)
        counts[status] += 1
        b, ref, note = basis(n,status)
        if status == "内置候选":
            decision = publication.describe(n, policy.BUILTIN[n])+"。"+decision
        if n == fd.FREQ:
            note = "另支持 FD-NPU-01。降频、空闲节能和温度保护须结合负载与设备事件复核。"
        names = {"normal_samples":"未命中", "candidate":"候选", "unknown":"未决", "support":"辅助",
                 "signal":"信号", "not_evaluated":"未判定"}
        extra = "<small>回放：" + " / ".join(names[x[0]] for x in results[n]) + "</small>"
        unit,base,trigger,shape = SHAPES[n]
        example = {"progress":"每步更新时间戳 → 保持 90 秒", "uptime":"运行时间递增 → 重置后递增",
                   "code":"无事件占位 → 合成码 900001"}.get(shape,f"{base} → {trigger} {unit}")
        extra += "<small>合成对照与扰动 · "+e(example)+"</small>"
        if n in fd.INPUTS:
            extra += '<a href="#fd-npu">参与同卡低频复核</a>'
        if n in rules.HEALTH:
            guard = "查询不完整时保留可见线索，最终判定未决。"
        title = appendix.lib.NPU_TITLES.get(rule_research.metric_key(n), c.title.split(" · ")[-1])
        keys = SCOPES[c.scope][1]
        cells = (f'<small>M{i:03}　{c.group} / {c.scope}</small><b>{e(title)}</b><code>{e(n)}</code><small>{keys}</small>',
                 origin(c),
                 f'<b class="badge">{e(status)}</b>{e(decision)}<small>{e(b)} · {e(ref)}</small>{extra}',
                 f'{e(c.rule)}<small>{e(guard)} {e(note)}</small>')
        rows.append(f'<tr id="m{i}" data-name="{n}" data-cat="{status}" data-group="{c.group}">'+
                    appendix.cells(cells,("指标与身份","采集出处","程序与判据来源","人工复核"))+'</tr>')
    return counts, appendix.table(("指标 / 对象键","指标来源与单位","判定方法 / 规则出处","复核条件与边界"),rows)


def source_list():
    return appendix.table(("v26.2.0 路径","Git 对象 / SHA-256"),[
        f'<tr><td>{link(HUAWEI+m["path"],m["path"])}</td><td><code>{m["blob"]}</code><code>{m["sha256"]}</code></td></tr>'
        for m in META["files"].values()])


def render():
    counts, table = metrics()
    total = sum(counts.values())
    ln, logs = appendix.log_rules()
    items = list(knowledge.entries())
    refs = appendix.table(("对象 / 项目","含义或记录位置","适用条件及限制","证据类型 / 原文"),items)
    filters = ''.join(f'<option>{k}</option>' for k in counts)
    groups = ''.join(f'<option>{k}</option>' for k in appendix.GROUPS)
    books = ''.join(f'<li>{link(BOOK+quote(k),k) if k.endswith(".xlsx") else link(NPU,k)}<code>{v}</code></li>'
                    for k,v in META["references"].items())
    optics = appendix.table(("光模块 / 方向","单位","低告警","低预警","高预警","高告警"),[
        f'<tr><td>{p} / {d.upper()}</td><td>{unit}</td>'+''.join(f'<td>{v if v is not None else "—"}</td>' for v in band)+'</tr>'
        for (p,d,unit),band in fd.OPTICS.items()])
    return HEAD+f'''
<header><small>SREAgent　/　昇腾 A3　·　2026-12-28　·　离线版</small>
<h1>巡检指标、诊断规则与来源台账</h1>
<p>从监控字段查到采集接口，再从异常结论追到厂商代码、项目算法或现场策略。适用于集群巡检模块，夜莺 v9.4.0，规则目录 2026-12-29。</p>
<div class="numbers"><b>{total} 项指标</b><b>{len(META["npu"])} 项 NPU 接口映射</b><b>{ln} 条日志规则</b><b>{len(items)} 条复核资料</b></div></header>
<nav><a href="#vendor">厂商判据</a><a href="#metrics">指标台账</a><a href="#logs">日志规则</a><a href="#knowledge">故障码</a><a href="#sources">版本与出处</a></nav>
<main>
<h2>怎么看一条规则</h2>
<p>以 NPU 频率为例。工作簿回答“从哪里取值”，DCMI 文档回答“取值代表什么”，FaultDiag 源码回答“该工具何时报告异常”。项目在此基础上增加身份、完整性和采样检查。四类依据应分别保留。</p>
<div class="chain"><div>DCMI 当前频率<small>MHz / 类型 7</small></div><i>→</i><div>NPU Exporter<small>同节点、同 Die</small></div><i>→</i><div>夜莺代理取数<small>同一已冻结窗口</small></div><i>→</i><div>判定与复核<small>规则、窗口、证据</small></div></div>
<aside>厂商提供的字段含义、故障分析工具默认值和设备的物理规格是三件事。站点如果采用不同的工具版本、采集语义或固件策略，应先复核。未取得厂商定值的条目明确标注为项目规则或待现场确认。</aside>
<h2 id="vendor">一、已核对并实现的厂商判据</h2>
<h3 id="fd-npu">FD-NPU-01　活跃计算期间的持续低频</h3>
<p><b>在线可选。</b> 依据 MindCluster {META["tag"]} 的 NPUChecker，代码见 {upstream("na_detection.py","33-95")}、{upstream("na_detection.py","97-152")} 和 {upstream("node_parse_job.py","69-105")}。上游从 npu-smi 记录生成 NAD 文件，项目用同卡四条时序做保守适配。</p>
<table><thead><tr><th>步骤</th><th>工具源码</th><th>本项目的适配和限制</th></tr></thead><tbody>
<tr><td>1　确定比较值</td><td>按设备分组。有 rated_freq 列时取该卡最大值，否则采用 {fd.FALLBACK_MHZ} MHz。</td><td>同一计划只用于已核实的同额定频率设备。可登记 rated_mhz，省略时显式标明使用工具回退值。回退值不代表所有 A3 卡的最低工作频率。</td></tr>
<tr><td>2　排除空闲</td><td>同一设备当前频率严格低于比较值。有 aicore_rate 列时转整数后必须大于 0。</td><td>强制要求频率、芯片温度、AI Core 利用率、功耗同卡同刻且查询完整。空闲打断计数，活动信息不足或绑定无效时保留未决。功耗只作输入完整性与旁证。</td></tr>
<tr><td>3　连续性</td><td>检查原始行索引连续至少 {fd.MIN_POINTS} 条。注释提到一分钟，代码没有按秒比较。</td><td>另按 max_gap_ms 断开采样缺口。若周期 15 秒，4 个点首尾相隔 45 秒，不写成已持续 60 秒。保留最近的高温命中段，若无高温则保留最近低频段。</td></tr>
<tr><td>4　温度关联</td><td>只在满足连续条件的低频区间查温度 ≥ {fd.HOT_C} ℃。对应 {upstream("fault_code.py","89-92")} 中两类内部结果。</td><td>有同段高温才标“低频伴高温”，否则只标持续低频候选。105 ℃ 不是本项目给所有温度指标设的告警线，不推断热保护已触发。</td></tr></tbody></table>
<p>示例：核实额定值为 1,600 MHz，活跃时连续读到 1,490、1,500、1,510、1,500 MHz。若同刻峰温为 105 ℃，命中低频伴高温候选。若峰温出现在低频段之前，不做高温关联。1,600 MHz 仅为示例。</p>
<details><summary>启用方法与缺证处理</summary>
<p>使用随包 vendor-a3.json 的计划结构，在 plan 内选择版本并填写真实依据。保留独立库存与有效期，按同一硬件规格分开登记。不要在未核实平台时启用。示例文件的 verified_prom=false，需经完整性验收才可在真实登记中标为可信。</p>
<pre>"faultdiag": {{"profile":"{fd.PROFILE}", "source_ref":"asset-revision-42", "rated_mhz":1600}}</pre>
<p>所需字段依次为 {", ".join(f"<code>{n}</code>" for n in fd.INPUTS)}。四项同批规划，不追加未授权查询。现有条件无法补齐时保留未决。未选择此扩展的旧计划继续使用原判据。可从 metric-checks 点查结果和 HTML 报告的“FaultDiag 同卡复核候选”查看依据。</p>
</details>
<h3>FD-BER-01　交换机单端口误码率</h3>
<p><b>离线复核。</b> 只接受已核实的无量纲 BER（0 到 1）。不能用 FCS、CRC 数量、瞬时丢包数或链路丢弃量替代 BER。需要事先选择下列一种模式。</p>
<ul><li>故障分析 diagnosis：严格大于 5×10⁻⁶ 才提示候选，等于时不命中。{upstream("bit_err_rate_analyzer.py","27-43")} · {upstream("constants.py","51")}</li>
<li>工具默认巡检 default_inspection：从高到低依次检查 ≥ 2×10⁻⁴ 运维故障、≥ 5×10⁻⁵ 运维告警、≥ 5×10⁻⁶ 交付故障。只返回最高命中档。须核实客户采用的配置及端口。{upstream("check_ber.py","38-67")} · {upstream("default_inspect_config.py","36-40")}</li></ul>
<h3>FD-LINK-01　HCCN 端口断链</h3>
<p><b>离线复核。</b> 对单个 NPU 端口可信 DOWN 历史去重并排序，取任意连续 24 小时内最大次数，恰好相隔 24 小时也计入。达到 3 次提示亚健康，达到 5 次提示异常。核实维护与采集完整性，不能用交换机端口短窗增量代替，也不能推断故障发生在本次训练。依据 {upstream("host.py","228-251")}、{upstream("host_analyzer.py","162-178")}、{upstream("threshold_config.py","60-61")}。</p>
<h3>FD-OPT-01　光模块单通道光功率</h3>
<p><b>离线复核。</b> 条件为已确认在位、模块类型、端口、通道、方向与单位。按高告警、高预警、低告警、低预警顺序比较，严格高于或低于对应阈值。等于告警线时仍可能跨过预警线。横杠表示该档没有配置。</p>
{optics}
<p>依据 {upstream("threshold_config.py","68-88")}、{upstream("threshold_config.py","134-149")}、{upstream("threshold.py","83-109")}、{upstream("optical_module.py","121-139")}。型号分支见 {upstream("threshold_loader.py","35-64")}。base 和标准 800G 分开选择。LPO 和 NIC 的特殊配置、带现场覆盖的阈值均不自动套用。mW 与 dBm 不能直接混用。</p>
<details><summary>复现三类网络离线核验</summary><p>以下命令在源码根目录运行，或在新版 tools 镜像内以 Python 运行并提供挂载的样例路径。每份文件只对应一个对象与端口。verified 表示已有人工核实的输入依据，不执行采集、设备登录、回环测试或处置。</p>
<pre>python3 -m modules.cluster_inspection.src.vendor_rules modules/cluster_inspection/examples/vendor-ber.json
python3 -m modules.cluster_inspection.src.vendor_rules modules/cluster_inspection/examples/vendor-link.json
python3 -m modules.cluster_inspection.src.vendor_rules modules/cluster_inspection/examples/vendor-optics.json</pre>
<p>故障诊断需保留原始文件、观测时间、设备版本和端口映射。仅有不完整历史时禁止用零次断链当作健康。没有受信测量值时不做故障结论。</p></details>
<p>2026-12-28　<a href="a3-inspection-review.html">A3 覆盖评审与现场验收</a>。合成数字仅验证程序，累计量展示每 10 秒增量或一次事件的新增量。状态按离散值构造，进度按最后完成时刻检查。不能将示例值用作规格线。</p>
<h2 id="metrics">二、逐项指标与诊断依据</h2>
<p>每项都有集群键，表内列出其他身份键。每行“回放”依次是正常对照、触发或异常输入、缺测，三类均通过合成时序调用程序实测。分母不增长记未决，派生状态和原始错误码保留为辅助证据。Δ 表示同一对象有效窗口内末值减首值。回退、分母为零、查询不完整或超过规定间隔时不跨缺口下结论。末尾 N 点与限值由策略给定。只读到数据不等于已判定。</p>
<aside>162 项均具备执行分支。9 项直接信号、16 项内置候选、49 项状态和变化、82 项窗内偏移、6 项证据核验。数据来源仍分现场接口、模拟字段和需映射项。不得根据程序覆盖推定现场已经采齐。</aside>
<p>窗内偏移是项目选择的保守筛查。把窗口开头 20 个值作为对照，以中位数上下 3 × MAD ÷ 0.6745 和对照极值形成包络。连续三点严格在同侧包络外才入选。变化速率使用相邻增量除以实际秒数，比率用同对象同时间的相邻增量相除，至少 24 个原始点。瞬时值至少 23 点。没有足够样本、采样间隔超限、复位或缺分母均保留未决。它不能排除窗口开始前已有的持续异常，也不能排除正常负载变化。</p>
<p>动态链路与 Lane 按库存展开，刻意选入的模拟字段仅在验证等价映射后才可针对现场取数，两个派生状态只用于回放。作业耗时按历史统计比较，末次完成时间依据至少 5 个有效推进间隔动态计算期限，延迟不等于 Hang。码值、分母与回放记录不重复计为独立异常。</p>
<p>判据选择：健康枚举与计数检查经 <code>rules.py</code> 执行。阈值按计划例外、现场通用、内置候选的顺序取用。<code>metric_audit.decide</code> 按单个指标对象保留一条主要判定。多种方法同时命中不重复计票，其他证据可在明细中复核。</p>
<div class="filters" hidden><input type="search" aria-label="搜索指标" placeholder="搜索名称、接口、条件或代码位置"><select aria-label="设备类别"><option value="">所有设备类别</option>{groups}</select><select aria-label="判定类型"><option value="">所有判定类型</option>{filters}</select><button>重置</button><output></output></div>
<div id="inventory">{table}</div>
<p>可选 reference_groups 支持 87 项。程序按已确认的对象与可比时段读取历史，排除登记区间。每段三个有效值，至少 20 段历史、5 个独立同类对象。旧版 11 项预填历史继续保留。不对同一指标同时启用两种历史路径。</p>
<h2 id="logs">三、日志规则来源与判据</h2>
<p>下表是项目 <code>examples/log-incident.json</code>、<code>joint-incident.json</code>、<code>a3-log-incident.json</code>、<code>extended-logs.json</code> 四份模拟计划的唯一规则，以同一规则 ID 校验内容一致。它们是登记示例，未获得客户实测确认。执行位置为 <code>log_scan.query / parse / _judge</code>。告警规则 ID 用于关联，不能代替下列判定。</p>
<p>先核实窗口三段心跳、对象、时间、分片及来源。排除计划事件并按 origin_id 去重。Pod 必须匹配作业尝试和完整时段分配。消息按短语，模板或故障码按精确条件。频率规则须同时满足计数、倍率、绝对增幅和两侧对照要求，缺分母或未达到 min_requests 时未决。</p>
<p><a href="https://github.com/kubernetes/kubernetes/blob/v1.32.0/pkg/kubelet/events/event.go">kubelet 事件定义</a>与<a href="https://github.com/kubernetes/kubernetes/blob/v1.32.0/pkg/kubelet/eviction/helpers.go">驱逐事件定义</a>提供 FailedMount、FailedAttachVolume、BackOff、Unhealthy、NodeNotReady、Evicted 的原因名。按对象类型、UID、原因及事件时间归一到模板。其余模板名、动作与触发条件由项目定义，不是厂商原始消息。</p>
<p>归一后的恢复动作 up、recovery、recovered、cleared、resolved 不进入信号和频率计数。缺失或采用其他拼写的动作需先在上游澄清。每请求频率的分母要求请求记录去重后入库。</p>
<p>扩展库包含 3 个交换机活动告警码。依照下表固定版本的 TK 码义核实，按精确码族、组件、版本、码值和 raise 动作匹配。其余 {len(items) - 3} 条资料用于解释与复核。另有 4 个重试模板来自项目定义，须核实日志和请求口径。</p>
{logs}
<h2 id="knowledge">四、故障码、插件策略与诊断器的边界</h2>
<p>在线结构化事件由 a3_native_logs.py 和 log_evidence.py 归一。VRP 端口变化需要唯一端口及明确方向，CANN、HCCL 的码须结合组件和版本。FaultDiag、设备插件和交换机的事件码必须按来源区分。{upstream("faultCode.json","1")} 中的处理策略不能代替设备故障解释。原始日志与转发副本不重复计票。</p>
<details><summary>展开 {len(items)} 条来源记录与适用条件</summary><p>TK 指 FaultDiag Toolkit 固定源码快照，DP 指 Device Plugin，FD 指诊断器内部符号。供人工复核，只有明确接入的规则才执行。</p>{refs}</details>
<h2 id="sources">五、版本、原始依据和维护方法</h2>
<p id="workbooks">NPU 字段按 <a href="{NPU}">MindCluster v26.2.0 Prometheus 接口</a>核对，行号指 Markdown 源文件。另据固定提交 e1c32ef7 的两个工作簿标出 HDK 接口页签与行号，以及数据信息说明 labels 行号。两套版本不能自动视为相同。三项动态 X 指标必须核实该型号的链路或 Lane 编号。</p>
<ul>{books}</ul>
<ul>
<li><a href="https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3DCMI/dcmia3_049.html">A3 DCMI 26.1</a> 提供当前频率与 TDP 额定频率定义。<a href="https://www.hiascend.com/doc_center/source/zh/CANNCommunityEdition/910beta2/devaids/Profiling/atlasprofiling_16_0059.html">CANN 变频说明</a>列举节能和温度保护。<a href="https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html">A3 HCCN 计数器</a>用于核实方向和报文口径。</li>
<li>Linux <a href="https://docs.kernel.org/accounting/psi.html">PSI</a>、<a href="https://docs.kernel.org/admin-guide/iostats.html">I/O 统计</a>和 node_exporter 提供计量定义。表内 master 链接为上游参考路径，实施时必须另存现场版本。模拟字段来自 inspection_catalog.py 与项目回放，不具有厂商规格效力。</li>
<li><a href="https://www.itl.nist.gov/div898/software/dataplot/refman2/auxillar/mad.htm">NIST 的 MAD 定义</a>支持尺度换算。至少 20 个历史窗口、5 台其他主机、3 个连续点、同类分组与三倍尺度是项目判据。每个采样位置的波动半宽取最小变化量与 3 × MAD ÷ 0.6745 的较大者。</li></ul>
<details><summary>展开 {len(META["files"])} 份厂商源码和配置文件指纹</summary>
<p>MindCluster {META["tag"]}，上游树标识 {META["tree"]}。逐文件核对 Git blob ID，另记 SHA-256 供复验。索引传输不完整，以下仅列成功核对的文件。未使用树索引推断不存在其他实现。</p>{source_list()}</details>
<p>台账由 modules/cluster_inspection/lab/source_register.py 生成。更新厂商版本时重新核对 vendor_sources.json、输入字段和运算符，复测边界后再更新规则和页面。现场应保留设备型号、固件、导出器版本、策略版本、来源引用、授权范围和样本验收日期。</p>
</main>'''+TAIL


HEAD = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>昇腾 A3 巡检指标、诊断规则与来源台账</title>
<style>
*{box-sizing:border-box}html{scroll-padding-top:85px}body{margin:auto;max-width:1360px;background:white;color:#15314a;font:16px/1.75 system-ui,"Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
header{background:#10344b;color:white;padding:34px 4%;border-top:5px solid #1aa796}h1{font-size:clamp(25px,3.4vw,40px);line-height:1.35;margin:14px 0}
header p,header small{color:#d4e8eb}.numbers,nav,.filters{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.numbers b{background:#235268;color:#d9fff6;padding:6px 12px;border-radius:6px}nav{padding:15px 4%;border-bottom:1px solid #c9dae3;gap:16px}
a{color:#006963;text-underline-offset:4px}main{padding:0 4% 3em}h2{font-size:25px;margin:34px 0 10px}h3{color:#075950;font-size:20px;margin:25px 0 8px}
table{font-size:15px;border-collapse:collapse;table-layout:fixed;width:100%;margin:18px 0}th,td{padding:12px;text-align:left;border:1px solid #d2e1e6;vertical-align:top}th{background:#153b50;color:white}
tr:nth-child(even){background:#f4f9fa}code,pre{display:block;white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.55 monospace;background:#eff4f8;padding:6px;margin:6px 0}p code{display:inline;padding:1px 3px}
td small,.chain small{display:block;color:#486173;font-size:14px;margin:4px 0}
.badge,summary,aside{background:#e1f4ed;color:#095b54;padding:12px 16px;border-radius:6px}summary{font-weight:bold;cursor:pointer}.badge{display:block;width:fit-content;padding:2px 7px;margin:0 0 6px}
.chain{display:flex;gap:12px;align-items:center;margin:20px 0;color:#125864}.chain div{flex:1;padding:12px 4px;background:#edf6fa;text-align:center;border:1px solid #c4dce1;border-radius:9px;font-weight:bold}.chain i{font-style:normal}
.filters{position:sticky;top:0;background:white;padding:12px 0;border-bottom:1px solid #c4dce1}input,select,button{font:inherit;padding:7px 10px;border:1px solid #84a2ac;color:#10344b;background:white;border-radius:6px;max-width:100%}input{flex:1;min-width:min(100%,240px)}button{cursor:pointer}button:hover{background:#e1f4ed}
[hidden]{display:none}details{margin:16px 0}li{margin:7px 0}
@media(max-width:760px){.filters{position:static}.chain{flex-direction:column;gap:4px}.chain div{width:100%}.chain i{transform:rotate(90deg)}table,tbody,tr,td{display:block}thead{display:none}td{padding:8px 10px;border:0}td:first-child{background:#e8f1f5;font-weight:bold}tr{border:1px solid #d2e1e6;margin-bottom:12px}td:before{content:attr(data-label);font-weight:600;display:block;font-size:13px;color:#006963}td:first-child:before{display:none}}
@media print{.filters,nav{display:none}header,header p,header small,th{background:white;color:black}tr[hidden]{display:table-row}details::details-content{content-visibility:visible}tr{break-inside:avoid}td,td small,td code{font-size:9pt;padding:5px}}
</style>"""
TAIL = """<script>
const bar=document.querySelector('.filters'),q=bar.querySelector('input'),[group,cat]=bar.querySelectorAll('select');
for(const table of document.querySelectorAll('table')){
 const titles=[...table.querySelectorAll('th')].map(x=>x.textContent);
 for(const row of table.tBodies[0].rows)Array.from(row.cells).forEach((td,i)=>td.dataset.label=titles[i]);
}
const rows=[...document.querySelectorAll('[data-name]')].map(row=>[row,row.textContent.toLowerCase()]);
function filter(){
 let count=0;
 for(const [r,text] of rows){
 r.hidden=!!((group.value&&r.dataset.group!==group.value)||(cat.value&&r.dataset.cat!==cat.value)||!text.includes(q.value.trim().toLowerCase()));
 if(!r.hidden)count++;
 }
 bar.querySelector('output').textContent=count+' / '+rows.length+' 项';
}
bar.addEventListener('input',filter);
bar.querySelector('button').onclick=()=>{q.value=group.value=cat.value='';filter()};
bar.hidden=false;filter();
</script></html>
"""

if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
