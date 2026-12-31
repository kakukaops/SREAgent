"""Self-contained teaching figures. Evaluate the examples with the production checks."""
from collections import Counter
from html import escape
from statistics import median

from ..src import baseline, catalog_checks, coverage_check, log_scan, metric_audit, policy, references, rules

TEMP = policy.BY_KEY["temperature"].official
RED, GREEN, INK, GREY = "#b64325", "#087969", "#19384e", "#516e80"
TAIL = [81, 83, 82]
REF = [68, 70, 72, 69, 72, 68, 71, 73, 70, 67, 72, 68, 70, 71, 68, 72, 69, 70, 73, 68]


def text(x, y, value, color=GREY, size=15, anchor="middle", weight=500):
    return (f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}" fill="{color}">{escape(str(value))}</text>')


def line(x, y, xx, yy, color="#dce6eb", dash="", width=1):
    return (f'<line x1="{x}" y1="{y}" x2="{xx}" y2="{yy}" stroke="{color}" '
            f'stroke-width="{width}" stroke-dasharray="{dash or "none"}"/>')


def plot(values, limit, reference=0):
    """A3 tests the tail only. A4 freezes its first 20 observations."""
    left, right = 55, 690
    def x(i):
        return round(left + (right-left)*i/(len(values)-1), 2)
    def y(v):
        return round(234-(v-60)*6.6, 2)
    split = reference or len(values)-3
    boundary = (x(split-1)+x(split))/2
    g = [f'<rect x="{boundary}" y="38" width="{720-boundary}" height="196" rx="6" fill="#f1f5fa"/>']
    g.append(text(12,21,"℃",INK,14,"start"))
    if reference:
        low = 2*median(REF)-limit
        g.append(f'<rect x="{left}" y="{y(limit)}" width="{right-left}" height="{y(low)-y(limit)}" fill="#dff2eb"/>')
        g.append(line(left,y(median(REF)),right,y(median(REF)),GREEN,"4 5"))
        g.append(text(65, y(low)-8, "前 20 点的参考范围",GREEN,14,"start"))
    for tick in (60,65,70,75,80,85):
        g.extend([text(37,y(tick)+5,tick),line(left,y(tick),right,y(tick))])
    g.append(line(boundary,32,boundary,234,"#8da5b8","4 4"))
    g.append(text((left+boundary)/2,22,"用前 20 点确定范围" if reference else "较早点不参与末三点判断",GREY,15))
    g.append(text((boundary+720)/2,22,"后续 4 点" if reference else "只看最后 3 点",INK,15,weight=700))
    g.append(line(left,y(limit),right,y(limit),RED,"7 5",2))
    label = f"上界 {limit:.2f} ℃" if reference else "设定门限 80 ℃"
    g.append(text(64,y(limit)-10,label,RED,15,"start",700))
    for i,v in enumerate(values):
        active = i>=split
        color = (RED if v>limit else GREEN) if active else ("#377789" if reference else "#8ea7b7")
        if i:
            g.append(line(x(i-1),y(values[i-1]),x(i),y(v),color,width=2.6))
        g.append(f'<circle cx="{x(i)}" cy="{y(v)}" r="{6 if active else 4}" fill="{color}" stroke="white" stroke-width="1.5"/>')
        if active or not reference:
            offset = 22 if reference and active and v<=limit else -12
            g.append(text(x(i),y(v)+offset,v,color,16,weight=700))
        if not reference or i in (0,4,9,14,19,20,21,22,23):
            g.append(text(x(i),256,i+1,INK if active else GREY,14))
    g.append(text(371,283,"采样点序号   →",GREY,14))
    return "".join(g)


def case(chart, description, flag, title, reason, note):
    return (f'<div class="demoCase"><div class="demoChart" tabindex="0">'
            f'<svg viewBox="0 0 740 298" role="img" aria-label="{escape(description)}">{chart}</svg></div>'
            f'<div class="demoReason"><div class="demoVerdict {flag}">{title}</div>'
            f'<p>{reason}</p><div class="demoNote">{note}</div></div></div>')


