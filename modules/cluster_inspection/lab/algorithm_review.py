"""Offline acceptance review. Only use repository fixtures and temporary databases.

Run from the repository root with python3 -B -m modules.cluster_inspection.lab.algorithm_review.
A failed criterion is rendered, not hidden by a green regression suite.
"""
from collections import Counter, defaultdict
from contextlib import closing
from html import escape, unescape
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from . import a3_logs, catalog_replay, detection_figures, detection_manual, extended_logs, log_incident
from .fleet_budget import fixture
from ..src import baseline, catalog_checks as checks, fleet, joint, log_scan, metric_audit
from ..src import policy, related_checks, rules, vendor_rules
from ..tests import test_references as samples

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT/"docs/algorithm-review.html"
KINDS = dict(principle="公共算法", metric="单指标", log="日志规则", pair="交叉复核",
             other="派生与归属", offline="离线规则")
VERDICTS = dict(normal_samples="未命中", not_evaluated="未判定", signal="直接信号", candidate="候选",
                unknown="未决", support="辅助", recovery="恢复", below_limit="未过线", zero="零次")
TESTS = ["review_regressions","rules","baseline","references","policy","vendor_rules","workload","log_evidence","log_scan",
         "events","joint","rule_library","step_timing","catalog_checks","inspection_extensions","a3_scope"]


def run_tests():
    paths=[f"modules/cluster_inspection/tests/test_{key}.py" for key in TESTS]
    paths+=["modules/step_trace/tests/test_step_timing.py","modules/simulation/tests/test_live_diagnosis.py"]
    subprocess.run([sys.executable,"-B","-m","pytest","-q","-p","no:cacheprovider",*paths],
                   cwd=ROOT.parents[1],check=True)


def auto_compare(name, invalid="all"):
    """Two channels share the same authorized plan and see the same samples."""
    frequency = name==checks.FREQUENCY
    aux = checks.UTIL if frequency else checks.LAST_STEP
    plan = samples.registry()["plans"][0]["plan"]
    objects = [(dict(node_uid=f"node-{i}",vdie_id="0") if frequency else
                dict(namespace="lab",run_id=f"r{i}")) for i in range(6)]
    spec=dict(plan["reference_groups"][0],metric=name,objects=objects,
              direction="low" if frequency else "high",minimum_change=1)
    plan.update(groups=[dict(inventory=objects,metrics=[name,aux])],reference_groups=[spec])

    def fetch(source,path,fields,timeout):
        result=fixture(set())(source,path,fields,timeout)
        if source=="prom":
            now=int(float(fields["time"]))
            for row in result["data"]["result"]:
                tags=row["metric"]
                current=now==samples.END//1000
                index=int(tags.get("node_uid",tags.get("run_id"))[-1])
                target=current and index==0
                bad=(invalid=="all" or (invalid=="history" and not current)
                     or (invalid=="target" and target) or (invalid=="peer" and current and index==1))
                def value(t):
                    return {checks.UTIL:0 if bad else 85,checks.FREQUENCY:800 if target else 1500,
                            checks.STEP_DURATION:12 if target else 1,
                            checks.LAST_STEP:now-300 if bad else t}[tags["__name__"]]
                row["values"]=[[now-10*i,str(value(now-10*i))]
                               for i in reversed(range(31 if current else 84))]
        return result

    records=[]
    fleet.inspect_fleet(plan,trusted_prom=True,fetch=fetch,emit=records.append,namespace="lab")
    entry=next(x for r in records for x in r.get("metrics",[]) if x["metric"]==name)
    target=next(r for r in entry["resources"] if r["labels"].get("node_uid")=="node-0"
                or r["labels"].get("run_id")=="r0")
    ref=next(r for r in records if r.get("kind")=="baseline" and
             (r["evidence"][0]["labels"].get("node_uid")=="node-0" or r["evidence"][0]["labels"].get("run_id")=="r0"))
    decision=metric_audit.decide(plan,entry,target,dict(status=ref["status"],reason=ref["status"],
                                  start_ms=samples.END-20000,end_ms=samples.END))
    return target["review"]["reason"],ref["status"],decision[0]


