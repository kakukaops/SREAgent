"use strict";
const el = id => document.getElementById(id);
const date = value => value ? new Date(value).toLocaleString("zh-CN", {hour12:false}) : "—";
const labels = {signal:"直接信号",candidate:"候选",unknown:"未决",recovery:"恢复",peer_only:"仅同类偏高",history_only:"仅历史偏高",below_limit:"未过线",
    host:"同机旁证",allocated:"分配设备",attempt:"目标尝试",cluster:"集群事实",shared:"共享资源",other:"其他作业",matched:"已匹配",unmatched:"范围内未匹配",na:"—"};
let snapshot;
el("search").value=new URLSearchParams(location.search).get("node")||"";
function table(id, header, rows) {
    const parent = el(id);
    parent.replaceChildren();
    const term = el("search").value.trim().toLowerCase();
    const entries = rows.filter(([k,r]) => (!el("kind").value || k.includes(el("kind").value)) &&
        r.join(" ").toLowerCase().includes(term));
    if (!entries.length) {parent.textContent="当前窗口及筛选条件下没有匹配记录。"; return;}
    const t = document.createElement("table");
    [header,...entries.map(x=>x[1])].forEach((cells,i)=>{
        const tr=t.insertRow();
        for (const v of cells) {
            const cell=document.createElement(i?"td":"th");
            cell.textContent=v??"—";
            tr.append(cell);
        }
    });
    parent.append(t);
}
function draw(){
    if (!snapshot) return;
    table("facts",["序号","时间","对象","归属","证据与引用","告警","复核提示"],snapshot.facts.map(f=>[
        f.evidence.map(v=>v.decision),[f.position,date(f.start_ms),f.entity,labels[f.relation],
        f.evidence.map(v=>(labels[v.decision]||v.decision)+" · "+v.name+" · "+v.ref+" #"+v.position).join(" / "),
        labels[f.alert],f.review||"—"]]));
    table("logs",["序号","首次","末次","对象","来源","规则","判定","次数","频率","告警","缺口 / 码值"],snapshot.logs.map(r=>[
        [r.decision],[r.position,date(r.start_ms),date(r.end_ms),r.entity,r.source,r.rule,labels[r.decision]||r.decision,r.count,
        r.rate==null?"—":r.rate.toFixed(3)+" "+r.unit,labels[r.alert],r.issue||r.code]]));
}
async function refresh() {
    el("reload").disabled=true;
    try {
        const response=await fetch("/api/sim-results");
        if(!response.ok) throw Error("读取失败");
        const data=await response.json();
        if(!data.snapshot) throw Error("尚无已完成的 150 秒巡检，请稍后刷新。");
        snapshot=data.snapshot;
        const s=snapshot;
        const status=!data.running?"已暂停，显示历史记录":!data.ok||Date.now()-s.end_ms>150000?"上次结果，请核实刷新状态":"最近完成";
        el("window").textContent=status+"　"+date(s.start_ms)+" — "+date(s.end_ms);
        el("summary").textContent="已取数 "+s.audit.observed+" / "+s.audit.expected+"　日志检查 "+s.log_info.checked+
            "　关联节点 "+s.joint.related_nodes+"　交叉复核 "+s.joint.cross_check_groups+" 组　告警覆盖 "+({not_configured:"未配置",partial:"不完整"}[s.joint.gaps.alerts]||"已查询");
        el("download").href="/api/sim-latest-report?end="+s.end_ms;
        el("download").hidden=false;
        draw();
    } catch(e){el("window").textContent=e.message+" 当前信息不可作为最新结果。";}
    finally{el("reload").disabled=false;}
}
el("reload").onclick=refresh;
el("kind").onchange=el("search").oninput=draw;
refresh();