def threshold(mid):
    values=[70,75,84,76,81,mid,82]
    points=list(enumerate(values))
    verdict=policy.threshold(dict(op="gt",limit=80,consecutive=3),TEMP,
                             {"_tail":points},True,1,len(values)-1)
    hit=verdict["status"]=="candidate"
    assert verdict["status"] == ("candidate" if mid>80 else "not_met")
    return case(plot(values,80),f"温度依次为 {values}，末三点需要全部高于 80 ℃。",
                "hit" if hit else "", "命中阈值候选" if hit else "未达到连续条件",
                "末三点为 <b>81、83、82 ℃</b>，都高于设定门限。第 3 点的 84 ℃ 不参与此次判定。" if hit else
                "末三点为 <b>81、80、82 ℃</b>。第 6 点恰好等于门限，连续性中断。最后只剩 1 个超限点。",
                "本例用严格大于。若登记为大于等于，80 ℃ 也会计入。")


def shift(mid):
    values=REF+[81,mid,82,72]
    center=median(REF)
    mad=median(abs(v-center) for v in REF)
    upper=max(max(REF),center+3*mad/.6745)
    found=catalog_checks.shift(values,"high")
    assert (center,mad,max(REF))==(70,2,73)
    assert found == (("high",upper,20,22) if mid==83 else None)
    return case(plot(values,upper,20),f"前 20 点确定上界 {upper:.2f} ℃。随后四点为 {values[-4:]}。",
                "hit" if found else "", "第 21～23 点持续偏高" if found else "未形成连续偏移",
                "连续 3 点越过上界。第 24 点回落到 72 ℃，仍保留<b>此前发生过的偏移</b>。" if found else
                "第 22 点回落到 72 ℃。两次越界被隔开，最长连续越界只有 1 点。",
                f"前 20 点中位数 {center:g} ℃，MAD 为 {mad:g} ℃。上界取参考最大值 73 与 70 ＋ 3 × 2 ÷ 0.6745 中较大者，约 {upper:.2f} ℃。")


def compare(peer):
    pool=baseline.PeerPool()
    pool.hosts={"target":TAIL, **{str(i):[peer+i-2]*3 for i in range(5)}}
    history=[[v]*3 for v in [69,70,70,71]*5]
    data=dict(values=TAIL,peer_hosts=5,delta=5,direction="high")
    status=baseline.compare(data,history,pool,"target",None)
    assert status==("dual" if peer==73 else "history_only")
    g=[text(14,29,"比较对象",GREY,15,"start")]
    for j,v in enumerate(TAIL):
        x=326+j*158
        g.extend([text(x,29,f"时刻 {j+1}"),text(x,70,f"{v} ℃",INK,23,weight=700)])
    g.append(text(14,69,"目标卡温度",INK,18,"start",700))
    for i,(name,desc,bands) in enumerate([("纵比 · 自身历史","20 个可比健康窗口",data["history_bands"]),
                                          ("横比 · 其他主机","排除自身的 5 台同类主机",data["peer_bands"])]):
        top=91+i*99
        g.extend([line(14,top-6,722,top-6),text(14,top+29,name,INK,18,"start",700),
                  text(14,top+57,desc,GREY,15,"start")])
        for j,(v,b) in enumerate(zip(TAIL,bands)):
            upper=b["center"]+b["width"]
            x=326+j*158
            hit=v>upper
            bg,fg=("#fff0e9",RED) if hit else ("#e2f4ef",GREEN)
            g.extend([f'<rect x="{x-72}" y="{top}" width="144" height="80" rx="8" fill="{bg}"/>',
                      text(x,top+30,f"上界 {upper:g} ℃",INK,16),
                      text(x,top+59,"超过" if hit else "未超过",fg,18,weight=700)])
    both=status=="dual"
    return case("".join(g),f"目标卡温度为 81、83、82 ℃。历史上界 75 ℃，同类上界 {peer+5} ℃。",
                "hit" if both else "", "双侧偏高候选" if both else "仅历史偏高",
                "三次读数都超过自身历史上界，也超过同类上界。可优先复核<b>这张卡与同伴的差异</b>。" if both else
                "目标卡读数没变。同伴也升温后，同类上界升到 <b>85 ℃</b>。只相对自身历史偏高，需进一步核对共同负载或环境。",
                f"三个时刻分别计算。示例中历史中位数为 70 ℃，同类中位数为 {peer} ℃。两侧半宽均取配置的最小变化量 5 ℃。")