def event_gap(start=40, end=60):
    """No actual occurrence inside [40,60]. First and last events are at 10 and 90."""
    rule=dict(id="example",mode="signal",match=dict(template="example"),alerts=[dict(source="x",rule_id=1)])
    item=dict(plan=dict(cluster_id="lab"),log_scan=dict(revision="test",sources=[
        dict(name="stream",scope="node",index="log",targets=[dict(uid="a")],rules=[rule])]))
    alert=dict(source="x",rule_id=1,labels=dict(cluster_id="lab",node_uid="a"),
               start_ms=start,recover_ms=end,status="recovered",last_ms=end)
    records=log_scan.evaluate(item,{("example",0):{0:dict(count=2,start_ms=10,end_ms=90)}},
                              dict(summary=dict(coverage="complete"),events=[alert]))
    return records[0]["alert"]


def extremes():
    pool=baseline.PeerPool()
    pool.hosts={str(i):[.3]*3 for i in range(5)}
    equality=baseline.compare(dict(peer_hosts=5,delta=.1,direction="high",values=[.4]*3),
                              [[.3]*3 for _ in range(20)],pool,"mine",None)
    freq,step=map(auto_compare,(checks.FREQUENCY,checks.STEP_DURATION))
    assert freq[0]=="load_unverified" and step[0]=="insufficient_window_reference"
    faults={}
    if equality!="no_persistent_shift":
        faults["A5"]=("P1","严格上界的浮点边界误报",
            "20 个历史窗和 5 个同伴都是 0.3，最小变化 0.1，目标三点恰为 0.4。实际为 dual，按严格大于应不越界。",
            "baseline.sustained 先做减法，0.4 − 0.3 在浮点表示下略大于 0.1。统一边界容差，覆盖偏高与偏低。")
    if freq[1:]!=("unknown","unknown"):
        faults[checks.FREQUENCY]=("P0","空闲卡可绕过活跃校验",
            f"自动历史回查中 6 台卡的 AI Core 利用率均为 0。目标 800 MHz，其余及历史 1,500 MHz。窗内为 {freq[0]}，双基线为 {freq[1]}，台账为 {freq[2]}。",
            "references.values 将 active 固定为真，metric_audit.decide 先采用双侧候选。需在比较前验证当前与历史的可比负载，空闲目标保持未决。仅影响启用相关自动回查的计划。")
    if step[1:]!=("unknown","unknown"):
        faults[checks.STEP_DURATION]=("P0","同一次更新被重复计为持续偏高",
            f"31 个抓取点的最近完成时间完全相同。目标末值 12 秒，历史与同伴为 1 秒。窗内折叠后仅一条，返回 {step[0]}，自动回查仍为 {step[1]}，台账为 {step[2]}。",
            "自动回查按采样时间槽比较，未沿用完成时刻去重。当前、历史、同伴应统一校验独立更新，证据不足不能确认持续偏高。")
    if event_gap()!="unknown":
        faults["E6"]=("P1","首末日志之间的空档也被匹配到告警",
            "同对象同规则仅在第 10 和 90 毫秒发出两次日志，告警只在 40～60 毫秒有效。实际为 matched，两次事件都在告警外。",
            "log_scan.evaluate 将首末事件包成连续区间交给 AlertIndex.match。仅有时间包络相交时应保留不确定性，核实真实事件时间后再合并。")
    return faults


