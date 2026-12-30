"""Refresh only the inline appendix of the offline system brief."""
from collections import Counter
from html import escape
import json
from pathlib import Path

from . import fault_knowledge, rule_research
from ..src import log_library, references
from ..src import catalog_checks as checks, baseline, batch, log_scan, policy, rule_library as lib, rules, service
from ..src.inspection_catalog import SCOPES

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT.parents[1]/"docs/system/ascend-sre-brief.html"
START = "<!-- BEGIN INSPECTION RULES -->"
END = "<!-- END INSPECTION RULES -->"

GROUPS = {"NPU":"npu", "网络":"net", "主机":"host", "存储":"disk", "Kubernetes":"k8s","训练":"train", "采集":"collection"}
from .a3_logs import EXTRA
LOG_NOTES = {
    **{k:v for group in EXTRA.values() for k,v in group.items()},
    "io-retry": ("I/O 重试", "先核实同一挂载、请求分母及采样方式。对照读写时延、存储节点和维护记录。"),
    "oom": ("内核终止进程", "核实受害 PID、容器限制和所属作业。同机其他租户 OOM 不能归给本作业。"),
    "data-retry": ("训练输入重试", "绑定 Pod 和作业尝试。核对数据分片、缓存与读取时延，排除计划重放。"),
    "restart": ("容器重启", "结合容器退出码、重启计数和新旧 Pod UID，排除滚动发布、弹性重调度。"),
    "scheduling": ("调度失败", "核对 Pending 时段、资源请求和调度事件。不能由调度失败认定物理节点故障。"),
    "device-reset": ("设备复位", "查物理卡号、复位前后健康码、变更记录。仅有主机键时不能细化到卡。"),
    "runtime-code": ("CANN 运行时错误", "须同时匹配组件、码族、版本和码值。lab-v1 是模拟版本，不能套用到客户版本。"),
    "communication": ("通信超时", "回查同次通信、首个报错和对端。报超时的 Pod 可能只是等待者。"),
    "port-down": ("端口断开", "核对交换机、端口、管理状态、维护与对端。端口关闭不直接证明训练链路中断。"),
    "port-up": ("端口恢复", "与前次同端口断开记录配对。恢复不抹去历史异常，不另算故障。"),
    "storage-timeout": ("存储请求超时", "核对实际使用的挂载和后端，比较多机读写时延。共享域异常不得拆成多台故障。"),
}


def metric_method(c):
    status, text = default_method(c)
    mode = references.method(c.name)
    if mode:
        unit = ("相邻增量比" if mode=="ratio_high" else "相邻速率" if mode.startswith("rate_") or mode=="cpu" else "原值")
        text += f" 可选自动历史与同组比较（{unit}）。"
    return status, text


def default_method(c):
    source, text = configured_method(c)
    if c.name in checks.CHECKS:
        mode, description = checks.describe(c.name)
        if source == "配置判定":
            text = description + "。可选策略：" + text
        else:
            text = description + "。"
        if c.name in checks.INDEXED:
            text += "按独立库存编号展开 X，逐链路或逐 Lane 判断。"
        if c.name == rules.TX_PACKETS:
            text += "与重传指标同批时优先作分母。"
        if c.name == checks.FREQUENCY:
            text += "窗内复核需有效活跃登记或同刻利用率证明。"
        if c.status in ("仅模拟","需现场映射"):
            text += ("仅回放。" if c.name in checks.DERIVED else "现场需另映射实际字段。")
        return mode, text
    return source, text