AMBER = "#95530a"
TINT = {GREEN:"#e0f3ed", RED:"#ffede6", AMBER:"#fff1d7", INK:"#eaf1f7", GREY:"#f0f4f6"}


def box(x, y, w, h, title, detail="", color=INK):
    center=x+w/2
    middle=y+h/2
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" fill="{TINT[color]}"/>'
            +text(center,middle-4 if detail else middle+6,title,color,17,weight=700)
            +(text(center,middle+20,detail,color,14) if detail else ""))


def coverage(missing):
    keys=("cluster_id","node_uid","vdie_id")
    inventory=[dict(zip(keys,("A3","H001",str(i)))) for i in range(4)]
    ids=[0,1,2,2 if missing else 3]
    readings=[dict(metric=TEMP,labels=inventory[i],timestamp_ms=1000*j,value=70+j)
              for j,i in enumerate(ids)]
    result=coverage_check.check_coverage(inventory,readings,metric=TEMP,identity=keys,
                                         start_ms=0,end_ms=3000,query_status="complete")
    count=result["counts"]["observed"]
    assert count==(3 if missing else 4)
    g=[text(15,28,"主机 H001 · 同一时间窗内返回 4 条温度记录",INK,17,"start",700)]
    for j,label in enumerate(("应查设备","收到读数","覆盖情况")):
        g.append(text(16,77+74*j,label,GREY,16,"start"))
    for i,row in enumerate(result["resources"]):
        x=113+154*i
        values=[str(r["value"])+" ℃" for r in readings if r["labels"]==inventory[i]]
        color=GREEN if row["status"]=="observed" else AMBER
        g.extend([box(x,47,140,49,f"NPU {i}"),line(x+70,96,x+70,121),
                  box(x,121,140,49,"、".join(values) or "无读数",color=color if not values else GREY),
                  line(x+70,170,x+70,195),box(x,195,140,49,"已观测" if values else "缺测",color=color)])
    g.append(text(370,279,"按集群、主机和设备标识匹配，每个对象只计一次。"))
    return case("".join(g),f"4 条记录覆盖 {count} 张目标卡。","warn" if missing else "",
                f"覆盖 {count} / 4 张卡",
                "NPU 2 返回两次，NPU 3 没有读数。即使记录总数等于设备数，仍有<b>一张卡缺测</b>。" if missing else
                "四张卡在窗口内各有一条有效记录，可以继续检查样本间隔和数量。",
                "覆盖只说明有读数。若查询被截断，未返回的对象要标明截断原因。")


ECC = policy.BY_KEY["ecc_double_total"].official


def counter_rule(values):
    points=[dict(timestamp_ms=i*10000,value=v) for i,v in enumerate(values)]
    return rules._inspect(ECC,dict(cluster_id="A3",node_uid="H001",vdie_id="0"),points,0,40000,12000)


def counter(reset):
    values=[12,12,14,1 if reset else 15,2 if reset else 15]
    result=counter_rule(values)
    assert result["reason"]==("counter_decreased" if reset else "errors_increased")
    if not reset:
        assert result["evidence"]["delta"]==3 and result["evidence"]["interval_delta"]==1
    g=[text(14,25,"HBM 双比特 ECC 累计错误数",INK,17,"start",700)]
    for tick in (0,5,10,15):
        y=211-10*tick
        g.extend([line(52,y,710,y),text(32,y+5,tick)])
    for i,v in enumerate(values):
        x,y=74+i*151,211-v*10
        diff=v-values[i-1] if i else 0
        color=AMBER if diff<0 else RED if diff else GREEN
        if i:
            g.append(line(x-151,211-values[i-1]*10,x,y,color,"6 5" if diff<0 else "",3))
            g.append(box(x-123,250,95,36,"回退" if diff<0 else f"+{diff}",color=color))
        g.extend([f'<circle cx="{x}" cy="{y}" r="6" fill="{color}" stroke="white" stroke-width="2"/>',
                  text(x,y-12,v,color,17,weight=700),text(x,234,f"{10*i} 秒")])
    return case("".join(g),f"累计错误计数依次为 {values}。","warn" if reset else "hit",
                "计数回退，增量未决" if reset else "新增 3 次错误，记录直接信号",
                "第 30 秒从 14 回退到 1。可能发生重置，整窗增量无法可靠计算。不能用末值减首值，也不能只把正增量相加。" if reset else
                "第 20 秒读到新增 2 次，第 30 秒又新增 1 次。全窗净增 <b>15 − 12 = 3</b>。最后一次增长发生在第 20～30 秒之间。",
                "错误计数上升说明窗口内出现过事件。末尾计数持平时，不能据此断言故障仍在持续。")


