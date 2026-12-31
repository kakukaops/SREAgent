"""Generate the offline algorithm handbook; validate each listed source symbol with AST."""
import ast
from collections import Counter, defaultdict
from functools import lru_cache
from html import escape as esc
from pathlib import Path

from . import detection_figures
from . import rule_appendix as appendix, rule_research
from ..src import baseline, batch, events, catalog_checks as checks, log_library, log_scan, policy
from ..src import references, related_checks, rule_library as lib, rules, service, vendor_rules
from ..src.domains.registry import DOMAINS, SWITCH, Router
from ..src.domains import host, kubernetes, npu, roce, storage, training
from ..src.inspection_catalog import catalog

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/detection-algorithms.html"
ROUTER = Router({"plan": {}})
TITLES = {k: v.title for k,v in DOMAINS.items()}
TITLES["fabric"] = "交换设备共用"
OP = {"gt": "大于", "ge": "大于等于", "lt": "小于", "le": "小于等于", "ne": "不等于"}
WINDOW = {"high", "low", "both", "rate_high", "rate_both", "ratio_high", "cpu"}
DIRECTION = {"high":"向上", "low":"向下", "both":"向上或向下", "cpu":"idle 向下、iowait 或 steal 向上"}


@lru_cache(None)
def symbols(path):
    result = {}
    for node in ast.parse((ROOT / "src" / path).read_text()).body:
        if isinstance(node, ast.FunctionDef):
            result[node.name] = node.lineno
        elif isinstance(node, ast.ClassDef):
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef):
                    result[node.name+"."+fn.name] = fn.lineno
        elif isinstance(node, ast.Assign):
            for var in node.targets:
                if isinstance(var, ast.Name):
                    result[var.id] = node.lineno
    return result


def code(*refs):
    grouped = defaultdict(list)
    for ref in dict.fromkeys(refs):
        file, name = ref.split(":", 1)
        path = file+".py"
        line = symbols(path)[name]
        grouped[path].append(f'<span>{esc(name)}{"" if name.isupper() else "()"} <i>L{line}</i></span>')
    return "".join(f'<div class="src"><a href="../src/{path}">{path}</a>{"".join(names)}</div>'
                   for path,names in grouped.items())


def label(title, key, scope):
    return f'<b>{esc(title)}</b><code>{esc(key)}</code><small>{esc(scope)}</small>'


def para(tag, text):
    return f'<p><b>{esc(tag)}</b>　{esc(text)}</p>'


def row(kind, key, category, title, method, body, refs):
    return (f'<tr id="entry-{kind}-{esc(key).replace(" ","-")}" data-kind="{kind}" data-key="{esc(key)}" data-group="{category}" data-mode="{method}">'
            f'<td>{title}<em>{method}</em></td><td>{body}</td><td>{code(*refs)}</td></tr>\n')


def table(title, rows, key, first="指标名称与标准字段"):
    return (f'<section class="list" id="{key}"><h3>{esc(title)} <small>{len(rows)} 项</small></h3>'
            f'<table><thead><tr><th>{first}</th><th>异常检测方法与适用条件</th><th>代码文件 · 函数或方法</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table></section>\n')


def direction(mode):
    return DIRECTION["cpu" if mode=="cpu" else mode.split("_")[-1]]


def transform(n, mode):
    if mode=="cpu":
        return "相邻 CPU 累计秒增量除以实际间隔秒数。仅接受 idle、iowait、steal，单核占比不得超过 1"
    if mode.startswith("rate_"):
        return "用相邻两点的增量除以实际间隔秒数，得到每秒速率"
    if mode=="ratio_high":
        return "每段增量除以同对象 "+rules.RATIOS[n][0]+" 的同期增量。逐点对时，每段分母必须为正"
    return "使用每个采样点的原值"


def state_method(n, mode):
    if mode=="condition":
        condition = ("按 condition 和 status 筛选 Ready=false，或 MemoryPressure、DiskPressure、PIDPressure、NetworkUnavailable 为 true"
                     if n=="kube_node_status_condition" else "只看 condition=false 的序列")
        return condition+"。窗口任一段连续 3 点为 1 才提示，其他标签组合未决。"
    if mode=="waiting":
        return "仅检查以下等待原因的序列，任一点为 1 提示候选。其他原因未分类，保留未决。"+"、".join(sorted(checks.WAIT_REASONS))+"。"
    return {
        "fall":"至少两点，寻找相邻的 1 → 0。若一直为 0 且没看到下降，需核实预期状态，不能直接判为本窗发生掉线。",
        "rise":"至少两点，寻找相邻的 0 → 1。若一直为 1 且没看到上升，需补充预期状态。",
        "decrease":"至少两点。任一相邻差值小于零就提示，保留最后一次下降区间。持续偏低但不再下降不会命中此规则。",
        "positive":"窗口任一点大于 0 即提示，记录最后一次正值。未知健康与明确不健康应分别解释。",
        "zero":"在有效的二值序列中寻找 0，保留最后一次出现的时刻。"+("表示抓取失败，不能据此判设备故障。" if n=="up" else "末点恢复不抹去窗内信号。"),
        "one":"在有效的二值序列中寻找 1，保留最后一次出现的时刻。",
        "increase":"至少两点且全窗不回退。任一相邻增量大于 0 即提示，记录最后一次增加的区间和增量。计数器回退时未决。",
        "progress":"折叠相同完成时间，取最近至多 100 个正推进间隔。至少 5 个，窗口末距最近完成的时长超过两倍中位间隔与稳健统计上界的较大者，才提示进度延迟。历史不足、时间回退、未来时间或采集断档均未决，不能据此判 Hang。",
        "derived":"仅用于模拟。接受 1 和 3，出现 3 表示上游回放已有异常；只有 1 时未标异常。含 0 或其他值时未决，不重复计票。",
    }[mode]


def configured(n):
    if n in policy.BINARY:
        return "指定期望值 0 或 1，末尾连续 N 点均不同于期望值时命中。"
    if n in rules.RATIOS:
        return "改用全窗分子增量除以 "+rules.RATIOS[n][0]+" 的全窗增量，比较一次现场限值。"
    if n in rules.THROUGHPUT:
        return "全窗字节增量除以首末间隔秒数，按 B/s 与限值比较一次。"
    if n in policy.DELTAS | policy.HOST_DELTAS | policy.COUNTS:
        return "比较全窗首尾增量一次，限值须匹配查询时长。"
    return "末尾连续 N 个有效采样值均满足登记的比较条件才提示。"