def configured_method(c):
    """Separate code paths from research-only recommendations."""
    n = c.name
    if n in checks.CHECKS and n not in policy.SUPPORTED:
        return checks.describe(n)
    if n in rules.HEALTH:
        return "直接信号", "按现场极性转换。窗内任一点为 0 即留信号，1 表示该点正常，−1 或非法值未决。"
    if n in rules.ERRORS:
        return "直接信号", "同一对象的完整计数序列无回退且 Δ > 0。记录最后一次新增的区间和增量。"
    if n == batch.ERROR_CODE:
        return "事件证据", "单独查询主字段及已登记的 _1 至 _9。按时刻、设备与码值核验。仅出现码值不自动认定故障。"
    if n in rules.DENOMINATORS and n not in policy.DELTAS:
        return "辅助分母", "同一对象的 Δ 仅作分母。时间戳须逐点相同，Δ 为零或中途回退时派生值未决。"
    if n in policy.BUILTIN:
        if n in policy.HOST_DELTAS | policy.COUNTS | {rules.SWITCH_COUNTER}:
            return "内置候选", "同一对象窗口增量 > 0 列为复核候选。中途回退、采样间隔超限或少于两点时未决。"
        if n == rules.HBM_USED:
            return "内置候选", "同刻已用量 ÷ 总量 ≥ 100% 提示容量已满。分母不齐、变化或已用超过容量时未决。"
        if n == rules.CFS:
            return "内置候选", "有效调度周期内全部发生限流（比例为 1）时提示。总周期增量应大于零。"
        if n in rules.PRESSURE:
            return "内置候选", "该资源等待秒数增量 ÷ 实际观测秒数达到 1 时提示。超出 0～1 的数据未决。"
        return "内置候选", "挂载点可用字节为零时提示，核对配额和实际写入需求。"
    if n in policy.BINARY:
        return "配置判定", "末尾连续 N 点均不同于登记的期望值（ne）才列候选。只接受 0、1。"
    if n in rules.RATIOS:
        return "配置判定", {
            rules.CFS:"Δ限流周期 ÷ Δ调度周期。任一子区间限流增量大于总周期增量则未决。",
            rules.RETRIES:"Δ重传包 ÷ Δ发送包。按同端点同采样时间计算每发送包的重传次数。",
            rules.READ_TIME:"Δ累计读取秒数 ÷ Δ同盘读完成数，单位秒/次。",
            lib.WRITE_TIME:"Δ累计写入秒数 ÷ Δ同盘写完成数，单位秒/次。"
        }[n] + " 与现场限值比较。"
    if n in rules.PRESSURE:
        return "配置判定", "该资源的 Δ等待秒数 ÷ 实际观测秒数。仅接受 0～1，按现场压力线比较。"
    if n in rules.THROUGHPUT:
        return "配置判定", "Δ同网卡同方向字节 ÷ 实际观测秒数，按 B/s 与现场上下限之一比较。"
    if n in policy.DELTAS | policy.HOST_DELTAS | policy.COUNTS:
        hint = "当前量只比较本窗首尾净增量，任何回落均未决。" if n in policy.COUNTS else "用首尾增量与现场限值比较，按相同长度窗口配置。"
        if n == rules.TX_PACKETS:
            hint += " 同时可作重传分母。"
        return "配置判定", hint
    if n == rules.HBM_USED:
        return "配置判定", "同芯片同刻已用量 ÷ 总量 × 100，比较百分比。缺分母、容量变化或已用量越界则未决。"
    if n in policy.GAUGES:
        text = "末尾 N 点均满足现场比较条件才列候选。"
        if n in rules.OPTICAL:
            text += " 每个时刻必须同时读到模块在位。"
        if n == lib.FREQUENCY:
            text += " 固定阈值要求有效活跃成员，非正频率未决。另可启用 FD-NPU-01 检查连续四点活跃低频及同段高温。"
        if n in baseline.DIRECTION:
            direction = "偏低" if baseline.DIRECTION[n] == "low" else "偏高"
            text += f" 可另配双基线，末尾三点相对两组均持续{direction}才命中。"
        return "配置判定", text
    raise ValueError(f"missing decision for {n}")


def cells(values, headings):
    return "".join(f'<td data-label="{h}">{v}</td>' for h,v in zip(headings,values,strict=True))


def table(headings, rows):
    return ('<table><thead><tr>' + ''.join(f'<th scope="col">{h}</th>' for h in headings) +
            '</tr></thead><tbody>'+''.join(rows)+'</tbody></table>')