def reference(duplicate):
    series=[dict(timestamp_ms=i*10000,value=70) for i in range(60)]
    if duplicate:
        series.insert(59,dict(timestamp_ms=581000,value=71))
    spec=dict(from_ms=0,until_ms=590000,period_ms=10000,tolerance_ms=1000,exclude=[])
    windows=references.history(TEMP,[series],spec,3,12000)
    n=len(windows)
    assert n==(19 if duplicate else 20)
    g=[text(14,23,"自动回查 · 放大最后一个三点窗口",INK,17,"start",700)]
    for i,t in enumerate((570,580,590)):
        x=124+i*246
        clash=i==1 and duplicate
        color=AMBER if clash else GREEN
        g.extend([box(x-106,43,212,72,f"第 {t} 秒",f"允许 {t-1}～{t+1} 秒",INK),
                  line(x,115,x,142),box(x-106,142,212,66,"580 秒、581 秒" if clash else f"{t} 秒",
                                       "两个读数落入同一槽" if clash else "唯一有效读数",color)])
    g.append(text(14,239,"可用历史窗",INK,16,"start",700))
    for i in range(20):
        color=GREEN if i<n else AMBER
        g.append(f'<rect x="{14+36*i}" y="251" width="31" height="32" rx="4" fill="{TINT[color]}"/>')
        g.append(text(29+36*i,273,str(i+1) if i<n else "×",color,14,weight=700))
    return case("".join(g),f"20 个三点窗中有 {n} 个可用。","warn" if duplicate else "",
                f"{n} 个有效窗，"+("历史不足" if duplicate else "达到历史数量要求"),
                "580 秒和 581 秒都落在第 2 个时间槽。系统舍弃整个三点窗，剩下 <b>19 个有效窗</b>，双基线比较未决。" if duplicate else
                "每个时间槽都只有一个读数。最后一窗和前 19 窗全部保留，达到 20 窗最低要求。还需核对同类对象数量。",
                "也可预填已核实健康、身份和负载匹配的历史。两种来源都要先确认可比性。")


def ledger(scenario):
    signal=scenario!="stale"
    complete=scenario!="partial"
    rule=counter_rule([12,12,14,15,15])
    row=dict(status="observed",last_sample_ms=40000)
    if signal:
        row["rule"]=rule
    else:
        row["threshold"]=policy.threshold(dict(op="gt",limit=80,consecutive=3),TEMP,
            {"_tail":list(zip((20000,30000,40000),TAIL))},True,12000,60000)
        assert row["threshold"]["reason"]=="stale_sample"
    entry=dict(metric=ECC if signal else TEMP,query_status="complete" if complete else "truncated",reason="")
    status,reason,_,_=metric_audit.decide(dict(end_ms=60000,max_gap_ms=12000),entry,row,None)
    assert (status,reason)=={"signal":("signal","errors_increased"),"partial":("unknown","unverified_query"),
                             "stale":("unknown","stale_or_discontinuous")}[scenario]
    stages=[("查询完整性","完整" if complete else "结果截断",GREEN if complete else AMBER),
            ("窗口直接信号","有 ECC 增量" if signal else "无",RED if signal else INK),
            ("采样时效","20 秒 > 12 秒",AMBER),
            ("普通候选","温度超过门限",INK)]
    stop={"signal":1,"partial":0,"stale":2}[scenario]
    g=[text(14,26,"本例的判定顺序",INK,17,"start",700)]
    for i,(title,note,color) in enumerate(stages):
        x=10+i*188
        if i:
            g.append(text(x-12,112,"→",GREY,18))
        g.append(box(x,60,164,90,title,note if i<=stop else "不再判断",color if i<=stop else GREY))
        if i==stop:
            g.append(line(x+82,150,x+82,193,color,width=2))
            g.append(text(x+82,188,"▼",color))
            g.append(box(x,195,164,50,"直接信号" if status=="signal" else "未决",color=color))
    g.append(text(370,280,"每行台账保留一个主判定，图中只展开本例涉及的分支。"))
    title,body={"signal":("保留窗口内的 ECC 事件","查回的记录完整。尽管最后一次上报距窗末已有 20 秒，已记录的错误增量仍作为直接信号保留。"),
                "partial":("查询截断，判为未决","即使返回的片段中出现计数增长，查询完整性也要先通过。这里不会把片段直接写成已确认的信号。"),
                "stale":("温度样本陈旧，判为未决","三次温度读数都高于 80 ℃。末点距离窗末 20 秒，超过允许的 12 秒，不能用这批旧读数推断当前仍超限。")}[scenario]
    return case("".join(g),title,"hit" if status=="signal" else "warn",title,body,
                "完整流程还包括厂商条件、双基线和窗内变化。若没有任何读数，台账记录未判定。")