def metric_row(m,guard):
    n=m.name
    key=rule_research.metric_key(n)
    group="fabric" if m.scope in SWITCH else ROUTER.metric(n,{}).key
    title=lib.NPU_TITLES.get(key,m.title.split(" · ")[-1])
    if key.startswith("roce_"):
        title="RoCE "+title+("报文总数" if key in ("roce_tx_total","roce_rx_total") else "")
    title=label(title,n,f"{m.scope} · {m.source} · {m.status}")
    refs=[]
    body=""
    if n in rules.REQUIRED:
        refs+=["rules:evaluate","rules:_inspect"]
    if n in rules.RATIOS:
        refs.append("rules:_ratio")
    if n in checks.CHECKS:
        mode=checks.CHECKS[n].method
        refs+=["catalog_checks:apply","catalog_checks:evaluate"]
        if n==checks.STEP_DURATION:
            method="窗内统计"
            refs+=["catalog_checks:step_window","../../common/step_timing:StepHistory.observe","../../common/step_timing:boundaries"]
            body+=para("动态比较","同一作业先取 20 个观测作参考。若同时采集完成时间，则按采样时刻对齐，重复的完成时间只计一次，耗时冲突时未决。用中位数加上 10% 中位数与 3 倍稳健标准差中较大的值作为上界。复核尖峰、持续、间歇及渐进漂移。缺可信步号时只提供窗口候选。")
            body+='<a href="step-baseline.html">查看四种模式和证据限制</a>'
        elif mode in WINDOW:
            method="窗内统计"
            if n in checks.AVAILABLE:
                body+=para("先查耗尽","末值为 0 立即列为容量耗尽候选，不要求已积累 20 个参考点。")
            body+=para("窗内统计",transform(n,mode)+"。取前 20 个有效值确定边界，检测方向为 "+direction(mode)+
                       "。随后连续 3 点越过同侧边界才提示。至少需 "+("24" if mode.startswith(("rate_","ratio_")) or mode=="cpu" else "23")+" 个原始点。")
            refs.append("catalog_checks:shift")
        else:
            method="辅助证据" if mode=="derived" else "状态或变化"
            body+=para("默认检查",state_method(n,mode))
        if n==checks.LAST_STEP:
            refs.append("../../common/step_timing:progress_limit")
        if n in policy.SUPPORTED:
            body+=para("可选阈值",configured(n))
        if n in checks.INDEXED:
            body+=para("编号","按库存的 "+checks.INDEXED[n]+" 替换 X，逐编号计算，不能跨编号拼接。")
            refs.append("batch:read_metrics")
        if n in rules.OPTICAL:
            body+=para("前提","同一模块在每个对应时刻均须在位，缺少在位证据或未对齐时未决。")
        if n==rules.TX_PACKETS:
            body+=para("例外","和 RoCE 重传计数同批时，默认窗内检查跳过此项，优先作为重传分母。")
        if n==checks.FREQUENCY:
            body+=para("活跃性","窗内检查要求频率为正、负载可比。有同批利用率时要求每点同刻且在 1%～100% 内；固定频率策略需活跃登记。另见下方 FD-NPU-01。")
            refs+=["vendor_rules:attach","vendor_rules:frequency"]
        if n in checks.PERCENT:
            body+=para("范围","百分数有效范围 0～100。")
        if n in checks.RATIOS:
            body+=para("范围","该字段用 0～1 的比例，不能直接按 0～100 输入。")
    else:
        method, description=appendix.default_method(m)
        body+=para("默认检查",description)
        if n==batch.ERROR_CODE:
            refs+=["batch:read_metrics","events:EventIndex.add_codes","events:EventIndex.finish"]
        if n in policy.BUILTIN:
            spec=policy.BUILTIN[n]
            body+=para("内置条件",OP[spec["op"]]+str(spec["limit"])+("%" if n==rules.HBM_USED else "")+
                       "。仅在具备 max_gap_ms 且无更高优先级策略时自动装配，可用经核准的现场值替换。")
    if n in rules.HEALTH:
        refs.insert(0,"batch:parse_metric")
    if n in policy.SUPPORTED:
        refs+=["policy:resolve","policy:threshold"]
    mode=references.method(n)
    if mode:
        detail=("沿用本行统计口径" if n in checks.CHECKS else transform(n,mode))+"。"
        detail+=("登记时选定偏高或偏低一个方向" if mode.endswith("both") else "检测方向为 "+direction(mode))
        body+=para("可选双基线",detail+"。最近 3 点须同时越过自身历史和同类对象两条边界。")
        refs+=["references:References.records","baseline:compare"]
        if n in references.COMPANIONS:
            refs+=["references:inputs","references:values","references:history"]
            body+=para("自动回查准入", "目标、同伴和历史三点窗均须有同一 Die 同刻的 AI Core 利用率，每点在 1%～100% 范围内。" if n==checks.FREQUENCY else
                       "同时登记最近完成时间，按采样时刻对齐。窗内三个完成时刻须严格递增，历史窗口不可复用同一完成记录。缺失时保留未决。")
    if n in baseline.DIRECTION:
        body+=para("预填历史","也支持预填三点历史，方向"+direction(baseline.DIRECTION[n])+"。与自动历史方式二选一。")
        refs.append("baseline:Comparison.records")
    if n in (rules.CHIP,rules.NETWORK,rules.ECC_DOUBLE):
        refs.append("rules:_correlate")
    if n == batch.ERROR_CODE:
        body+=para("留存","按同一节点、Die、毫秒和码值合并。每个对象每个字段保留最后 64 条样本，超出部分记录省略数。")
    if n in checks.DERIVED:
        body+=para("适用性","不用于现场原始字段判定。")
    elif m.status in ("仅模拟","需现场映射"):
        body+=para("适用性","现场须映射到已核实的等义字段。")
    if n==checks.FREQUENCY:
        body+=para("厂商配置","显式启用时，四项同刻输入完整，活跃且频率连续至少 4 点低于额定值才列候选。同段峰温达到 105 ℃ 附加高温标记。未登记额定值时工具回退到 1,000 MHz，不能当作通用规格。")
    if guard:
        body+=para("现场复核",guard.rstrip("。").replace("；","，")+"。")
    refs.append("metric_audit:decide")
    return group,row("metric",n,group,title,method,body,refs)


