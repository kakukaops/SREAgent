"use strict";
const el = id => document.getElementById(id);
let base, validated;
let library=[], previewRows=[], page=0;
const size=10;
function metricLabel(x){
  const box=document.createElement("div"),id=document.createElement("small");
  box.textContent=x.title;id.textContent=x.metric;box.append(id);return box;
}
function draw(){
  const current=previewRows.find(x=>x.plan===el("plan").value);
  const effective=current?.effective||{};
  const q=el("search").value.toLowerCase().trim();
  const items=library.filter(x=>(el("scope").value==="all" || x.metric in effective) &&
    (!el("kind").value || el("kind").value===x.source) &&
    [x.metric,x.title,x.note,x.group,x.scope,x.definition].join(" ").toLowerCase().includes(q));
  const pages=Math.max(1,Math.ceil(items.length/size));
  page=Math.max(0,Math.min(page,pages-1));
  el("page").textContent=(page+1)+" / "+pages;
  el("matches").textContent="匹配 "+items.length+" 项 · 目录包含仅模拟和待接入项，实际覆盖取决于巡检计划与采集数据。";
  el("prev").disabled=!page;el("next").disabled=page+1>=pages;
  table("rules",["指标与标准名称","规则类型","判定方法","依据与适用条件"],
    items.slice(page*size,page*size+size).map(x=>[metricLabel(x),x.source,x.definition,x.origin+" · "+x.access+" · "+x.note]));
  if(!current){
    el("plan-info").textContent=base===validated?"暂未登记巡检计划。":"草稿待预检。";
    for(const id of ["logs","effective"])el(id).replaceChildren();
    return;
  }
  const names=Object.keys(effective);
  const auto=names.filter(k=>["内置信号","内置候选","状态与变化","窗内变化","辅助证据","双基线","厂商适配"].includes(effective[k].source)).length;
  el("plan-info").textContent=current.plan+" · "+(current.source==="synthetic"?"模拟数据":"现场登记")+" · "+names.length+
    " 个指标 · 规则库自动匹配 "+auto+" 项 · "+(validated===base?"当前登记":"预检草稿")+" · 表中展示匹配条件，查询后才能确认实际异常。";
  table("effective",["指标","采用来源","判定条件"],names.map(name=>{
    const row=library.find(x=>x.metric===name);
    return [row?metricLabel(row):name,effective[name].source,effective[name].definition];
  }));
  const item=config().plans.find(x=>x.plan.inspection_id===current.plan);
  const logs=(item?.log_scan?.sources||[]).flatMap(src=>src.rules.map(r=>[src.name,r.id,
    {signal:"事件信号",frequency:"频率候选",recovery:"恢复记录"}[r.mode],
    Object.entries(r.match).map(([k,v])=>k+"="+v).join(" · ")+(r.rate?
    " · ≥"+r.rate.min_count+" 次，≥"+r.rate.factor+" 倍，增幅 ≥"+r.rate.min_delta+"（"+r.rate.unit+"）":"")]));
  if(logs.length)table("logs",["来源","规则","结果类型","匹配条件"],logs);
  else el("logs").textContent="该计划未登记主动日志检查。";
}
function showLibrary(data){
  library=data.library;
  el("version").textContent=data.library_version;
  const kinds=[...new Set(library.map(x=>x.source))];
  select("kind",["",...kinds]);
  el("kind").options[0].textContent="全部类型";
  el("totals").replaceChildren(...["内置信号","内置候选","状态与变化","窗内变化","辅助证据"].map(k=>{
    const box=document.createElement("div"),n=document.createElement("strong");
    n.textContent=library.filter(x=>x.source===k).length;
    box.append(n,k);return box;
  }));
}
for(const id of ["kind","scope","search"]) bind(id,()=>{page=0;draw()},id==="search"?"input":"change");
bind("prev",()=>{page--;draw()});
bind("next",()=>{page++;draw()});