def log_bucket(ids, planned=0, gap=False, requests=100):
    origins=Counter(ids)
    actual=dict(doc_count=len(ids),origins=dict(buckets=[dict(key=k,doc_count=v) for k,v in origins.items()],
                sum_other_doc_count=0,doc_count_error_upper_bound=0),first={"value":1},last={"value":2},
                sample={"hits":{"hits":[{"_index":"demo","_id":"ref-1"}]}})
    return dict(doc_count=len(ids)+planned,heartbeat0={"doc_count":1},heartbeat1={"doc_count":int(not gap)},
                heartbeat2={"doc_count":1},requests={"doc_count":requests},
                r0=dict(actual=actual,planned={"doc_count":planned},doc_count=len(ids)+planned))


def dedup(gap):
    parsed=log_scan.parse(log_bucket(["E01","E01","E02"],1,gap),dict(verified=True,index="demo"),{},0,0,10)
    if gap:
        assert parsed==dict(issue="stream_gap")
    else:
        assert parsed["count"]==2 and parsed["forwarded"]==parsed["excluded"]==1
    g=[text(15,28,"同一对象、同一规则 · 三段日志心跳",INK,17,"start",700)]
    for i,part in enumerate(("前段","中段","后段")):
        missing=gap and i==1
        g.append(box(16+i*241,45,226,42,part+("缺失" if missing else "有心跳"),color=AMBER if missing else GREEN))
    for i,(title,note) in enumerate([("E01","原始记录"),("E01","转发副本"),("E02","另一事件"),("E03","计划操作")]):
        g.append(box(16+i*180,109,166,64,title,note,GREY if gap or i in (1,3) else INK))
    g.append(text(370,202,"↓",GREY,22))
    g.append(box(16,217,708,62,"心跳不完整，停止计数" if gap else "4 条匹配记录 − 1 条计划操作 − 1 条副本 = 2 个事件",
                 color=AMBER if gap else GREEN))
    return case("".join(g),"日志按原始 ID 去重，心跳缺失时未决。" if gap else "四条记录保留两个事件。",
                "warn" if gap else "", "日志流有缺口" if gap else "保留 2 个独立事件",
                "中段未收到心跳，无法确认该段日志是否完整。即使看到了 4 条记录，本窗口也要标为<b>未决</b>。" if gap else
                "E03 属于计划操作，排除。两条 E01 的原始事件 ID 一致，合并成一次。最终保留 <b>E01 和 E02</b>。",
                "短语或错误码先匹配，原始 ID 再用于去重。若 ID 缺失、冲突或聚合被截断，也不能给出可靠次数。")