def metrics():
    grouped = {g:[] for g in GROUPS}
    counts = Counter()
    headings = ("检查项与来源", "程序执行条件", "现场复核与排除条件")
    for c, _, (_, _, method, guard) in rule_research.checks():
        key = rule_research.metric_key(c.name)
        title = lib.NPU_TITLES.get(key,c.title.split(" · ")[-1])
        status, logic = metric_method(c)
        counts[status] += 1
        basis = c.source
        if c.name in lib.FIELDS:
            field = lib.FIELDS[c.name]
            basis += " / " + field.basis + " · " + field.unit
        source = {"NPU":"npu","主机":"linux","存储":"linux","网络":"network",
                  "训练":"lab","采集":"lab","Kubernetes":"k8s"}[c.group]
        if c.source == "kubelet":
            source = "k8s"
        if c.scope == "网卡":
            source = "linux"
        label = (f'<b>{escape(title)}</b><code>{escape(c.name)}</code>'
                 f'<small>{c.scope} · <a href="#src-{source}">{escape(basis)}</a></small>')
        if c.status in ("仅模拟","候选接入") or c.name in checks.INDEXED:
            method = c.rule + "。" + method
        else:
            method = c.rule
        if c.name == rules.CHIP:
            method, guard = "若已经恢复，仍保留窗内异常点", "同 Die 的网络健康与 ECC 同时变化可补充证据，不能重复计票。"
        elif c.name == rules.NETWORK:
            method, guard = "核实链路是否预期连通及是否处于维护期", "仅凭不可达不能判断故障端。"
        elif c.name == batch.ERROR_CODE:
            method, guard = "核实版本、时间与码族", "无故障时可能无序列；未查后缀时必须保留覆盖缺口。"
        check = escape(method.rstrip("。")+"。"+guard).replace("；","，")
        row = (label, f'<b class="tag">{status}</b>{escape(logic)}', check)
        grouped[c.group].append(f'<tr data-metric="{c.name}" data-method="{status}">'+cells(row,headings)+'</tr>\n')
    nav = ' · '.join(f'<a href="#rules-{GROUPS[k]}">{k} {len(v)}</a>' for k,v in grouped.items())
    blocks = ''.join(f'<div class="listing"><h4 id="rules-{GROUPS[g]}">{g} · {len(rows)} 项</h4>'
                     +table(headings, rows)+'</div>' for g,rows in grouped.items())
    return nav, counts, blocks


def log_rules():
    entries = {}
    notes = dict(LOG_NOTES)
    for family,(_,_,codes) in log_library.FAMILIES.items():
        for code,title in codes.items():
            notes[family+"-"+code] = title, "按下文 FaultDiag Toolkit 码表复核事件对象、端口和清除动作。lab-v1 仅用于回放。"
    for name,title in zip(log_library.RETRIES,("网络重试","存储读重试","HCCL 重试","取数重试"),strict=True):
        notes[name] = title,"项目归一模板。每窗至少 50 个同口径请求，确认采样、去重和请求作用域。样例参数不作为现场默认值。"
    for f in ("log-incident", "joint-incident", "a3-log-incident", "extended-logs"):
        data = json.loads((ROOT/"examples"/(f+".json")).read_text())
        registered = service.validate_registry(data, data["namespace"])
        for item,*_ in registered.values():
            for src in item.get("log_scan",{}).get("sources",[]):
                for rule in src["rules"]:
                    entry = src["name"], src["scope"], rule
                    if entries.setdefault(rule["id"],entry) != entry:
                        raise ValueError("conflicting log examples")
    if entries.keys() != notes.keys():
        raise ValueError("review changed log rules")
    headings = ("日志与作用域", "实际匹配条件与结果", "需要复核的证据")
    rows = []
    for name, (source, scope, rule) in entries.items():
        title, note = notes[name]
        where = {"node":"节点", "pod":"作业 Pod", "switch":"交换机", "port":"交换端口"}[scope]
        mode = {"signal":"出现即留信号","recovery":"仅记恢复","frequency":"频率候选"}[rule["mode"]]
        conditions = ' 且 '.join(f'{k}={v}' for k,v in rule["match"].items())
        if "rate" in rule:
            r = rule["rate"]
            conditions += (f'。每请求，去重至少 {r["min_count"]} 次，比较至少 {r["min_history"]} 个历史窗和 '
                           f'{r["min_peers"]} 台其他主机。两侧均达到 {r["factor"]} 倍且增量 ≥ {r["min_delta"]} 次/请求。')
        label = f'<b>{title}</b><code>{name}</code><small>{source} · {where}</small>'
        row = (label, f'<b class="tag">{mode}</b>{escape(conditions)}', note)
        rows.append(f'<tr data-log="{name}">'+cells(row, headings)+'</tr>\n')
    return len(entries), table(headings,rows)