def registered_logs():
    entries={}
    for name in ("log-incident","joint-incident","a3-log-incident","extended-logs"):
        for item,*_ in service.registry(ROOT/"examples"/(name+".json"),"training").values():
            for source in item["log_scan"]["sources"]:
                for rule in source["rules"]:
                    entry=source["name"],source["scope"],rule
                    if entries.setdefault(rule["id"],entry)!=entry:
                        raise ValueError("different definitions: "+rule["id"])
    return entries


def log_rows():
    notes=dict(appendix.LOG_NOTES)
    for name,title in zip(log_library.RETRIES,("网络重试","存储读重试","HCCL 重试","取数重试"),strict=True):
        notes[name]=title,"核对请求计数范围、负载、重试策略和采样比例。"
    for _,cid,_,title,note,_ in log_library.SWITCH_CODES:
        notes["switch.active-"+cid]=title,note
    entries=registered_logs()
    if entries.keys()!=notes.keys():
        raise ValueError("log dictionary or registration drift")
    for name,(source,scope,rule) in entries.items():
        group="fabric" if scope in ("switch","port") else ROUTER.log(source,name,scope,"").key
        title,note=notes[name]
        scope_text={"node":"节点","pod":"作业 Pod","port":"交换端口","switch":"交换机"}[scope]
        refs=["log_scan:query","log_scan:parse","log_scan:_judge","log_scan:evaluate"]
        terms=["正文短语匹配「"+v+"」" if k=="message" else k+"="+str(v) for k,v in rule["match"].items()]
        body=para("全部满足"," 且 ".join(terms)+"。")
        rate=rule.get("rate")
        if rate:
            method="频率比较"
            den=("按请求数计算，分母至少 "+str(rate.get("min_requests",1))+" 次" if rate["unit"]=="per_request" else "按实际分钟数计算")
            body+=para("统计判定",f'{den}。去重后至少 {rate["min_count"]} 次。有效历史窗至少 {rate["min_history"]} 个，其他同类对象至少 {rate["min_peers"]} 个。分别以两组中位数 B 为基准，当前频率同时达到各自的 max({rate["factor"]} × B, B + {rate["min_delta"]}) 才列候选。')
            refs+=["log_scan:_groups","baseline:median_without"]
        elif rule["mode"]=="recovery":
            method="恢复记录"
            body+=para("结果","去重后至少一次记恢复，不新增故障；保留同窗内原断链记录。")
        else:
            method="规则命中"
            body+=para("结果","排除计划内和恢复动作，去重后至少 1 次记直接日志信号。无有效命中且检查完整才记零。")
        if name=="storage-timeout":
            body+=para("组合复核","C08 通过 request-timeout 模板匹配同机读慢，要求日志首发或末发时刻落入异常区间。")
        if "code" in rule["match"]:
            body+=para("版本","按字符串精确匹配并保留前导零。lab-v1 仅用于合成回放。")
        if source in log_library.FAMILIES or name in log_library.RETRIES:
            refs.insert(0,"log_library:expand")
        body+=para("复核",note.replace("值班人员","运维负责人"))
        yield group,row("log",name,group,label(title,name,source+" · "+scope_text),method,body,refs)


def pair_rows():
    owners={pair: (key,"domains/"+key+"/__init__:CHECKS") for key,mod in
            (("training",training),("npu",npu),("roce",roce),("host",host),("storage",storage),
             ("kubernetes",kubernetes)) for pair in mod.CHECKS}
    owners.update({pair:("fabric","related_checks:PORT_CHECKS") for pair in related_checks.PORT_CHECKS})
    logs=registered_logs()
    aliases={r["match"].get("template",key):key for key,(_,_,r) in logs.items()}
    names={"high":"偏高","low":"偏低","event":"出现增量事件","log":"日志命中"}
    for i,pair in enumerate(related_checks.PAIRS,1):
        dims,a,da,b,db,text=pair
        group,definition=owners[pair]
        if a not in batch.METRICS or b not in (aliases.keys() | logs.keys() if db=="log" else batch.METRICS):
            raise ValueError(pair)
        title=label(f"C{i:02} · {TITLES[group]}",a,"关联键　"+" + ".join(dims))
        bname=b if db!="log" or aliases.get(b,b)==b else f"{aliases[b]}（模板 {b}）"
        desc=para("同时满足",f"第一项{names[da]}，且 {bname} {names[db]}。关联键必须全部相同，两侧证据时间相交。")
        if db=="log":
            desc+=para("对时","采用这条日志的首发或末发时刻判断交集。两者之间没有采样的时段不能推定一直有事件。")
        if db=="log" and b not in aliases:
            actual=logs[b][2]["match"]["template"]
            desc+='<p class="issue">'+esc(f"当前登记未接通。日志 ID 为 {b}，但联合判定转交的模板是 {actual}，与组合键不一致。单项仍可命中，本组合不会自动附加。")+'</p>'
        desc+=para("复核含义",text+"。只增强复核理由，不重复计算异常。")
        refs=[definition,"related_checks:direction","related_checks:Related.add",
              "related_checks:Related.annotate","joint:combine"]
        yield row("pair",f"C{i:02}",group,title,"指标与日志" if db=="log" else "指标与指标",desc,refs)