def frequency(count):
    spec=dict(unit="per_request",factor=3,min_delta=.03,min_count=3,min_history=3,min_peers=2,min_requests=5)
    rule=dict(rate=spec)
    record=log_scan.parse(log_bucket([f"r{i}" for i in range(count)]),dict(verified=True,index="demo"),rule,0,0,10)
    target=dict.fromkeys(log_scan.COHORT,"same")
    record["target"]=dict(target,uid="H001")
    others=dict(H001=record["rate"],H002=.01,H003=.02,H004=.03)
    peers={tuple(target.values()):(others,sorted(others.values()))}
    decision=log_scan._judge(record,rule,{i:dict(rate=.01) for i in (1,2,3)},peers)
    assert decision=={5:"history_only",6:"candidate",12:"candidate"}[count]
    g=[text(14,25,"每 100 次请求的重试事件数",INK,17,"start",700)]
    def x(v):
        return 156+v*42
    for tick in range(0,13,2):
        g.extend([line(x(tick),56,x(tick),250),text(x(tick),276,tick)])
    for i,(name,key) in enumerate([("自身历史","history_median"),("同类主机","peer_median")]):
        y=90+i*101
        base=round(100*record[key])
        limit=max(base*3,base+3)
        color=RED if count>=limit else GREEN
        g.extend([text(14,y-2,name,INK,17,"start",700),text(14,y+23,f"基线 {base} 次",GREY,15,"start"),
                  f'<rect x="156" y="{y-9}" width="{42*count}" height="22" rx="5" fill="{color}"/>',
                  line(x(limit),y-26,x(limit),y+30,INK,"4 3",2),text(x(limit),y-32,f"门限 {limit}",INK,15,weight=700),
                  text(709,y+8,f"{count} 次",color,16,"middle",700)])
    title={"candidate":"两侧都达到门限","history_only":"仅达到历史门限"}[decision]
    return case("".join(g),f"当窗 {count} 次，历史门限 4 次，同类门限 6 次。","hit" if decision=="candidate" else "",
                title, f"100 次请求中，去重后有 <b>{count} 次重试</b>。"+{
                    12:"同时超过 4 次和 6 次，列为频率候选。",
                    6:"恰好达到同类门限。频率判断允许相等，仍列为候选。",
                    5:"达到历史门限，但低于同类门限。只记录单侧偏高，不列双侧候选。"}[count],
                "两侧分别取基线的 3 倍与基线加 3 次中的较大值。历史取 3 和 4 中的 4，同类取 6 和 5 中的 6。")


def render():
    examples=[
        ("A1","输入与覆盖核验","收到了 4 条记录，就查全了 4 张卡吗？","只改变最后一条记录的设备标识。先按独立库存逐卡核对，再计算覆盖数量。",
         [("四张卡各有读数",coverage(False)),("一张重复，一张缺测",coverage(True))]),
        ("A2","直接信号与计数增量","累计错误数变化了，窗口内新增了几次？","查看同一张卡每 10 秒上报的累计值。先检查计数是否回退，再计算新增次数。",
         [("正常累加",counter(False)),("计数器回退",counter(True))]),
        ("A3","连续阈值","一次高温就会触发吗？","假设现场设定的温度门限为 80 ℃。窗口末尾连续 3 个采样点都要高于门限。",
         [("末三点全部超限",threshold(83)),("中间一点等于门限",threshold(80))]),
        ("A4","窗内变化","没有固定门限，怎样发现温度持续偏高？","先用本窗口最早的 20 点确定参考范围，再看后续是否连续 3 点越过同一侧边界。",
         [("连续越界后恢复",shift(83)),("中途回落",shift(72))]),
        ("A5","历史纵比与同类横比","只有这张卡比平时热吗？","把同样的三次读数分别与自身健康历史、同负载的其他主机对照。切换场景时只改变同伴的读数。",
         [("同伴保持原水平",compare(73)),("同伴也升温",compare(80))]),
        ("A6","基线输入与时间对齐","多收到一个点，为什么反而少了一个有效窗口？","历史基线可预填或自动回查。这里演示自动回查，采样周期 10 秒，每个时刻允许前后偏差 1 秒。",
         [("每个时刻一个点",reference(False)),("同一时刻多出一个点",reference(True))]),
        ("A7","最终台账判定","最后一次采样已经过时，哪些证据还能保留？","假设最后一个读数在第 40 秒，窗口在第 60 秒结束。允许的最大间隔为 12 秒。沿图从左向右看哪一步决定结果。",
         [("ECC 增量",ledger("signal")),("同一查询被截断",ledger("partial")),("只有温度超限",ledger("stale"))]),
        ("A8","日志匹配与去重","原始日志和转发副本会被算两次吗？","对同一个目标、同一条规则，先核对日志流完整性，再排除计划操作并按原始事件 ID 去重。",
         [("三段心跳完整",dedup(False)),("中段心跳缺失",dedup(True))]),
        ("A9","日志频率双侧判断","重试次数变多，什么时候需要复核？","两条色带表示同一窗口的实际重试次数，虚线分别是历史门限和同类门限。假设历史、同伴、请求量和最低次数均满足要求。",
         [("12 次重试",frequency(12)),("恰好 6 次",frequency(6)),("只有 5 次",frequency(5))])]

    blocks=[]
    for key,method,title,desc,cases in examples:
        buttons="".join(f'<button type="button" aria-pressed="{str(i==0).lower()}">{label}</button>'
                        for i,(label,_) in enumerate(cases))
        content="".join(html.replace('class="demoCase"', 'class="demoCase" hidden',1) if i else html
                        for i,(_,html) in enumerate(cases))
        blocks.append(f'''<figure class="demo" id="demo-{key}" aria-label="{method}">
<div class="demoHead"><strong>{key}　{method}</strong><a href="#entry-principle-{key}">查看规则和代码 ↓</a></div>
<h3>{title}</h3><p>{desc}</p><div class="demoTabs" hidden>{buttons}</div>
<div aria-live="polite">{content}</div></figure>''')
    return '''<div id="illustrations"><h3>九个公共算法图解</h3>
<p>切换每幅图的场景，观察输入变化如何影响结论。各图独立举例，门限与基线均为教学假设。命中候选后还要核对设备状态和作业影响。</p>'''+'<div class="demoIndex">'+''.join(f'<a href="#demo-{k}">{k}　{title}</a>' for k,title,*_ in examples)+'</div>'+''.join(blocks)+'</div>'