const note = (text, error=false) => {
  el("message").textContent=text;
  el("message").classList.toggle("bad",error);
};
function reset(){
  validated=null;previewRows=[];draw();
  el("publish").disabled=true;
  el("summary").replaceChildren();
}
async function api(action, data={}){
  const response=await fetch("/api/inspection-"+action,{
    method:"POST", headers:{"Content-Type":"application/json"},
    body:JSON.stringify(data)
  });
  const result=await response.json();
  if(!response.ok) throw Error(result.error || "请求失败");
  return result;
}
function bind(id, fn, event="click"){
  el(id).addEventListener(event, async()=>{
    try{await fn()}catch(e){note(e.message,true);el("message").scrollIntoView({block:"center"})}
  });
}
function table(target, headings, rows){
  const t=document.createElement("table");
  [headings,...rows].forEach((items,i)=>{
    const tr=t.insertRow();
    items.forEach(value=>{
      const cell=document.createElement(i?"td":"th");
      if(value instanceof Node)cell.append(value);
      else cell.textContent=value;
      tr.append(cell);
    });
  });
  el(target).replaceChildren(t);
}
function select(id, names){
  const old=el(id).value;
  el(id).replaceChildren(...names.map(n=>new Option(n,n)));
  if(names.includes(old))el(id).value=old;
}
function config(){return JSON.parse(el("json").value)}
function plan(c){return c.plans.find(x=>x.plan.inspection_id===el("plan").value)?.plan}
function metrics(){
  const p=plan(config());
  const site=el("level").value==="site";
  const names=new Set(p?.groups.flatMap(g=>g.metrics)||[]);
  select("metric",library.filter(x=>x.threshold && (site||names.has(x.metric))).map(x=>x.metric));
  el("knowledge").disabled=site;
  if(site){el("revision").value=config().site_policy?.revision||"";values();return;}
  el("revision").value=p?.policy?.revision || "";
  values();
}
function values(){
  const c=config(), name=el("metric").value;
  const r=plan(c)?.policy?.thresholds?.[name];
  const entry=(el("level").value==="plan" && r)||c.site_policy?.thresholds?.[name]||library.find(x=>x.metric===name)?.default;
  el("op").value=entry?.op || "ge";
  el("limit").value=entry?.limit ?? "";
  el("samples").value=entry?.consecutive || 1;
}
function parse(){
  select("plan",config().plans.map(x=>x.plan.inspection_id));
  metrics();
}
function update(fn){
  const c=config(), p=plan(c);
  if(!el("revision").value.trim())throw Error("请填写新策略版本");
  let policy;
  if(el("level").value==="site")policy=c.site_policy??={thresholds:{}};
  else {if(!p)throw Error("请选择计划");policy=p.policy??={};}
  policy.revision=el("revision").value.trim();
  fn(policy);
  reset();
  el("json").value=JSON.stringify(c,null,2);
  note("已更新本地草稿，请预检。");
}
async function read(revision){
  const data=await api("read",{revision});
  base=data.base;showLibrary(data);
  reset();
  el("json").value=data.content;
  parse();
  await preview();
  note((revision?"载入历史草稿 "+revision.slice(0,12)+" · ":"")+"当前版本 "+base.slice(0,12));
  table("history",["时间","变更说明","原版","发布版"],data.changes.map(([ts,from,to,reason])=>{
    const load=v=>{
      const button=document.createElement("button");
      button.className="light";
      button.textContent=v.slice(0,12);
      button.onclick=()=>read(v).catch(e=>note(e.message,true));
      return button;
    };
    return [new Date(ts*1000).toLocaleString(),reason,load(from),load(to)];
  }));
}
bind("read",()=>read());
bind("file",async()=>{reset();el("json").value=await el("file").files[0].text();parse();note("已导入草稿。")},"change");
bind("parse",parse);
bind("plan",()=>{metrics();page=0;draw()},"change");
bind("level",metrics,"change");
bind("metric",values,"change");
bind("json",reset,"input");
bind("threshold",()=>update(p=>{
  if(!el("limit").value || !el("metric").value)throw Error("请输入指标和阈值");
  p.thresholds ??= {};
  p.thresholds[el("metric").value]={op:el("op").value,limit:Number(el("limit").value),consecutive:Number(el("samples").value)};
}));
bind("inherit",()=>{update(p=>{if(p.thresholds)delete p.thresholds[el("metric").value];});values();});
bind("knowledge",()=>update(p=>{
  const record={code_family:el("family").value,code:el("code").value,product_version:el("product").value,check:el("check").value};
  p.knowledge ??= [];
  p.knowledge=p.knowledge.filter(x=>!["code_family","code","product_version"].every(k=>x[k]===record[k]));
  p.knowledge.push(record);
}));
async function preview(){
  reset();
  if(!base)throw Error("请先读取当前版本");
  const content=el("json").value;
  const result=await api("preview",{base,content});
  if(el("json").value!==content)return;
  validated=result.revision;previewRows=result.preview;draw();
  table("summary",["计划","授权用户","来源与数据源","预估请求 / 上限 (Prom · ES)","告警请求上限","日志检查 / ES 追加请求","策略 / 阈值 / 知识","预计缺口"],
    result.preview.map(x=>[x.plan,x.users.join("、"),x.source+" / "+(typeof x.datasource==="object"?JSON.stringify(x.datasource):x.datasource),
      x.metrics+"/"+x.caps[0]+" · "+x.logs+"/"+x.caps[1],x.coverage.alert_request_cap ?? "未配置",(x.coverage.log_targets_rules || 0)+" / "+(x.coverage.log_queries || 0),(x.policy || "—")+" / "+x.thresholds+" / "+x.knowledge,
      Object.entries(x.coverage).filter(([k])=>["unplanned","unmapped","over_budget","logs_unmapped","logs_over_budget","log_request_shortfall"].includes(k)).map(([k,v])=>k+" "+v).join(" · ") || ("expected_pairs" in x.coverage?"无静态缺口":"仅核对计划")]));
  el("publish").disabled=base===validated;
  note("预检完成 · "+validated.slice(0,12));
}
bind("preview",preview);
bind("publish",async()=>{
  if(!validated || !el("reason").value.trim())throw Error("请先预检并填写发布说明");
  el("publish").disabled=true;
  await api("publish",{base,revision:validated,content:el("json").value,reason:el("reason").value});
  await read();
  el("reason").value="";
  note("已发布版本 "+base.slice(0,12));
});

read().catch(e=>note(e.message,true));