def extra_rows():
    def item(key,group,title,fields,explain,refs):
        return row("other",key,group,label(key+" · "+title,fields,TITLES[group]),"组合判定",
                   esc(explain),refs.split())
    for i,(metric,(other,_)) in enumerate(rules.RATIOS.items(),1):
        text={
            rules.RETRIES:"同一网口的重传包增量除以发送包增量，表示每个发送包对应的重传次数，不强行将结果截到 100%。",
            rules.CFS:"同容器的限流周期增量除以调度周期增量。任一相邻段分子增量大于分母增量时未决。全窗比例达到 1 才触发内置候选。",
            rules.READ_TIME:"同盘累计读时间增量除以读完成数增量，结果为秒/次。",
            lib.WRITE_TIME:"同盘累计写时间增量除以写完成数增量，结果为秒/次。",
        }[metric]
        text+="阈值路径比较全窗比值，时间戳逐点相同、计数不回退、总分母增量大于 0。统计路径使用相邻段比值，要求每段分母增量均大于 0。"
        yield item("R"+str(i),ROUTER.metric(metric,{}).key,"配对比值",metric+" ÷ "+other,text,
                   "rules:_inspect rules:_ratio policy:threshold catalog_checks:evaluate metric_audit:decide")
    yield item("R5","npu","HBM 容量",rules.HBM_USED+" ÷ "+rules.HBM_TOTAL,
               "同一 Die 在末尾 N 个对应时刻逐点计算已用量占总量的百分比。总量必须为正且在这些点保持不变，已用量不能大于总量。内置策略要求末点达到 100%；超出物理范围记未决。",
               "policy:resolve policy:threshold")
    yield item("R6","npu","活跃低频与高温"," + ".join(vendor_rules.INPUTS),
               "显式启用 FD-NPU-01 后，按同一 Die 对齐频率、芯片温度、AI Core 利用率、功耗。完整有效，频率为正且严格低于已核实的额定 MHz，利用率取整数后大于 0，连续至少 4 点才列低频候选。间隔超限、空闲或频率恢复会打断连续段。合格段峰温 ≥105 ℃ 时标低频伴高温，优先保留高温段。功耗须有值且非负，未设置功耗触发线。未填额定值时工具回退到 1,000 MHz，不能解释为所有 A3 卡的额定频率。",
               "vendor_rules:validate vendor_rules:attach vendor_rules:frequency metric_audit:decide")
    yield item("R7","roce","卡侧光模块在位",rules.PRESENT+" + "+" / ".join(sorted(rules.OPTICAL)),
               "卡侧光模块温度、电压依赖相同对象的在位序列。时间戳一一对应且所有参与计算的在位值均为 1 才评估；未在位时保留未决。该依赖不自动扩展到其他光模块或交换机的全部监控字段。",
               "catalog_checks:evaluate policy:threshold references:inputs")
    yield item("E1","npu","芯片和网络健康同刻异常",rules.CHIP+" + "+rules.NETWORK,
               "两项都已命中直接信号时，对完全相同的标签集求两个健康值为 0 的时间交集。保留最近同刻点，附加到芯片信号；仅同窗、不同刻不成立。",
               "rules:evaluate rules:_correlate")
    yield item("E2","npu","芯片健康与 ECC",rules.CHIP+" + "+rules.ECC_DOUBLE,
               "同一 Die 的双比特 ECC 累计计数发生正增量，且增量区间结束时芯片健康为 0，保留最近匹配区间及增量。不能把单比特错误或相邻时间点等同于该条件。",
               "rules:evaluate rules:_correlate")
    yield item("E3","npu","同机事件与板卡去重","node_uid + timestamp_ms + 有效物理映射",
               "健康异常按采样点、错误计数按正增量区间保留标记，每对象每指标最多保留最近 64 个，记录省略量。同主机同结束毫秒归一事件，分别按 vdie_id 和有物理绑定的 NPU 去重。多个 Die 不必然等于多张物理卡。作业分配按观测区间核实，跨分配段时不强行归属。",
               "events:marks events:collect events:EventIndex.finish workload:Allocation.resolve")
    yield item("E4","roce","共同接入与共享网络证据"," / ".join(sorted(events.NETWORK_SIGNALS))+" + "+rules.SWITCH_COUNTER,
               "网络健康异常或接收错误、发送错误、FCS 计数增长，先用有效直连映射定位交换机和端口。相同结束时刻至少两台主机指向同交换机才形成共同接入。升级为共享证据还要求已约束采样间隔、端口丢弃正增量与网络信号的查询完整、映射有效、计数区间对齐，且至少两台主机有相同起点的端口旁证。未达到时只留共同接入，不能确认上联根因。",
               "events:bindings events:valid events:EventIndex.add events:EventIndex.finish")
    yield item("E5","storage","共享存储窗口",rules.READ_TIME+" + 存储后端绑定",
               "只统计已按阈值命中的读时延候选。同一主机和设备先查登记的后端，同后端、起止毫秒均相同且至少两台不同主机时记录一个共享存储窗口。单机多盘、仅写慢或只有时间部分重合不满足此条件。",
               "policy:validate policy:Index.add policy:Index.summary")
    yield item("E6","collection","告警关联与去重","来源 + 规则 ID + 对象标签 + 时间 + 作业关系",
               "先合并活动和历史告警。完整扫描且已有规则映射时，核对事件时间是否相交、标签是否覆盖原对象，标记 matched、unmatched 或 unknown。告警与事实对象、关系相同且非未知才合并。已查未匹配的日志和指标只有在共享规则键、对象标签完全相同、归属一致、日志首发或末发落入指标区间且候选唯一时才合并。若告警只落在首末两条日志之间而没有覆盖任一端点，匹配关系保留未知。告警缺失不删除单独命中。",
               "alerts:normalize alerts:scan metric_audit:AlertIndex.match joint:_attach joint:combine")
    yield item("E7","collection","事件时间对齐与引用去重","事件来源 ID + 微秒时间 + 对象 + 属性",
               "设备事件与模式扫描分开处理。按对象、微秒时间、原始标识及属性分组。同一引用只有在作业身份和事件唯一对应时附着，来源冲突、同口同刻相反动作均保留。与硬件事件的时间差不超过声明的时钟误差；无误差界时要求同刻。细化至物理卡或端口还需对象及库存版本都吻合且时间差为零。",
               "batch:parse_logs log_evidence:LogEvidence.add log_evidence:LogEvidence.finish log_evidence:LogEvidence.lookup")
    yield item("E8","training","事故时作业归属","attempt_id + node_uid + pod_uid / vdie_id",
               "先比作业身份，再检查完整证据区间是否落在有效成员分段内。已分配设备、目标 Pod、作业所在主机旁证、其他作业、共享资源和未知归属分别报告。分配设备无信号不能否定主机绑定。没有训练耗时与依赖证据时保留影响未确认。",
               "joint:Membership.enrich joint:Membership.resolve joint:combine workload:Allocation.resolve")