def join_case(pair, logs, mismatch=""):
    """Exercise the production join with controlled metric/log ledger rows."""
    dims,a,da,b,db,_=pair
    labels=dict(dict.fromkeys(dims,"same"),cluster_id="lab")
    other=dict(labels)
    if mismatch=="object":
        other[dims[-1]]="different"
    def metric(key,side,identity,start,end):
        row=dict(labels=identity,metric=key,start_ms=start,end_ms=end,alert="unknown",basis="test",
                 value=1,decision="candidate",reason="counter_increase" if side=="event" else "window_shift_"+side)
        if key==rules.CPU_WAIT or key==rules.CFS or key=="node_vmstat_oom_kill":
            row.update(reason="threshold",op="gt")
        return row
    metrics=[metric(a,da,labels,40,60)]
    start,end=(61,70) if mismatch=="time" else (45,55)
    item=dict(plan=dict(start_ms=0,end_ms=100))
    stored=[]
    if db=="log":
        source,scope,rule=next(v for k,v in logs.items() if k==b or v[2]["match"].get("template")==b)
        item["log_scan"]=dict(sources=[dict(name=source,scope=scope,rules=[rule])])
        target=dict(uid=other["node_uid"])
        if scope=="pod":
            target.update(pod_uid=other["pod_uid"])
        stored=[dict(source=source,target=target,rule=rule["id"],action=rule["match"].get("action"),
                     decision="candidate" if "rate" in rule else "signal",alert="unknown",
                     count=2,start_ms=start,end_ms=end)]
    else:
        metrics.append(metric(b,db,other,start,end))
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("create table inspection_alerts(job,summary,events)")
        with patch.object(joint,"_metric_rows",return_value=list(enumerate(metrics))), \
             patch.object(log_scan,"load",return_value=(dict(coverage="complete"),stored)):
            summary,_=joint.combine(conn,"job",item,dict(coverage="complete",queries=dict(es={})),
                                    dict(expected=len(metrics),judged=len(metrics),outcomes={}))
    return summary["cross_check_groups"]


def optics():
    base=dict(profile=vendor_rules.PROFILE,verified=True,object_id="switch",port="1",source_ref="test")
    checks_out={}
    for (profile,direction,unit),(lo,lw,hw,hi) in vendor_rules.OPTICS.items():
        key=f"{profile} · {direction.upper()} · {unit}"
        args=dict(base,rule="FD-OPT-01",optics=profile,direction=direction,unit=unit,lane="0",present=True)
        cases=[(lo-.01,"low_alarm"),(hi+.01,"high_alarm"),(lo,"low_warning" if lw else "not_met"),
               (hi,"high_warning" if hw else "not_met")]
        if lw is not None:
            cases.append((lw,"not_met"))
        if hw is not None:
            cases.append((hw,"not_met"))
        assert all(vendor_rules.network_check(dict(args,value=v))["status"]==expect for v,expect in cases)
        checks_out[key]=f"告警界限 {lo}～{hi} {unit}。检验上下界等值、越界和已配置的预警边界。"
    return checks_out


def log_evidence(logs):
    records=defaultdict(set)
    for _,rows,_ in (log_incident.replay(log_incident.recorded),
                     log_incident.replay(a3_logs.recorded,a3_logs.config()),extended_logs.replay()):
        for row in rows:
            records[row["rule"]].add(row["decision"])
    assert set(records)==set(logs)
    for name,(_,_,rule) in logs.items():
        # A missing heartbeat must prevent a verdict, even with a valid-looking match.
        bucket=detection_figures.log_bucket(["one"],gap=True)
        parsed=log_scan.parse(bucket,dict(verified=True,index="demo"),rule,0,0,10)
        assert parsed=={"issue":"stream_gap"}
        assert log_scan._judge(parsed,rule,{},{})=="unknown"
        expected="candidate" if rule["mode"]=="frequency" else rule["mode"]
        assert expected in records[name],(name,records[name])
    return records