def render():
    nav, counts, rows = metrics()
    logs, log_table = log_rules()
    knowledge = list(fault_knowledge.entries())
    digest = '　'.join(f'<b>{k} {counts[k]}</b>' for k in
                      ("直接信号","内置候选","状态与变化","窗内变化","辅助分母","事件证据","辅助证据"))
    references = table(("来源与名称","码义或记录位置","适用条件","性质与出处"), knowledge)
    return f'''{START}
<section id="appendix" aria-labelledby="app-title">
<p class="kicker">附录　/　模块一 · 判定规则库　2026-12-29</p>
<h2 id="app-title">指标和日志逐项判定手册</h2>
<p>本附录按当前仓库的巡检目录、判定代码及四份日志演示登记生成。覆盖 {sum(counts.values())} 个指标目录项、{logs} 条唯一日志规则和 {len(knowledge)} 条离线复核资料。设备事件、恢复记录、人工参考与自动异常信号分别统计。客户特有的告警、私有日志及未登记的导出器字段不在清单内。</p>
<p class="indexlinks"><a href="#app-metrics">A　指标逐项表</a><a href="#app-logs">B　日志规则</a><a href="#app-evidence">C　事件与故障码</a><a href="#app-source">D　来源与配置</a></p>
<aside>本版对全部指标定义了执行规则。目录覆盖不等于现场数据覆盖。原 45 个模拟字段中，43 项要求显式映射到同义的现场字段，2 项派生状态限回放核对。当前规则版本为 <code>{service.RESULT_VERSION}</code>，另有 4 项训练字段需现场映射。</aside>
<h3 id="app-metrics">A　指标逐项表</h3>
<p>{digest}</p>
<p>9 项直接信号、16 项内置候选、49 项状态或变化检查、82 项窗内偏移，以及 6 项独立证据检查。每项都有程序分支。3 项分母检查连续性和有效增量，1 项错误码按来源和非零值核验，2 项派生状态只检查原始回放，不把同一事件计为第二个故障。</p>
<p>自动历史比较按对象显式启用，与已有单项候选并行，缺历史不抹去独立命中。没有这些参数时，程序以当前窗口较早的一段作为对照。必须有采样间隔上限 max_gap_ms，并且样本足够、有效、连续。<b>窗内变化属于项目复核线索</b>，运行开始时就已异常且一直不变的值无法靠此法排除。</p>
<p>窗内变化算法：用窗首 20 个值计算中位数和 MAD，参考上界取历史最大值与中位数加 3 × MAD ÷ 0.6745 两者的较大值，下界取历史最小值与中位数减去同一幅度两者的较小值。后续连续 3 点必须全部严格越过同侧边界。瞬时量至少 23 点，区间速率或比值至少 24 个原始点。变化方向见逐项表。未达到采样要求时明确标记未决，不代入演示阈值。</p>
<ol>
<li><b>先检查证据。</b> 使用事故时的独立库存匹配集群和对象键，检查来源、时间戳、单位、查询完整性及重复序列。缺测、计划外、未映射、限流及查询失败分别保留。指标最终判定需要完整查询；已看见的局部信号不能替整个窗口证明健康。</li>
<li><b>再算增量或状态。</b> Δ 表示同一对象窗口末值减首值，至少两个有效点。计数回退、整数计数精度不可靠或超过已登记采样间隔时不跨段求差。比值需要分子分母逐点时间戳对齐，分母增量必须为正。二值健康状态按现场 healthy 定义先统一极性。</li>
<li><b>最后应用策略。</b> 阈值用 gt、ge、lt、le、ne 表示大于、大于等于、小于、小于等于、不等于。瞬时值检查末尾连续 N 点，N 为 1～100。累计量、比值和按秒换算的速率每窗只比较一次。无参数记为缺判据，不能判正常。旧版预填历史支持 {len(baseline.DIRECTION)} 项。含这 11 项在内，共 87 项支持按 reference_groups 查询已核实的可比时段，按<a href="#metric-example">图 1C</a>逐位置比较，不对所有字段套同一阈值。</li>
<li><b>分清结论。</b> 直接信号确认状态事件或错误新增。配置越界及双侧持续偏移只能形成候选。单侧偏移需复核。未命中表示当前有效样本未满足该条规则。只有辅助项或查到故障码时，不能直接断言硬件故障。</li>
</ol>
<p>正式名称以等宽字体标出。每行右栏为人工复核建议和误判防范，不表示程序已自动检查全部外部条件。X 由库存中的 link 或 lane 数字替换，禁止跨编号拼接。故障码的 9 个附加字段归在主条目下，不重复统计。</p>
<div class="filter" hidden>
<label for="lookup">筛选指标</label><input id="lookup" type="search" placeholder="输入频率、ECC、磁盘或字段名">
<select aria-label="判定类别" id="method"><option value="">全部判定类别</option>{''.join(f'<option>{k}</option>' for k in counts)}</select>
<button type="button" id="clear-rules">清除</button><output id="matched-count" aria-live="polite"></output>
</div>
<p class="indexlinks">{nav}</p>
{rows}
<p>信号及频率匹配排除归一动作 up、recovery、recovered、cleared、resolved。恢复仍可单独登记。事件归一及测试覆盖见<a href="inspection-rule-sources.html#logs">日志台账</a>。</p>
<h3 id="app-logs">B　主动日志检查 · {logs} 条登记规则</h3>
<p>以下是 <code>log-incident.json</code> 和 <code>joint-incident.json</code> 中相同规则去重后的完整集合。入库前要把客户日志映射为结构化字段。模板、动作和错误码均为样例值；现场需按实际日志验证并版本化发布。</p>
<dl>
<dt>查询对象</dt><dd>按 cluster_id、source、log_source、窗口、目标 ID 过滤。节点和交换机可含未标命名空间的共享记录。Pod 还需 namespace、job_uid、attempt_id、pod_uid，端口还需 port。Pod 每个比较窗口必须有对应的完整绑定；不能用当前归属补齐历史。</dd>
<dt>送达与去重</dt><dd>来源须核验，窗口三等分后每段至少有一个 heartbeat。检查 timeout、分片和聚合桶。仅统计 expected=false 的实际事件，排除计划事件，维护状态缺失则未决。按 origin_id 去重，单项超过 {log_scan.ORIGINS} 个原始事件或存在桶截断时保留缺口。</dd>
<dt>事件匹配</dt><dd>message 使用 ES 短语匹配，template 与 code 使用精确匹配。三者选一。故障码必须同时核实码族、组件和产品版本。不同动作分开，恢复记录不认作新故障。</dd>
<dt>异常频率</dt><dd>每分钟频率 = 去重事件数 ÷ 窗口分钟数；每请求频率 = 去重事件数 ÷ 请求记录数。每请求规则可登记 min_requests。低于门槛或分母为零的窗口不参与判定和基线。分母要求上游每请求一条，不能用重复投递量充当请求数。</dd>
<dt>对照与结论</dt><dd>同角色、阶段、负载和采样方式下，按主机归并，剔除本机。比较自身历史中位数和同伴中位数。当前计数达标且两侧均满足倍数和绝对增幅时才列候选，详见<a href="#log-example">图 1D</a>。单侧偏离单列，缺少样本记未决。</dd>
</dl>
{log_table}
<h3 id="app-evidence">C　设备事件与故障码怎么复核？</h3>
<p>固定计划可读取 <code>a3_resource_event</code>。这是独立的证据通道，不能代替上面的主动日志检查。样本时区、事件时间和原始引用需能追溯，跨系统的同一事件只保留一组来源关系。</p>
<dl>
<dt>CANN / HCCL</dt><dd>保留事件时间、组件、等级、物理卡、码族与版本。核对同一作业尝试和通信关系。仅有 ERROR、超时、十进制码或单点时间重合，不足以判定故障节点。</dd>
<dt>交换机 VRP</dt><dd>按交换机、接口、事件码和时间核对。只有明确的单端口状态变化才标注 UP 或 DOWN，冲突方向或含多个端口的文本保留歧义。复核维护、路径和对端。</dd>
<dt>稀疏 NPU 错误码</dt><dd>可分别登记 <code>npu_chip_info_error_code</code> 与后缀 _1 到 _9，每条序列最多保留最后 64 个码样本并记省略量。空序列可能是未发生事件。按产品版本、码族和码值检索复核说明，不能由空序列宣告设备健康。</dd>
<dt>告警与专项报告</dt><dd>按登记的业务组、数据源、规则 ID、完整实体键和时间区间核对。告警源缺失或不完整记未知。FaultDiag 诊断项和插件处理策略供人工核对，不触发自动处置。</dd>
</dl>
<details id="fault-reference"><summary>展开 {len(knowledge)} 条参考记录 · BMC、插件、Ascend FaultDiag、交换机与 HCCS</summary>
<p>按项目已核对的版本快照列出。相同数字可在不同码族出现。列出的工具阈值只适用于对应版本和条件。TK、DP、FD 分别指工具诊断项、设备插件与诊断器源码，链接用于联网复查。</p>
{references}</details>
<h3 id="app-source">D　依据、责任与现场校准</h3>
<p id="src-k8s"><b>Kubernetes。</b> kube-state-metrics 取对象状态，kubelet 取卷统计。按集群、命名空间、对象 UID 和事故时绑定核对。事件按 reason 和对象归一，恢复动作排除，不能用转发次数推断故障次数。</p>
<p id="src-npu"><b>设备指标。</b> 对照<a href="inspection-rule-sources.html">巡检来源台账</a>可逐项查询 SDK 调用、说明页行号、规则实现和证据版本。 <a href="https://raw.githubusercontent.com/Ascend/mind-cluster/v26.2.0/docs/zh/scheduling/06_api/00_npu_exporter/01_prometheus_metrics_api.md">MindCluster v26.2.0 指标接口</a>定义字段、单位和健康枚举。<a href="https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3DCMI/dcmia3_049.html">A3 DCMI 频率接口</a>区分当前与额定频率。<a href="https://www.hiascend.com/doc_center/source/zh/CANNCommunityEdition/910beta2/devaids/Profiling/atlasprofiling_16_0059.html">CANN 变频说明</a>提示无任务节能和温度保护均能引起降频。它们不能提供所有集群通用的 MHz 下界。</p>
<p id="src-linux"><b>主机、容器与磁盘。</b> 参考 Linux 的 <a href="https://docs.kernel.org/accounting/psi.html">PSI</a>、<a href="https://docs.kernel.org/admin-guide/iostats.html">块设备 I/O 计数</a>、<a href="https://github.com/google/cadvisor/blob/master/docs/storage/prometheus.md">cAdvisor CFS 定义</a>及 node_exporter 的
{', '.join(f'<a href="https://github.com/prometheus/node_exporter/blob/master/collector/{file}.go">{name}</a>' for name,file in [('内存','meminfo_linux'),('OOM','vmstat_linux'),('压力','pressure_linux'),('网卡','netdev_common'),('块设备','diskstats_common'),('在途请求','diskstats_linux'),('文件系统','filesystem_common')])}。现场核对采集器版本、字段别名、单位和重置语义。原始内核时间需先换算为导出器使用的秒。</p>
<p id="src-network"><b>网络与日志。</b> 交换机按现场设备、接口、方向、Lane 和模块规格校验。研究清单中的回放字段不能当作厂商接口。<a href="{fault_knowledge.TOOLKIT}">FaultDiag 诊断项快照</a>与插件定义仅用于对应版本的复核。日志短语与模板来自项目登记，供应商代码必须按实际版本确认。</p>
<p id="src-lab"><b>项目规则和现场参数。</b> <a href="https://www.itl.nist.gov/div898/software/dataplot/refman2/auxillar/mad.htm">NIST 的 MAD 定义</a>支持尺度换算。偏移方向、持续点数、样本下限是项目选择。现场管理员登记 max_gap_ms、阈值、基线成员、最低变化量、日志规则和告警映射，使用已知正常、异常及缺数窗口核对后发布。巡检不自动导入任意夜莺告警表达式。</p>
<p>配置片段示例。下列数值仅用于演示。写入时延还需同盘写完成数。日志片段放入相应 frequency 规则的 rate 内。</p>
<pre>plan.policy.thresholds
{{"node_disk_write_time_seconds_total": {{"op":"gt","limit":0.025,"consecutive":1}}}}

log_scan.sources[].rules[].rate
{{"unit":"per_request","min_requests":100,"min_count":5,
 "factor":3,"min_delta":0.03,"min_peers":2,"min_history":3}}</pre>
<p>源码核对入口为 modules/cluster_inspection/src 下的 inspection_catalog.py、catalog_checks.py、rule_library.py、rules.py、baseline.py、policy.py、metric_audit.py 和 log_scan.py。表格由 lab/rule_appendix.py 生成。以上外部链接仅供溯源，离线可读全部判据。</p>
</section>
{END}'''.replace("值班人员","运维负责人").replace("；","，")


def refresh():
    text = OUTPUT.read_text()
    left, right = text.index(START), text.index(END) + len(END)
    OUTPUT.write_text(text[:left]+render()+text[right:])


if __name__ == "__main__":
    refresh()