STYLE="""
#illustrations,.demo{scroll-margin-top:calc(var(--bar) + 12px)}
.demo{background:#fff;margin:16px 0 24px;border:1px solid #cddde3;border-radius:14px;padding:clamp(14px,2vw,28px);break-inside:avoid}
.demoHead,.demoTabs{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.demoHead{font-size:15px;color:#09685e}.demoHead a{font-size:14px}
.demo h3{font-size:clamp(19px,2vw,25px)}.demo p{margin:6px 0 14px}
.demoTabs{justify-content:flex-start;margin-bottom:12px}
.demoTabs button{background:white;color:#285166;border-color:#bfd2da;padding:6px 14px;font-size:15px}
.demoTabs button[aria-pressed=true]{background:#12556a;color:white;border-color:#12556a}
.demoCase{display:grid;grid-template-columns:minmax(0,2.2fr) minmax(240px,1fr);align-items:center;gap:22px}
.demoChart{overflow:auto}.demoChart svg{width:100%;display:block;min-width:555px}
.demoReason{padding:18px;background:#f2f7f8;border-radius:10px}
.demoVerdict{font-size:20px;color:#01685e;font-weight:750}.demoVerdict.hit{color:#a73919}.demoVerdict.warn{color:#915008}
.demoIndex{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:8px}
.demoIndex a{padding:8px 14px;border:1px solid #ccdee2;background:white;border-radius:7px;text-decoration:none}
.demoIndex a:hover{background:#ddf3ee}
@media print{.demoIndex{display:none}}
.demoNote{border-top:1px solid #cedee4;padding-top:10px;font-size:14px;color:#405e71}
@media(max-width:950px){.demoCase{grid-template-columns:100%;gap:10px}}
@media print{.demoTabs,.demoHead a{display:none}.demoChart svg{min-width:0}.demoCase{grid-template-columns:66% 32%;gap:2%}.demoReason{padding:8px}.demoNote{font-size:9pt}}
"""

SCRIPT="""
document.querySelectorAll('.demo').forEach(fig=>{
  const buttons=fig.querySelectorAll('button');
  const cases=fig.querySelectorAll('.demoCase');
  buttons.forEach((button,i)=>button.onclick=()=>{
    buttons.forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
    cases.forEach((c,j)=>c.hidden=i!==j);
  });
  fig.querySelector('.demoTabs').hidden=false;
});
"""