NOTES={
    "A1":"4 条记录覆盖 4 个对象，对照重复一个且缺少一个时仅覆盖 3 个。缺测不算正常。",
    "A2":"ECC 累计数从 12 增至 15 报增量 3，计数回退判未决。另核对健康位恢复后保留历史信号。",
    "A3":"示例末三点 81、83、82 全部高于 80 时触发，中间点等于 80 时不触发。依赖独立刷新，见现场门槛。",
    "A4":"前 20 点冻结参考，后续同侧连续 3 点偏移才触发，中途回落不触发。保留最近一次合格区间。首段污染见限制。",
    "A5":"检查历史、同伴两侧持续性、自身排除、对照数量和严格相等边界。",
    "A6":"预填历史排除失效成员、重叠窗；回查 20 个三点窗，重复落槽后只留 19 个。频率与独立完成的准入对照见 M006、M088。",
    "A7":"检查查询截断、陈旧样本和有效直接信号优先级。双基线与单项准入冲突另列在受影响指标。",
    "A8":"4 条记录扣除计划操作和转发副本后得 2 个事件。心跳缺失、聚合截断及原始 ID 不完整保持未决。",
    "A9":"每百次请求的两个门限为 4 和 6，重试 5 次仅历史偏高，6 次与 12 次均为候选。另测分母不足。",
    "R1":"重传增量 / 发送包增量，验证分母零、错时和独立回放。",
    "R2":"限流周期 / 总周期，验证计数回退、分母为零及分子异常。",
    "R3":"同盘读时间 / 读完成数，验证毫秒换算、零分母和错时。",
    "R4":"同盘写时间 / 写完成数，验证匹配读写方向及分母不推进。",
    "R5":"同刻已用量 / 总量。用量等于总量命中；用量超出容量、缺少分母不确认。",
    "R6":"按额定值、有效负载、同卡四输入和四点连续性判低频，测试高温范围与非活跃。此处是厂商规则路径，区别于 M006 的自动回查。",
    "R7":"卡侧光温与电压需要同时刻在位信号，缺失或错位不确认。不外推到交换机光功率。",
    "E1":"芯片和网络异常同卡同刻才附加关联，异卡与邻近时刻不合并。",
    "E2":"芯片健康异常和同卡 ECC 增量结束点对齐；不同时间或不同对象排除。",
    "E3":"同一主机多卡去重，核对有效映射、早期事件保留及截断提示。",
    "E4":"共同接入与共享证据分开，单机、映射过期、窗口不齐不升级。",
    "E5":"同一后端需独立主机命中对齐读时延，改成不同后端后不合并。",
    "E6":"已登记告警的范围、身份、时间交集及重复合并。",
    "E7":"原始事件 ID、微秒时间、引用去重和冲突保留，检查相反动作与跨命名空间。",
    "E8":"检查目标作业绑定、同机其他卡、成员变更和跨分配区间的事件。",
    "FD-BER-01":"5×10⁻⁶ 在诊断模式下未超过，在默认巡查下达到最低等级。检查更高级别和错误单位。",
    "FD-LINK-01":"滑动 24 小时闭区间，3 次亚健康、5 次异常。同 ID 去重与冲突拒绝。"
}