def principles():
    examples=[
        ("A1","先核验输入","同一集群、同一时间窗内，按实际标签区分主机、Die、端口、盘、容器或作业尝试。按登记的健康极性、单位和别名归一。窗内算法需有 max_gap_ms 限制，时间戳严格递增、相邻间隔和末点到窗末的距离不超过该值。与独立库存对账；只有计划时仅能说明计划内覆盖。缺标签、映射不明、缺数、超时、截断或跳过均不能解释成健康。",
         "batch:validate_group batch:parse_metric coverage_check:check_coverage inventory:preview"),
        ("A2","直接信号与增量","健康位只接受 0 或 1。计数器至少两点，时间严格递增，禁止跨重置求差。整数计数须非负且小于 2⁵³。错误计数全窗净增量为正时，另记最后一次上升的区间及增量。直接信号的判定早于普通末点新鲜度检查，保留窗口内发生过的事件，不表示当前仍异常。",
         "rules:evaluate rules:_inspect events:marks metric_audit:decide"),
        ("A3","内置与现场阈值","有 max_gap_ms 时才自动装配内置阈值。相同指标取计划显式值、现场共享值、内置默认值中优先级最高的一项。gt、ge、lt、le、ne 依次对应大于、大于等于、小于、小于等于、不等于。瞬时值按末尾连续 N 点全部满足判定，N 在 1 至 100。计数、速率和比值每窗比较一次。未配置现场阈值时不猜测具体门限。",
         "policy:resolve policy:validate policy:threshold"),
        ("A4","窗内变化","对原始值、相邻增量速率或相邻增量比建立序列。以最早 20 个值的中位数 M 为中心，MAD 为它们与 M 的绝对偏差的中位数，宽度 W 为 3 × MAD ÷ 0.6745。上界取前 20 个值的最大值与 M＋W 中较大者，下界取最小值与 M－W 中较小者。冻结边界，后续至少 3 个连续点严格越过同侧边界才提示，近似相等不算。回到带内或切换方向会中断计数。保留最近一次合格区间。原值至少 23 点，速率和比值至少 24 个原始点。",
         "catalog_checks:apply catalog_checks:evaluate catalog_checks:shift"),
        ("A5","历史纵比与同类横比","需另行登记，不能把首段数据当作已核实的健康历史。至少 20 个有效历史三点窗和 5 个排除自身的其他有效代表对象。三个时刻分别计算中位数和 MAD，每个时刻的半宽取 minimum_change 与 3 × MAD ÷ 0.6745 中较大者。最近 3 点各自都要严格越过对应方向的边界。按上下界直接比较，相对容差 10⁻¹² 内视为相等。历史及同类都持续偏离才是 dual 候选。只通过一侧为 history_only 或 peer_only，样本不足为 unknown。",
         "baseline:bands baseline:PeerPool.bounds baseline:sustained baseline:compare"),
        ("A6","两种基线输入","预填方式按硬件型号、固件、角色、阶段、负载和策略匹配，要求活跃、同一绑定且历史明确健康。自动方式按核准分组回查；每个代表对象在组内只出现一次，排除自身。原值 3 点，速率或比值用 4 个原始点换算成 3 个值。时间容差小于半个周期，重复落槽、跨排除区间和不完整历史窗不采用。双向指标在自动比较中须指定一个方向。自动比较对单个对象的历史区间最多回查一小时，每窗按 3 或 4 个点分槽，最多 128 窗。",
         "baseline:Comparison.collect baseline:Comparison.history references:References.extract references:values references:history"),
        ("A7","决定最终台账","无读数先标未判定，查询不完整标未决。有效直接信号优先。其余先查陈旧和断档，再依次检查厂商候选、双基线双侧候选、阈值候选、自动比较并行的窗内候选，随后处理输入不足和普通窗内规则。已有阈值、已挂载厂商判定或预填基线时，不保证还执行默认窗内检查。单侧偏离不自动算故障，也不抹去独立成立的其他证据。",
         "batch:read_metrics metric_audit:decide metric_audit:decisions metric_audit:save"),
        ("A8","日志匹配与去重","按集群、来源、时间、对象、角色、阶段、负载与采样策略过滤；Pod 还核对命名空间、Job、尝试与有效分配。正文用 match_phrase，其余字段按 term 匹配。只统计 kind=log 且 expected=false 的记录。非恢复规则排除 up、recovery、recovered、cleared、resolved。三段窗口均需心跳；维护标记不完整、ES 分片失败、聚合截断、原始 ID 缺失或冲突均记未决。同一规则和目标按 origin_id 去重，最多 128 个聚合桶，溢出不按现有条数判定。",
         "log_scan:query log_scan:_read log_scan:bound_pods log_scan:parse"),
        ("A9","日志频率双侧判断","按请求的频率为去重次数除以当窗请求数，按分钟则除以实际分钟数。自身历史取有效历史频率的中位数。同类先按角色、阶段、负载、采样分组，每个 UID 取中位数，再排除自身求其他 UID 的中位数。历史或同类数量不足，先判未决；数量充足才检查零次、最低次数和两侧门限。仅一侧达到记单侧偏高，两侧均达到才列候选，相等可命中。下表数字来自已登记样例，客户可另行配置。",
         "log_scan:parse log_scan:_groups log_scan:_judge baseline:median_without"),
    ]
    return [row("principle",i,"common",f"<b>{i} · {name}</b>"+f'<br><a href="#demo-{i}">查看图解 ↑</a>',"通用算法",esc(text),refs.split())
            for i,name,text,refs in examples]