def collect():
    manual=detection_manual.render()
    if detection_manual.OUTPUT.read_text()!=manual:
        raise ValueError("Regenerate detection_manual before review")
    metrics=catalog_replay.verify()
    # Verify the per-field decisions survive the real inspection ledger and HTML report.
    for pos,mode in enumerate(("control","trigger","missing")):
        decisions,_,_=catalog_replay.through_service(mode)
        assert decisions=={name:series[pos] for name,series in metrics.items()}
    logs=detection_manual.registered_logs()
    records=log_evidence(logs)
    notes={**NOTES,**optics()}
    failures=extremes()
    for i,pair in enumerate(related_checks.PAIRS,1):
        code=f"C{i:02}"
        hits,other,late=[join_case(pair,logs,case) for case in ("","object","time")]
        if (hits,other,late)!=(2,0,0):
            if code!="C08" or (hits,other,late)!=(0,0,0):
                raise ValueError((code,hits,other,late))
            failures[code]=("P1","读慢与存储超时无法自动关联",
                "同节点同时段，读时延与超时两项分别命中，组合提示数为 0。应当在两条证据上附加提示。",
                "joint.combine 传递 request-timeout，storage.CHECKS 等待 storage-timeout。统一规则键并保留异对象、错时反例。单项日志检测仍可命中。")
        notes[code]=f"{pair[1]} ＋ {pair[3]}。同对象同时段提示 {hits} 项，改对象 {other} 项，移出窗口 {late} 项。"
    catalog={c.name:f"M{i:03}" for i,c in enumerate(detection_manual.catalog(),1)}
    log_ids={k:f"L{i:02}" for i,k in enumerate(logs,1)}
    rows=[]
    regex=r'<tr id="(entry-[^"]+)" data-kind="([^"]+)" data-key="([^"]+)" data-group="([^"]+)" data-mode="([^"]+)">(.*?)</tr>'
    for anchor,kind,key,domain,method,content in re.findall(regex,manual,re.S):
        key=unescape(key)
        code=catalog.get(key,log_ids.get(key,key))
        title=unescape(re.search(r"<b>(.*?)</b>",content)[1]).removeprefix(code+" · ")
        if kind=="metric":
            results=metrics[key]
            note="正常 / 扰动 / 缺测 → "+" / ".join(VERDICTS[v[0]] for v in results)+"。扰动原因 "+results[1][1]
            if key==checks.LAST_STEP:
                note+="。另测进度随历史伸缩，重复时间戳不计有效间隔。"
        elif kind=="log":
            note="已录制 ES 回包复现 "+"、".join(VERDICTS.get(v,v) for v in sorted(records[key]))+"。移除中段心跳后未决。"
        else:
            note=notes[key]
        if kind=="pair":
            title=related_checks.PAIRS[int(key[1:])-1][-1]
        rows.append(dict(key=key,code=code,kind=kind,group=detection_manual.TITLES.get(domain,"通用"),
                         method=method,title=title,note=note,anchor=anchor,issue=failures.get(key)))
    assert len(rows)==len({r["anchor"] for r in rows})==240
    assert all(any(r["key"]==k for r in rows) for k in failures)
    return rows


def additional_checks():
    for name, (den,_) in rules.RATIOS.items():
        labels=dict.fromkeys(("cluster_id",*rules.REQUIRED[name]),"demo")
        def series(metric, end):
            return [dict(metric=metric,labels=labels,timestamp_ms=t,value=v)
                    for t,v in [(0,0),(1000,end)]]
        for value,reason in ((2,"paired_ratio"),(0,"zero_denominator")):
            r=next(row for row in rules.evaluate({name:series(name,1),den:series(den,value)},0,1000,max_gap_ms=1000)
                   if row["metric"]==name)
            assert r["reason"]==reason
    for capacity,used,outcome in [(100,100,"candidate"),(90,100,"unknown"),(100,99,"not_met"),(0,0,"unknown")]:
        actual=policy.threshold(policy.BUILTIN[rules.HBM_USED],rules.HBM_USED,{"_tail":[(100,used)]},
                                True,10,100,[(100,capacity)])
        assert actual["status"]==outcome
    for field in rules.OPTICAL:
        value=policy.threshold(dict(limit=5,op="gt",consecutive=1),field,{"_tail":[(10,8)]},
                               True,20,10,[(10,0)])
        assert value["status"]=="unknown"
    assert checks.shift([10]*19+[100]+[80]*20,"high") is None
    assert policy.threshold(dict(limit=80,op="gt",consecutive=3),detection_figures.TEMP,
                            {"_tail":[(0,85),(5000,85),(10000,85)]},True,12000,10000)["status"]=="candidate"


def render(rows):
    bad=sorted([r for r in rows if r["issue"]],key=lambda r:r["issue"][0])
    fixes={
        "M006":"利用率为零或未对齐时，不纳入自动对比。核对可比负载和历史后仍能报告真实低频候选。",
        "M088":"重复上报同一次完成记录不能通过双基线。当前、同伴与历史窗口均需独立完成时刻。",
        "A5":"上下界采用同一相等容差，0.4 等于 0.3 加 0.1，不再触发。真正越界仍命中。",
        "C08":"按已登记的存储超时模板与同机读慢关联。正例两侧均有提示，异对象与错时不附加。",
        "E6":"仅有首末记录之间的空档与告警相交时保留未知。覆盖任一已知事件时间时可匹配。",
    }
    current={row["code"]:row for row in rows}
    fixes_table="".join(f'<tr><td>{key}</td><td>未通过</td><td>{"未通过" if current[key]["issue"] else "通过"}</td><td>{value}</td></tr>'
                        for key,value in fixes.items())
    head,details,table=[],[],[]
    for kind,label in KINDS.items():
        total=sum(r["kind"]==kind for r in rows)
        count=sum(r["kind"]==kind for r in bad)
        head.append(f'<tr><td>{label}</td><td>{total}</td><td>{total-count}</td><td>{count}</td></tr>')
    for r in bad:
        p,title,case,reason=r["issue"]
        details.append(f'''<section id="fail-{r["code"]}"><h3><span class="no">未通过 · {p}</span>　{r["code"]}　{escape(title)}</h3>
<p>{escape(case)}</p><p><b>建议</b>　{escape(reason)}</p>
<a href="detection-algorithms.html#{r["anchor"]}">对照手册和实现 →</a></section>''')
    for r in sorted(rows,key=lambda r:(not r["issue"],r["issue"][0] if r["issue"] else "",list(KINDS).index(r["kind"]),r["code"])):
        key=escape(r["key"])
        code=escape(r["code"])
        extra=f'<code>{key}</code>' if code!=key else ""
        status="未通过" if r["issue"] else "通过"
        note=escape(r["note"])
        if r["issue"]:
            note=f'<a href="#fail-{code}">{r["issue"][0]} · {escape(r["issue"][1])}</a><br>'+note
        table.append(f'''<tr data-kind="{r["kind"]}" data-status="{status}" data-domain="{r["group"]}">
<td><span class="{"no" if r["issue"] else "yes"}">{status}</span></td>
<td><b>{code}</b>　{escape(r["title"])}{extra}</td><td>{r["group"]}<br>{r["method"]}</td>
<td>{note}</td><td><a href="detection-algorithms.html#{r["anchor"]}">规则与源码</a></td></tr>''')
    opts=''.join(f'<option value="{k}">{v}</option>' for k,v in KINDS.items())
    groups=''.join(f'<option>{v}</option>' for v in sorted(set(r["group"] for r in rows)))
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>异常检测算法评审表 · A3 集群</title><style>
body{{margin:auto;max-width:1250px;background:#f2f6f8;color:#15364b;padding:2.5vw;font:16px/1.7 system-ui,sans-serif;overflow-wrap:anywhere}}
header,section,aside{{background:white;margin:14px 0;padding:18px 22px;border-radius:10px}}header{{background:#123447;color:white}}header b{{font-size:23px;color:#93e6d5}}h1,h2,h3{{line-height:1.45;margin:10px 0}}p{{margin:8px 0}}a{{color:#04695e}}aside{{border-left:5px solid #c78c1e}}nav,.filters{{display:flex;flex-wrap:wrap;gap:8px 15px}}table{{width:100%;border-collapse:collapse;background:white;font-size:15px}}td,th{{padding:10px;vertical-align:top;text-align:left;border:1px solid #d4e2e7}}th{{background:#e1edf1}}.yes,.no{{display:inline-block;border-radius:5px;padding:2px 7px;font-weight:700}}.yes{{background:#def4ed;color:#046650}}.no{{background:#ffe6dd;color:#9f3018}}.detail{{table-layout:fixed}}.detail th:nth-child(1){{width:8%}}.detail th:nth-child(2){{width:27%}}.detail th:nth-child(3){{width:13%}}.detail th:last-child{{width:10%}}.filters{{padding:12px 0;background:#f2f6f8;position:sticky;top:0;align-items:center}}input,select,button{{font:inherit;border:1px solid #9db8c2;border-radius:6px;padding:5px;background:white;color:inherit;max-width:100%}}button{{cursor:pointer}}code{{display:block;color:#355f78;font-size:13px}}tr:nth-child(even){{background:#f7fafc}}[hidden]{{display:none!important}}
@media(max-width:800px){{.detail,.detail tr,.detail td,.detail tbody{{display:block}}.detail th{{display:none}}.detail tr{{border-top:3px solid #b5ccd4}}.detail td{{border:none;padding:4px 10px}}.filters{{position:static}}}}
@media print{{nav,.filters{{display:none}}body{{background:white;padding:0}}header,header b{{color:#123447;background:white}}tr,section{{break-inside:avoid}}td,th{{font-size:10pt}}}}
</style></head><body>
<nav><a href="index.html">巡检首页</a><a href="#findings">整改复测</a><a href="#matrix">逐项评审表</a><a href="#field">现场验收</a><a href="detection-algorithms.html">算法手册</a></nav>
<header><small>2026-12-31　/　当前工作区　/　离线合成与代码评审</small><h1>异常检测算法评审表</h1>
<b>{len(rows)} 项　·　通过 {len(rows)-len(bad)}　·　未通过 {len(bad)}</b>
<p>按手册条目统计。公共算法、指标与组合存在依赖，数量不能解释为准确率或独立故障数。通过仅说明所列测试成立，客户生产适用性另验。</p></header>
<table><thead><tr><th>评审层次</th><th>条目数</th><th>通过</th><th>未通过</th></tr></thead><tbody>{''.join(head)}</tbody></table>
<aside>自动历史回查只在显式登记 reference_groups 的计划中执行。辅助序列缺失、不可比或回查预算不足时保留未决。独立成立的其他判据仍可报告。</aside>
<h2 id="findings">一、原五项未通过问题复测</h2>
<table><thead><tr><th>编号</th><th>首次</th><th>本次</th><th>验收条件</th></tr></thead><tbody>{fixes_table}</tbody></table>
<p><a href="../tests/test_review_regressions.py">回归测试</a> · <a href="review-fixes.html">逐项反例、处理方式与配置要求</a></p>
{''.join(details)}
<h2 id="matrix">二、逐项评审</h2>
<p>按类型、领域、状态和关键词筛选。M、L 为本表定位号，字段名与规则 ID 为稳定检索键。点击“规则与源码”可查看手册中的判据、实际函数与适用范围。</p>
<div class="filters"><select id="status" aria-label="结论"><option value="">全部结论</option><option>未通过</option><option>通过</option></select>
<select id="kind" aria-label="类型"><option value="">全部类型</option>{opts}</select>
<select id="domain" aria-label="领域"><option value="">全部领域</option>{groups}</select>
<input id="q" placeholder="Step、ECC、C08、MAD…" aria-label="搜索"><button id="reset">清除筛选</button><output id="count"></output></div>
<table class="detail"><thead><tr><th>结论</th><th>编号与名称</th><th>领域与方法</th><th>证据或反例</th><th>依据</th></tr></thead><tbody>
{"".join(table)}</tbody></table>
<section><h2>三、验证方法与限制</h2>
<p><b>规则检测</b>　162 个指标各检查正常、扰动、缺测三类输入，并对照完整服务台账。辅助分母与状态证据按本身职责验收。33 条日志规则逐项回放已有 ES 合成响应，额外移除中段心跳验证未决。未向客户 ES 发送查询。</p>
<p><b>统计检测</b>　核对样本量、时间槽、分母、重置、边界值、双基线与同伴排除。Step 的 200 ms、2 s、28.9 s 和 36.4 s 四种尺度对照，以及尖峰、持续、间歇、渐进、冻结和去重，见<a href="step-baseline.html">专项验收</a>。M088 复测覆盖可选自动回查路径，逐步与采样窗口证据分别验证。</p>
<p><b>关联检测</b>　13 组使用登记表中的实际日志模板，在台账读取边界注入可控对象与时段，调用 joint.combine。正例应有两侧提示，换对象、错时应为零。此层不替代上游采集覆盖测试。派生、事件与归属依据专项测试和代码核对。离线光模块、BER、断链阈值只检验已实现的比较语义。</p>
<p>复现入口　<a href="../lab/algorithm_review.py">algorithm_review.py</a> · <a href="../lab/catalog_replay.py">指标回放</a> · <a href="../src/references.py">自动历史回查</a> · <a href="../src/joint.py">联合判定</a>。在仓库根执行 <code>python3 -B -m modules.cluster_inspection.lab.algorithm_review</code>。只使用本地样例和临时数据库。若判据或清单变化，重新审查样例和断言。</p></section>
<section id="field"><h2>四、现场验收 · 待验证，独立于上表</h2>
<table><tr><th>待验证项</th><th>为什么重要</th><th>通过条件</th></tr>
<tr><td>刷新与抓取</td><td>同一个 85 ℃ 旧值以三个新抓取时间出现，在示例 80 ℃ 门限下仍可触发。仅凭值相同不能判为缓存重复。</td><td>核实独立源端时间或序列号、每组刷新周期与聚合方式，连续判定须可区分独立观测。</td></tr>
<tr><td>健康基线</td><td>窗内 A4 前 20 点中 19 个为 10、一个为 100，后续连续 20 个 80 仍不越上界。实现符合保守边界，但参考污染可漏掉退化。</td><td>在同配置正常和异常窗口核对，必要时预先排除维护和异常历史。不能直接视作已知健康。</td></tr>
<tr><td>独立步与进度</td><td>每步最后值可能被覆盖。六个相同时间戳不形成五个正推进间隔。PC 低频模式不满足演示间隙。</td><td>核实步号、有效 token、尝试、心跳和时间口径，验证实际单步覆盖、周期性异常及数据源断流。</td></tr>
<tr><td>资产与阈值</td><td>物理设备、端口、固件、健康极性、单位、额定频率和业务负载影响可比性。</td><td>与客户资产表及厂商版本对齐，并使用正常、已知故障和缺证记录分别验证。</td></tr>
<tr><td>作业影响与节点定界</td><td>设备信号与等待传播可能重叠。巡检示例不能证明真实训练中能排除等待。</td><td>同一作业、同一轮次提供阶段、通信依赖与事故拓扑。纯等待者不能判为自身退化，不生成驱逐清单。</td></tr>
</table></section>
<script>
const $=id=>document.getElementById(id);
const rows=[...document.querySelectorAll('.detail tbody tr')];
function filter(){{
 const q=$('q').value.toLowerCase().trim().split(/\\s+/);
 for(const r of rows)r.hidden=['status','kind','domain'].some(k=>$(k).value&&$(k).value!==r.dataset[k])||!q.every(w=>r.textContent.toLowerCase().includes(w));
 $('count').textContent=rows.filter(r=>!r.hidden).length+' / '+rows.length+' 项';
}}
for(const id of ['status','kind','domain','q'])$(id).oninput=filter;
$('reset').onclick=()=>{{for(const id of ['status','kind','domain','q'])$(id).value='';filter()}};
filter();
</script></body></html>'''


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("Review requires enabled assertions")
    run_tests()
    additional_checks()
    rows=collect()
    OUTPUT.write_text(render(rows),encoding="utf-8")
    print("review:",len(rows),"failed:",[r["code"] for r in rows if r["issue"]])