def offline():
    rows=[]
    for (profile,direction_,unit),bounds in vendor_rules.OPTICS.items():
        la,lw,hw,ha=bounds
        info=f"先判告警，读数低于 {la} 或高于 {ha}。"
        if lw is not None:
            info+=f"未告警且低于 {lw} 时低预警。"
        if hw is not None:
            info+=f"未告警且高于 {hw} 时高预警。"
        if lw is None and hw is None:
            info+="未配置预警带。"
        name=f"{profile} · {direction_.upper()} · {unit}"
        rows.append(row("offline",name,"fabric",label("光功率 "+name,"FD-OPT-01","模块在位，核对方向、Lane 及单位"),"离线复核",
                        esc(info),["vendor_rules:network_check","vendor_rules:OPTICS"]))
    for key,title,text in (
        ("FD-BER-01","端口实测误码率","输入须为 0～1 的实测比率。诊断模式严格大于 5×10⁻⁶ 提示。默认巡查模式从高到低优先取首个达到的等级，≥2×10⁻⁴ 为 operations_error，≥5×10⁻⁵ 为 operations_warning，≥5×10⁻⁶ 为 delivery_error。不能用 CRC 计数直接替代 BER。"),
        ("FD-LINK-01","HCCN 断链历史","只接收完整的单端口 DOWN 历史，同 ID 同时间去重，同 ID 时间冲突拒绝。按时间排序，滑动不超过 24 小时的闭区间，取其中最多次数。至少 5 次为异常，3～4 次为亚健康，少于 3 次未命中。")):
        rows.append(row("offline",key,"fabric",label(title,key,"需核实对象、端口和数据来源"),"离线复核",esc(text),["vendor_rules:network_check"]))
    return rows


STYLE = """
*{box-sizing:border-box}
:root{--ink:#17334a;--accent:#00695e;--line:#d3e1e5;--bar:75px}
body{margin:0;background:#f4f7f8;color:var(--ink);font:16px/1.72 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
main,header>div,nav,footer,.controls{max-width:1360px;margin:auto;padding:20px clamp(12px,3.5vw,55px)}
header{background:#102e43;color:white;border-top:5px solid #57cfb7}
header>div{padding-block:32px}
h1,h2,h3{line-height:1.38;margin:10px 0}
h1{font-size:clamp(27px,4vw,40px)}h2{font-size:26px}h3{font-size:20px}
header p{max-width:78ch;color:#d5e8f1}
a{color:var(--accent);text-underline-offset:4px}
small{font-size:14px;color:#536d7f}
header small{color:#a0e5d7;letter-spacing:1px}
.cards,nav,.controls,.links{display:flex;flex-wrap:wrap;gap:10px 22px;align-items:center}
.cards div{padding:8px 18px;border-left:3px solid #69d6c3;background:#ffffff0c}
.cards strong{font-size:25px;color:#9eeedb;margin-right:8px}
nav{font-weight:650;padding-block:14px}
#toolbar{position:sticky;top:0;background:#fff;border-block:1px solid var(--line);z-index:4}
.controls{gap:8px;padding-block:12px}
button,input,select{font:inherit;color:inherit;background:white;border:1px solid #98b0ba;border-radius:6px;min-width:0;max-width:100%;padding:6px 10px}
input{flex:1 1 240px}button{background:var(--accent);color:white;cursor:pointer}
output{font-variant-numeric:tabular-nums;font-weight:650}
[hidden]{display:none!important}
section,article,tr{scroll-margin-top:calc(var(--bar) + 14px)}
article{margin:28px 0}
section{background:white;border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:20px}
.list{padding:0}
.list h3{margin:0;padding:15px 18px}
.list h3 small{margin-left:8px}
table{border-collapse:separate;border-spacing:0;width:100%;table-layout:fixed}
th,td{text-align:left;vertical-align:top;padding:14px 16px;border-top:1px solid var(--line)}
th{background:#e3eef0;position:sticky;top:var(--bar);z-index:1;font-size:14px}
th:first-child{width:27%}th:last-child{width:26%}
tr:nth-child(even){background:#f9fbfc}tbody tr:hover{background:#f0faf7}
td{font-size:15px}td p{margin:0 0 7px}td p:last-child{margin:0}td p b{color:var(--accent)}
td small,td code,.src span,.src a{display:block}
code,.src{font:13px/1.55 ui-monospace,Consolas,monospace}td code{color:#234b83;margin:7px 0}
.src{margin-bottom:6px}.src a{font-weight:700}.src span{color:#29445a}.src i{font-style:normal;color:#5f7281;font-size:12px}
em{font-style:normal;color:#006151;background:#ddf3ee;display:inline-block;border-radius:4px;padding:2px 7px;margin-top:6px;font-size:13px}
aside,.issue{background:#fff2d9;border-left:4px solid #ca791d;color:#73400f;padding:12px 16px;margin:14px 0}
.links a{font-size:15px}.links{margin:14px 0}
footer{border-top:1px solid var(--line);font-size:14px}
@media(max-width:800px){#toolbar{position:static}.controls input{flex-basis:100%}.controls select{flex:1 1 40%}body{--bar:0px}
table,tbody,tr,td{display:block}thead{position:absolute;clip-path:inset(50%);height:1px;width:1px;overflow:hidden}
td{border:0;padding:7px 14px}tr{border-top:1px solid var(--line);padding-block:10px}td:last-child:before{content:"源码位置";font-weight:bold}.src{display:inline-block;width:49%;vertical-align:top}}
@media print{body{background:white;font-size:11pt}header,header small,header p,.cards strong{background:white;color:#17334a}
#toolbar,nav,.links,footer{display:none}main,header>div,section{padding:0}th{position:static}
td,th{padding:6px;font-size:9pt}code,.src,.src i,small{font-size:8pt}tr{break-inside:avoid}h2,h3{break-after:avoid}a{text-decoration:none}}
"""
SCRIPT = """
const $=id=>document.getElementById(id);
const fields=['kind','group','mode'];
const rows=[...document.querySelectorAll('tr[data-kind]')];
const text=rows.map(r=>(r.innerText+' '+r.dataset.key+' '+r.closest('section').querySelector('h3').textContent).toLowerCase());
const sections=[...document.querySelectorAll('.list')];
function filter(){
 const q=$('search').value.trim().toLowerCase().split(/\\s+/);
 let count=0;
 rows.forEach((r,i)=>{
   r.hidden=fields.some(k=>$(k).value && r.dataset[k]!==$(k).value)||q.some(v=>!text[i].includes(v));
   if(!r.hidden) count++;
 });
 sections.forEach(s=>s.hidden=!s.querySelector('tbody tr:not([hidden])'));
 document.querySelectorAll('article').forEach(a=>a.hidden=!a.querySelector('.list:not([hidden])'));
 $('number').textContent=count+' / '+rows.length+' 行';
 $('empty').hidden=!!count;
 $('intro').hidden=count!==rows.length;
 document.querySelectorAll('.demo').forEach(fig=>{
   fig.hidden=$('entry-principle-'+fig.id.slice(5)).hidden;
   document.querySelector('.demoIndex a[href="#'+fig.id+'"]').hidden=fig.hidden;
 });
 $('illustrations').hidden=!document.querySelector('.demo:not([hidden])');
}
function reset(){fields.concat(['search']).forEach(k=>$(k).value='');filter()}
function returnToResults(){filter();if(innerWidth>800)$('results').scrollIntoView()}
$('search').addEventListener('input',returnToResults);
fields.forEach(k=>$(k).addEventListener('change',returnToResults));
$('clear').onclick=()=>{reset();$('results').scrollIntoView()};
document.querySelectorAll('a[href^="#"]').forEach(a=>a.addEventListener('click',reset));
$('toolbar').hidden=false;
function measure(){document.documentElement.style.setProperty('--bar',innerWidth>800?$('toolbar').offsetHeight+'px':'0px')}
measure();window.addEventListener('resize',measure);filter();
"""


def select(key, title, choices):
    return (f'<select id="{key}" aria-label="{title}"><option value="">{title}</option>'+
            ''.join(f'<option value="{k}">{v}</option>' for k,v in choices.items())+'</select>')


def render():
    metrics=defaultdict(list)
    logs=defaultdict(list)
    all_metrics=list(catalog())
    for m,_,(_,_,_,guard) in rule_research.checks():
        group,entry=metric_row(m,guard)
        metrics[group].append(entry)
    for group,entry in log_rows():
        logs[group].append(entry)
    pairs=list(pair_rows())
    if (len(pairs),len(all_metrics),sum(map(len,logs.values()))) != (13,162,33):
        raise ValueError("Refresh the handbook counts and per-method notes for the changed catalogue")
    if (checks.MIN_HISTORY,checks.TAIL,baseline.MIN_HISTORY,baseline.MIN_PEERS,log_scan.ORIGINS,
        vendor_rules.FALLBACK_MHZ,vendor_rules.HOT_C,vendor_rules.MIN_POINTS)!=(20,3,20,5,128,1000,105,4):
        raise ValueError("Algorithm constants changed; review the handbook before generating")

    extra=list(extra_rows())
    issue = ("C08 已定义，但当前示例日志模板与关联键不一致。" if any('class="issue"' in r for r in pairs) else "")
    statuses=Counter(appendix.default_method(m)[0] for m in all_metrics)
    log_modes=Counter(r["mode"] for _,_,r in registered_logs().values())
    am=sum(bool(references.method(m.name)) for m in all_metrics)
    if sum(map(len,metrics.values()))!=len(all_metrics) or len({m.name for m in all_metrics})!=len(all_metrics) or set(metrics)-TITLES.keys() or set(logs)-TITLES.keys():
        raise ValueError("missing or duplicate classification")

    def grouped(data,prefix,header):
        nav=''.join(f'<a href="#{prefix}-{k}">{v} {len(data[k])}</a>' for k,v in TITLES.items() if data[k])
        blocks=''.join(table(title,data[k],prefix+"-"+k,header) for k,title in TITLES.items() if data[k])
        return f'<div class="links">{nav}</div>'+blocks

    blocks=grouped(metrics,"m","指标名称与标准字段")
    log_blocks=grouped(logs,"l","日志名称、规则 ID 和来源")
    kinds={"metric":"单指标","log":"日志规则","pair":"交叉复核","other":"组合与归属","principle":"通用算法","offline":"离线工具"}
    methods=['直接信号','内置候选','状态或变化','窗内统计','辅助分母','事件证据','辅助证据','规则命中','恢复记录','频率比较','指标与日志','指标与指标','组合判定','通用算法','离线复核']
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>巡检引擎异常检测算法手册 · A3 集群</title><style>{STYLE}{detection_figures.STYLE}</style></head>
<body id="top"><header><div><small>昇腾集群 SREAgent　/　模块一　/　夜莺 v9.4.0　/　2026-12-31</small>
<h1>巡检引擎异常检测算法手册</h1>
<p><a href="a3-die-progress.html">A3 双 Die 增补判据</a>涵盖主备网口同步迁移、持续降宽、光方向与短窗口历史参考。基础规则表按通用登记计数，按需登记的演练规则另列。</p>
<p>按现场对象查找一个指标或日志，确认它怎样触发、哪些条件会使结果未决，以及到哪个函数复核。组合章节另列依赖、时间对齐与证据归属。</p>
<div class="cards"><div><strong>{len(all_metrics)}</strong>指标目录项</div><div><strong>{sum(log_modes.values())}</strong>日志规则</div><div><strong>{len(pairs)}</strong>交叉复核条件</div><div><strong>{len(extra)}</strong>派生、关联与归属方法</div></div>
</div></header>
<nav><a href="#principles">01 通用算法</a><a href="#illustrations">九个算法图解</a><a href="#metrics">02 指标</a><a href="#logs">03 日志</a><a href="#pairs">04 交叉复核</a><a href="#extra">05 组合与归属</a><a href="#offline">06 离线网络检查</a><a href="#sources">源码与适用范围</a></nav>
<div id="toolbar" hidden><div class="controls">
<input type="search" id="search" aria-label="检索" placeholder="名称、字段、函数或错误码，如 ECC、io-retry">
{select("kind","全部类型",kinds)}{select("group","全部领域",dict(TITLES,common="通用"))}
{select("mode","全部方法",dict(zip(methods,methods)))}
<button id="clear">清除筛选</button><output id="number" aria-live="polite"></output></div></div>
<main><section id="intro"><h2>如何阅读</h2>
<p><b>先看检测结果，再判断故障范围。</b> 直接信号说明规则已观察到事件或状态。候选需要结合负载、维护与同类设备复核。辅助分母、事件码、恢复记录不能单独认定故障。未决表示证据不足，不能计为正常。不同来源重复指向一个对象时保留证据并去重，不能直接相加。</p>
<p>分类沿用八领域运行时归属。RoCE 与灵衢共用的交换机字段单列，运行时通过资产身份分派。每行列出默认路径与可选路径，具体启用项由计划决定。共 {am} 项支持按登记回查历史和同类对象，含 {len(baseline.DIRECTION)} 项可选预填基线。日志来自四份示例计划去重后的规则并集。数量不代表某一客户已接入全部字段。</p>
<p><b>快速示例。</b> 同一块磁盘在 100 次读操作上累计增加了 5 秒，整窗平均为 50 毫秒/次。若现场登记严格大于 25 毫秒则命中阈值候选。仅凭两个端点无法执行窗内统计，还需至少 24 个对齐原始点。25 毫秒是算例假设，不能当作厂商限值。</p>
<p>源码路径均相对 <code>modules/cluster_inspection/src/</code>，文件名可点击。L 为生成时的定义行号，常量是规则定义位置，带括号的是执行函数。手册本身可单文件离线查看，打开源码需保留仓库目录。检索支持空格分隔的多个词；打印完整表格前请清除筛选。</p></section>
<p id="empty" hidden>没有符合条件的行，请清除筛选或改用标准字段名。</p>
<div id="results" style="scroll-margin-top:calc(var(--bar) + 10px)">
<article id="principles"><h2>01　共用判断流程</h2>
{detection_figures.render()}
{table("规则、基线与统计口径",principles(),"basics","算法环节")}
<section><h3>三个容易混淆的边界</h3>
<p><b>持续偏移。</b> 参考值中位数为 100、MAD 为 2、最大值为 105 时，上界约为 108.90。接下来 109、111、110 连续三点越界才命中。109、100、110 不命中。首段已异常且一直无变化的情况可能漏检。</p>
<p><b>频率比较。</b> 某日志去重后为 12 次，当窗请求 100 次，频率为 0.12。若自身历史中位数为 0.01，同类中位数为 0.02，使用 3 倍和最小增幅 0.03，两侧界限分别为 0.04、0.06，在其他准入条件满足时列为候选。</p>
<p><b>证据等级。</b> 单个健康位或日志命中不会证明训练作业受影响。先核对同一作业、尝试和时刻，再判断对象是主机、设备、应用还是共享资源。</p></section></article>
<article id="metrics"><h2>02　每个指标怎样检测</h2>
<p>{statuses['直接信号']} 项直接信号，{statuses['内置候选']} 项内置候选，{statuses['状态与变化']} 项状态或变化检查，{statuses['窗内变化']} 项窗内统计，另有 3 个辅助分母、1 个错误码目录项和 2 个回放辅助项。X 为按库存展开的编号；错误码主字段及 9 个后缀按同一算法归入一个目录项。字段名以系统归一化后的键为准。</p>
{blocks}</article>
<article id="logs"><h2>03　每条日志怎样检测</h2>
<p>{log_modes['signal']} 条直接信号规则，{log_modes['frequency']} 条频率比较规则，{log_modes['recovery']} 条恢复规则。每行的匹配条件与 A8 的数据完整性检查同时生效。规则编号、模板名和消息文本可能不同。只有显式登记的规则和版本才生效。</p>
{log_blocks}</article>
<article id="pairs"><h2>04　指标与日志的 13 组交叉复核</h2>
<p>两侧必须先有独立判据命中。高低指判定方向，事件指直接信号或可识别的计数增长。组合需要匹配全部关联键，排除归属未知或属于其他作业的记录。按时间排序，寻找相交区间或落在区间内的日志首末时刻。同一条件和对象找到一次重叠就停止，单个证据保留首条提示。cross_check_groups 统计带提示的证据组，不等于故障数或触发了多少条不同规则。</p>
<aside><b>实现核对。</b> {issue}C07 的 I/O 重试通过专用规则 ID 与 retry 动作进入关联。C11 使用 oom-kill 模板，对应日志规则 ID 为 oom。是否实际出现提示还取决于方向、同窗、对象键和 cross_checks 开关。</aside>
{table("同一对象上的交叉证据",pairs,"pair-list","组合与第一项输入")}</article>
<article id="extra"><h2>05　派生值、同卡关联与共享故障域</h2>
<p>R 系列说明多项输入如何形成一个判据。E 系列说明多个信号如何归并、关联或限定其适用范围。这里的计数是文档分类，不与交叉检查条数相加。</p>
{table("组合计算与证据归属",extra,"extra-list","方法与输入")}</article>
<article id="offline"><h2>06　专项网络工具的离线检查</h2>
<p>以下是 vendor_rules.network_check 的三类独立检查，使用已核实的 A3-FaultDiag-v26.2.0 输入。仅用于离线复核，不能据此声称常驻巡检已运行这些阈值。功率表按模块、方向与单位选取，严格越界才进入相应分支，mW 和 dBm 不混用。</p>
{table("光功率、BER 和断链",offline(),"offline-list","专项检查与输入")}</article>
</div>
<section id="sources"><h2>源码与适用范围</h2>
<p>本手册依据项目中的执行代码、指标目录、已展开的日志配置和领域规则生成。仅说明已实现判断方式，不证明客户现场字段齐全、阈值适用或根因成立。</p>
<p>共用入口　<a href="../src/inspection_catalog.py">inspection_catalog.catalog()</a> · <a href="../src/domains/registry.py">Router.metric() 与 Router.log()</a> · <a href="../src/service.py">Inspections._run()</a> · <a href="../src/brief.py">brief.render()</a>。</p>
<p>日志登记　{" · ".join(f'<a href="../examples/{name}.json">{name}.json</a>' for name in ("log-incident","joint-incident","a3-log-incident","extended-logs"))}。登记值与仿真值不替代客户核准的版本参数。</p>
<p><a href="domain-matrix.html">领域与输入依赖</a> · <a href="../../../docs/system/inspection-rule-sources.html">判据来源台账</a> · <a href="agent-evidence.html">诊断证据与限制</a> · <a href="../lab/detection_manual.py">手册生成器</a></p>
<p>仓库根目录复算命令　<code>python3 -B -m modules.cluster_inspection.lab.detection_manual</code></p></section>
</main><footer><a href="#top">回到顶部 ↑</a>　昇腾训练集群 · 智能巡检</footer>
<script>{SCRIPT}{detection_figures.SCRIPT}</script></body></html>
"""


if __name__=="__main__":
    OUTPUT.write_text(render())
