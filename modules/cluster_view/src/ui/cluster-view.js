"use strict";
const $=id=>document.getElementById(id);
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const glyph={bad:"！",pending:"◇",impact:"△",gap:"? ",child:"↳"};
const labels={bad:"直接异常",pending:"待核实",impact:"受影响",gap:"缺证",child:"卡级标记"};
const names={sio:"SIO 模组内互联",roce_access:"RoCE 接入",roce_uplink:"RoCE 上联",hccs_electrical:"灵衢电链",hccs_optical:"灵衢光链"};
const fmt=t=>t?new Date(t).toLocaleString("zh-CN",{hour12:false}):"—";
const unique=a=>[...new Set(a)];
const button=(action,value,text,cls="",title=text)=>'<button class="'+cls+'" data-'+action+'="'+esc(value)+'" title="'+esc(title)+'">'+esc(text)+'</button>';
const opt=(id,name,value)=>'<option value="'+esc(id)+'"'+(value===id?" selected":"")+'>'+esc(name)+'</option>';
const hint=s=>'<div class="hint">'+esc(s)+'</div>';
let topol,state,mode="live",view="stack",pod="",node="",chosen="",plane=4,detail=null;
let filter="",page=0,offset=0,request=0,selection=0,routeToken=0,failures=0,timer,last="",revision="";
let routeNet="roce",from,to,routeResult=null;
let chipIndex,byNode,byHost,ordered,items=[],marks=new Map(),edgeMap=new Map();
async function api(path,args={}){
  const query=new URLSearchParams(args);
  if(topol) query.set("version",topol.topology_version);
  const r=await fetch("api/cluster-view/"+path+"?"+query,{cache:"no-store",signal:AbortSignal.timeout(12000)});
  if(r.status===409){location.reload();throw Error("拓扑已变更")}
  if(!r.ok)throw Error("查询失败 · "+r.status);
  return r.json();
}
function error(s){$("error").hidden=!s;$("error").textContent=s}
function mark(id,kind){
  if(!id)return;
  marks.set(id,highest([kind,marks.get(id)]));
}
function kind(id){return marks.get(id)||""}
function tile(id,text,action="obj",cls=""){
  const k=kind(id);
  return button(action,id,(glyph[k]||"")+text,k+" "+cls+(chosen===id?" selected":""),id+(k?" · "+labels[k]:""));
}
function short(id){
  const chip=chipIndex.get(id);
  if(chip)return chip.pod+" · P"+(chip.plane-1)+" · L2["+chip.index+"]";
  if(byNode.has(id))return byNode.get(id).slot+" · "+id;
  const [host,part,die]=id.split("/");
  if(die==="optic"&&byHost.has(host))return byHost.get(host).slot+" / "+part+" / 400G 光模块";
  if(die?.startsWith("die-")&&byHost.has(host))return byHost.get(host).slot+" / "+part+" / "+die;
  if(byHost.has(host))return byHost.get(host).slot+" / "+(part?.startsWith("l1-p")?"L1["+(Number(part.slice(4))-1)+"]":part);
  if(id.includes("/l2-p"))return host+" · 模拟分组 "+id.split("cage").pop();
  return id.replace("sim-roce-spine-","Spine ").replace("A3-","域 ").replace("-leaf-"," · Leaf ");
}
function project(){
  items=state?.items||[];marks.clear();edgeMap.clear();
  for(const it of items){
    if(it.edge)edgeMap.set(it.obj,it.edge);
    mark(it.obj,it.kind);
    if(it.obj?.endsWith("/optic"))mark(it.obj.slice(0,-6),it.kind);
    const die=it.edge?.left.device||it.obj;
    if(die?.includes("/die-")){
      mark(die,it.kind);mark(die.split("/die-")[0],it.kind);
      mark(it.node,it.kind==="bad"?"child":it.kind);
    }
    mark(it.pod,it.kind);
    // A card marker rolls up as a child, never as a host failure.
    if(it.node&&it.obj&&!edgeMap.has(it.obj)&&it.obj.includes("/npu-"))mark(it.node,"child");
  }
}
function group(it){return !it.obj?"missing":it.kind==="bad"?(edgeMap.has(it.obj)?"link":"device"):it.kind}
function summary(){
  const options={device:mode==="live"?"设备注入点":"设备信号",link:"异常链路",pending:"待核实",impact:"受影响",gap:"缺证对象",missing:"未定位证据"};
  $("summary").innerHTML=Object.entries(options).map(([k,name])=>{
    const rows=items.filter(x=>group(x)===k);
    const n=k==="missing"?rows.length:unique(rows.map(x=>x.obj)).length;
    const cls=n?(["device","link"].includes(k)?"bad":k==="missing"?"gap":k):"";
    return '<button data-filter="'+k+'" class="'+cls+(filter===k?" selected":"")+'">'+name+'<b>'+n+'</b></button>';
  }).join("");
  const active=mode==="live"&&state?.running&&(state.target||state.scene!=="healthy");
  $("focusBar").hidden=!active;
  $("focusBar").innerHTML=active?(state.target?button("obj",state.target,"定位目标","text")+esc(state.target):"预设场景")+
    (state.target&&state.scene!=="healthy"?button("inject","recover","恢复并保留采样"):"")+
    button("inject","release",state.target?"恢复并结束选点":"恢复健康"):"";
  $("refresh").hidden=mode==="file";
  $("title").textContent=state?(mode==="live"?(state.running?"运行中 · ":"已暂停 · "):"")+state.title:"读取中…";
  $("stamp").textContent=mode!=="live"?(state?.end?fmt(state.start)+" — "+fmt(state.end)+" · "+(state.coverage==="complete"?"完整覆盖":"覆盖受限"):"只读已发布结果，不会自动巡检"):
    (state?.since?"场景切换 "+fmt(state.since)+" · ":"")+"最后读取 "+last;
  $("foot").textContent="H 为布线位置号，悬停查看原节点 ID · "+topol.links.toLocaleString()+" 条卡级逻辑链路 · "+topol.sampled.toLocaleString()+" 个采样交换端口 · 未着色仅表示未标记，不代表健康。"+(mode==="live"?"场景预设位置不作为诊断证据。":"统计按类型去重，同一对象可能有多类证据。");
}
function list(){
  const rows=items.filter(it=>!filter||group(it)===filter);
  const slice=rows.slice(page,page+16);
  $("list").innerHTML='<div class="flex"><b class="grow">对象与证据 · '+rows.length+'</b>'+button("filter","","全部","text")+'</div>'+
    slice.map(it=>{
      const name=it.obj?(edgeMap.has(it.obj)?names[edgeMap.get(it.obj).segment]:short(it.obj)):it.entity||"未定位";
      return '<button class="entry '+it.kind+'" data-item="'+items.indexOf(it)+'"><b>'+glyph[it.kind]+esc(name)+'</b><span>'+esc(it.text)+'</span><small>'+esc(it.ref||it.endpoint?.join(" / ")||labels[it.kind])+'</small></button>';
    }).join("")+(!rows.length?hint(filter?"该分类暂无记录":mode==="live"?"本场景没有标记。可在故障模拟页切换场景。":"暂无可映射证据，请核对报告时间和覆盖范围。"):"")+
    (page?button("page",page-16,"上一页"):"")+(rows.length>page+16?button("page",page+16,"下一页"):"");
}
function overview(){
  const pods=unique(topol.nodes.map(n=>n.pod));
  const roce=view==="roce";
  let out=roce?'<div class="spines">'+topol.spines.map(s=>tile(s,short(s).toUpperCase())).join("")+'</div>'+wires(pods):
    '<p class="note">灵衢网络仅在各超节点内互联。选择平面或服务器查看光链与电链。</p>';
  out+='<div class="pods">'+pods.map(p=>{
    const hosts=ordered.filter(n=>n.pod===p);
    const leaves=unique(hosts.map(n=>n.leaf));
    const switches=roce?leaves.map(l=>tile(l,l.slice(-2))).join(""):Array.from({length:7},(_,i)=>{
      const k=planeMark(p,i+1);return button("plane",p+"_"+(i+1),(glyph[k]||"")+"P"+i,k);
    }).join("");
    const count=unique(items.filter(x=>x.pod===p&&x.obj).map(x=>x.obj)).length;
    return '<div class="pod">'+tile(p,"超节点 "+p.slice(-2),"pod","fabric")+hint(hosts.length+" 台 · "+hosts.length*8+" 卡 · "+count+" 标记")+
      (roce?aggregateButtons(p):"")+'<b>'+(roce?"Leaf 交换机":"灵衢平面")+'</b><div class="hosts">'+switches+'</div><div class="hint">↓ 服务器 · 位置号</div><div class="hosts">'+hosts.map(n=>tile(n.id,n.slot,"node")).join("")+'</div></div>';
  }).join("")+'</div>';
  return out;
}
function dieMap(){
  if(!detail?.optic)return "";
  const pair=detail.dies||detail.pair;
  const d=pair[0];
  const rail=mode==="live"&&state?.scene==="roce-link"&&state.items.length===4&&state.target?.includes("/die-");
  const migration=rail&&state.items.some(it=>(it.edge?.left.device||it.obj)?.startsWith(d.card+"/"))?
    '<div class="railNotice"><b>模拟借轨 · 双端同步切换</b>'+
    hint("原口 144 → 0 Gbit/s，备用口 144 → 176 Gbit/s。对端原口仍健康。")+
    state.items.map(it=>tile(it.edge?.left.device||it.obj,short(it.edge?.left.device||it.obj))).join("")+'</div>':"";
  const optic=detail.optic;
  const leaves=unique(pair.map(x=>x.leaf));
  const body=pair.map(x=>'<div class="dieCol">'+
    tile(x.roce,"逻辑口 "+x.index+" · 200G")+
    '<small>参数面 IP　<code>'+esc(x.parameter_ip)+'</code></small>'+
    '<small>↕ '+esc(short(x.leaf))+' / '+esc(x.roce.split(":").pop())+'</small>'+
    tile(x.id,"Die "+x.index+" · Phy-ID "+x.phy)+
    '<small>↓ 7 × 28 GB/s</small><div class="ubplanes">'+
    Object.entries(x.ub).map(([p,k])=>tile(k,"P"+(Number(p)-1))).join("")+'</div></div>').join("");
  const down=mode==="live"&&state?.scene==="module-down"&&state.target===optic.id;
  return '<section class="dieBox"><div class="flex">'+tile(d.card,"NPU "+optic.slot)+
    hint("1 个物理光模块 · 2 个逻辑口 · 2 个模拟参数面 IP")+'</div>'+migration+
    '<div class="center">'+leaves.map(x=>tile(x,short(x))).join("")+'</div>'+
    '<div class="sharedOptic">'+tile(optic.id,"400G 共享光模块 · "+optic.serial)+
    hint(down?"模块离位 · 双口均中断 · 同卡借轨不可用":(leaves.length>1?"对端分接，服务器侧仍共用一个模块":"双通道共用一个服务器侧面板口"))+
    '</div><div class="opticFork"></div><div class="diePair">'+body+'</div>'+
    '<div class="center">'+tile(d.sio,"Die 0 ⇄ SIO ⇄ Die 1")+
    (detail.die?tile(detail.die.backup,"切换到另一 Die"):"")+'</div>'+
    hint("上方为 RoCE，底部 P0～P6 对应板载 L1。每 Die 灵衢 196 GB/s。")+'</section>';
}
function server(){
  const n=byNode.get(node);
  const sw=view==="ub"?n.host+"/l1-p"+plane:n.leaf;
  const lower=view==="stack"?'<div class="server-ub"><b>灵衢 · 板载 L1</b><div class="ubplanes">'+
    unique(topol.chips.filter(c=>c.pod===n.pod).map(c=>c.plane)).map(p=>tile(n.host+"/l1-p"+p,"P"+(p-1))).join("")+'</div></div>':"";
  return '<h2>'+esc(short(n.id))+'</h2>'+hint(n.host)+(detail?.optic?"":'<div class="center">'+tile(sw,(view==="stack"?"RoCE · ":"")+short(sw),"obj","fabric")+hint("↕ "+(view==="ub"?"P"+(plane-1)+" · 板载电连接":"RoCE 接入"))+'</div>')+'<div class="cards">'+
    Array.from({length:8},(_,i)=>tile(n.host+"/npu-"+i,"NPU "+i)).join("")+'</div>'+dieMap()+lower+'<h3>主机资源证据</h3><div class="grid">'+
    [["CPU",/cpu|load1/i],["内存",/memory|oom|内存/i],["磁盘",/disk|io_|磁盘|挂载|nfs/i],["网卡",/network|eth0|网卡/i]].map(([name,re])=>{
      const matches=items.filter(it=>it.obj===node&&re.test(it.text));
      return matches.length?button("item",items.indexOf(matches[0]),name+" · "+matches.length+" 项",matches[0].kind):'<div class="note">'+name+' · 无标记</div>';
    }).join("")+'</div>'+hint("资源仅列现有证据。选中单卡查看接入端点，使用通信路径比较两张卡。");
}
function renderMap(){
  for(const k of ["live","inspection","stack","roce","ub","route"])$(k).setAttribute("aria-pressed",String(k===view||k===mode));
  $("plane").hidden=view!=="ub"&&!(view==="route"&&routeNet==="ub");
  $("plane").value=String(plane);
  $("crumb").hidden=view==="stack"&&!node;
  $("crumb").innerHTML=button("home","","集群总览","text")+(view==="route"?" / 双端通信":(pod?" / "+button("pod",pod,pod,"text"):"")+(node?" / "+esc(node):""));
  $("map").innerHTML=view==="stack"&&!node?layeredOverview():view==="route"?routes():focusGraph?adjacency(focusGraph):node?server():pod?domain():overview();
}
function owner(id){
  return byHost.get(id.split("/")[0])||byNode.get(id);
}
function selectHost(oldId,n){
  return byNode.has(oldId)?n.id:n.host+oldId.slice(oldId.indexOf("/"));
}
function sameDomain(){
  const src=owner(from);
  const peer=ordered.find(n=>n.logical===src.logical&&n.id!==src.id);
  if(peer)to=selectHost(to,peer);
}
function picker(side,id){
  const n=owner(id);
  return '<select id="'+side+'" aria-label="'+(side==="from"?"起点":"终点")+'">'+ordered.map(x=>opt(x.id,x.logical.replace("/group-"," G")+" / "+x.slot+" · "+x.id,n.id)).join("")+'</select><select id="'+side+'Card" aria-label="卡号">'+opt(n.id,"整机",id)+Array.from({length:8},(_,i)=>[["","汇总"],["/die-0","Die 0"],["/die-1","Die 1"]].map(([suffix,label])=>opt(n.host+"/npu-"+i+suffix,"NPU "+i+" · "+label,id)).join("")).join("")+'</select>';
}
function routes(){
  let s='<div class="flex"><select id="net" aria-label="路径网络">'+opt("roce","RoCE",routeNet)+opt("ub","灵衢",routeNet)+'</select>'+picker("from",from)+' → '+picker("to",to)+button("go","","查找路径","fabric")+'</div>';
  if(!routeResult)return s+hint("选择整机查看接入范围，两端选择 Die 查看物理路径。");
  const r=routeResult;
  s+=hint(r.note+(r.paths.length?" · "+r.paths.length+" 条候选":""));
  if(routeNet==="ub"&&owner(from).logical!==owner(to).logical)
    s+=button("peer","","选择同逻辑组的另一台服务器","fabric");
  if(r.access)s+='<details'+(r.paths.length?"":" open")+'><summary>接入端口 · '+r.access.length+'</summary><div class="grid">'+r.access.map(e=>tile(e.id,short(e.left.device))).join("")+'</div></details>';
  return s+r.paths.map((row,i)=>{
    const path=mode==="live"&&!state?.target&&state?.scene==="switch-fault"&&row.some(e=>edgeMap.has(e.id)&&e.segment==="roce_uplink")&&from===topol.nodes[0].host+"/npu-0"&&to===topol.nodes[3].host+"/npu-0";
    let line=tile(r.start||from,short(r.start||from));
    const chip=row.find(e=>e.right.chip)?.right.chip;
    row.forEach((e,j)=>{
      const end=j<(r.forward??row.length/2)?e.right:e.left;
      line+=routeSegment(e,j<(r.forward??row.length/2))+endpointButton(end);
    });
    return '<div class="hint">'+(path?"模拟预设方向":"候选 "+(i+1))+(chip?" · P"+(plane-1)+" · L2["+(chip-1)+"]":"")+'</div><div class="flow">'+line+'</div><div class="samples">'+row.map((e,j)=>tile(e.id,(j+1)+' · '+coverage(e))).join('')+'</div>';
  }).join("");
}
function injectionControls(){
  const actions=Object.entries(detail.scenes).map(([key,title])=>opt(key,title,state.target===chosen?state.scene:"")).join("");
  return '<div class="inject"><b>选点仿真 · 仅合成数据</b><select id="scenario" aria-label="指定故障">'+actions+
    '</select><div class="flex">'+button("inject","prepare","健康预热")+button("inject","fault","注入所选故障","faultAction")+
    '</div>'+hint("一次一个目标。预热或注入会替换当前场景。首次扩展采样请先预热。")+'</div>';
}
async function inject(action){
  if(mode!=="live"||!state?.running)return;
  const id=action==="release"?null:action==="recover"?state.target:chosen;
  const data={fault:action==="fault"?$("scenario").value:"healthy",target:id,version:topol.topology_version};
  const res=await fetch("api/sim-inject",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  const answer=await res.json();
  if(!res.ok)throw Error(answer.error||"模拟操作失败");
  await refresh();
}
function reportLink(){
  return mode==="inspection"&&state?.end?'<a href="api/sim-latest-report?end='+Number(state.end)+'">下载同窗报告 ↓</a>':"";
}
function evidence(it){
  return '<div class="entry '+it.kind+'"><b>'+esc(labels[it.kind])+' · '+esc(it.text)+'</b>'+
    (it.endpoint?esc(it.endpoint.join(" / ")):"")+(it.ref?'<div>'+esc(it.ref)+" · "+esc(it.decision)+" · "+esc(it.relation)+'</div>'+esc(fmt(it.start)+" — "+fmt(it.end)):"")+
    (it.value!=null?'<div>值 '+esc(JSON.stringify(it.value))+'</div>':"")+'</div>';
}
function side(){
  const report=reportLink();
  let html='<div class="flex"><h2 class="grow">对象详情</h2>'+(chosen?button("close","","关闭","text"):"")+'</div>'+report;
  if(!chosen){
    if(mode==="inspection"&&state?.end&&state?.counts){
      html+=hint("报告窗口已固定，缺证对象和直接信号可能重叠。");
    }
    html+=hint(mode==="file"?"仅在浏览器本地显示已选文件。选择巡检诊断返回后台快照。":mode==="live"?"点击设备、链路或下方标记查看双端信息。":"仅显示后台已发布快照。历史窗口不会随当前故障变化。");
    if(state?.gaps&&Object.keys(state.gaps).length){
      const gaps={sampling:"区间采样",alerts:"告警覆盖",metric_unresolved:"指标未决",history:"历史不足",log_checks:"日志缺口",alert_unknown:"告警关系未知",allocation_unknown:"作业归属未决",log_pages:"日志截断",omitted_marks:"标记省略"};
      html+=hint("检查缺口 · "+Object.keys(state.gaps).map(k=>gaps[k]||k).join(" / "));
    }
    if(mode==="live"&&!state?.target&&state?.scene==="switch-fault")html+=button("preset","","查看 01 → 04 预设通信","fabric");
  }else{
    const rows=items.filter(it=>it.obj===chosen||it.edge?.left.device===chosen);
    const isLink=chosen.includes("|");
    html+='<b>'+esc(isLink?"通信链路":short(chosen))+'</b>'+(!isLink?hint(chosen):"");
    html+=rows.slice(0,12).map(evidence).join("")||hint("未标记该对象自身异常");
    if(rows.length>12)html+=hint("另有 "+(rows.length-12)+" 条，详见报告");
    const counts=state?.counts?.[chosen];
    if(chipIndex.has(chosen)){
      const chip=chipIndex.get(chosen);
      html+=hint("库存 chip "+(chip.index+1)+" · 分组仅用于演示")+tile(chip.group,"查看模拟分组");
    }
    if(counts)html+=hint("指标已判 "+(counts.judged||0)+" / "+counts.expected+" · 辅助 "+(counts.support||0));
    if(isLink&&detail?.edges?.length){
      const edge=detail.edges[0];
      if(edge.segment==="hccs_optical"||edge.segment==="roce_uplink"){
        html+=hint("光口方向核对 · 左 TX → 右 RX，右 TX → 左 RX。分别核对两端同窗读数。");
      }
      if(edge.left.device.includes("/die-")&&edge.segment==="hccs_electrical")
        html+=hint("单向额定 28 GB/s"+(mode==="live"&&kind(edge.id)==="bad"?" · 降宽后 14 GB/s，单 Die 七平面合计上限 182 GB/s":""));
      html+=hint(coverage(edge)+" · 反向查看相同端口信号不表示反向也有故障。");
      if(edge.segment==="roce_uplink"){
        const clients=ordered.filter(n=>n.leaf===edge.left.device);
        html+=hint("可能经过 · 仅下挂关系")+clients.map(n=>tile(n.id,short(n.id),"node")).join("");
      }
    }
    const n=byNode.get(chosen)||byNode.get(detail?.node);
    if(n&&!byNode.has(chosen))html+=hint(short(n.id));
    if(n){
      const card=chosen.match(/\/npu-(\d+)$/);
      html+=hint("物理域 "+n.pod+" · 逻辑组 "+n.logical+" · "+(card?"Rank "+(n.rank_start+Number(card[1])):"Rank "+n.rank_start+"～"+(n.rank_start+7)));
      if(detail?.optic){
        const m=detail.optic;
        html+=tile(m.id,"共享光模块 · "+m.serial)+hint("整模块故障影响两个 200G 逻辑口，同卡借轨不可用。");
        for(const x of detail.dies||detail.pair)
          html+=tile(x.roce,"口 "+x.index+" · "+x.parameter_ip);
        if(topol.nightingale)html+='<a target="_blank" rel="noopener" href="'+esc(topol.nightingale)+'/dashboards/7?node='+encodeURIComponent(n.id)+'&amp;card='+m.slot+
          (detail.channel||detail.die?'&amp;die='+(detail.channel||detail.die).index:'')+'">光模块与逻辑口大盘 ↗</a>';
      }
      if(detail?.dies)html+=hint("点击 Die 查看逻辑口和借轨演练。")+detail.dies.map(d=>tile(d.id,"Die "+d.index+" · Phy-ID "+d.phy)).join("");
      if(detail?.die){
        const d=detail.die;
        html+=hint("卡级 Rank "+(n.rank_start+Math.floor(d.phy/2))+" · 备用口 "+short(d.backup))+
          tile(d.card,"返回双 Die")+tile(d.roce,"200G 逻辑口");
        if(detail.peer)html+=hint("借轨演练对端 "+short(detail.peer)+"。假定双方均允许切换。仅断链请点 RoCE 接入。")+
          button("railpath","","查看演练通信对","fabric");

      }
    }
    if(detail?.channels)html+='<details><summary>逐 Die 端口 · '+detail.channels.length+'</summary>'+detail.channels.map(e=>tile(e.id,short(e.left.device)+" · "+e.right.port)).join("")+'</details>';
    if(n&&topol.nightingale)html+='<a target="_blank" rel="noopener" href="'+esc(topol.nightingale.replace(/\/$/,""))+'/dashboards/12?node='+encodeURIComponent(n.id)+'">节点大盘 ↗</a>';
    if(detail?.obj===chosen){
      html+=hint(isLink?"左右端为库存方向，单端信号不能证明对端故障。":"关联链路 "+detail.total+" 条 · 下挂仅表示拓扑关系");
      const paging=()=>'<div class="flex">'+(offset?button("offset",offset-32,"上一页"):"")+(offset+32<detail.total?button("offset",offset+32,"下一页"):"")+'</div>';
      html+=paging();
      for(const e of detail.edges){
        html+='<div class="edge">'+tile(e.id,names[e.segment]+(e.plane?" · P"+(e.plane-1):""))+
          [e.left,e.right].map(ep=>tile(ep.target,ep.device+" / "+ep.port+(ep.chip?" · L2["+(ep.chip-1)+"] · 通道 "+ep.channel:"")+" · "+(sampled(ep)?"采样":"无交换采样"))).join('<div class="center">↕</div>')+'</div>';
      }
      html+=paging();
    }
  }
  if(mode==="live"&&state?.running&&detail?.scenes&&Object.keys(detail.scenes).length){
    html=injectionControls()+html;
  }
  $("detail").innerHTML=html;
}
function paint(){project();summary();renderMap();side();list()}
async function choose(id,start=0){
  const seq=++selection;
  if(id){
    const data=await api("detail",{id,offset:start});
    if(seq!==selection)return;
    chosen=id;offset=start;detail=data;
    if(view!=="route"&&id.includes("|")){
      if(focusGraph&&!(focusGraph.adjacent||focusGraph.edges).some(e=>e.id===id))focusGraph=null;
      if(bundle&&!bundle.keys.includes(id))bundle=null;
    }
    if(view!=="route"&&id.includes("|")&&!focusGraph&&!bundle){
      pod=data.pod;node="";
      if(data.channel||data.edges[0]?.segment==="sio"){node=data.node;view="stack"}
      else view=data.plane?"ub":"roce";
      if(data.plane)plane=data.plane;
    }
    if(view!=="route"&&!id.includes("|")){
      bundle=null;
      focusGraph=byNode.has(id)||id.includes("/npu-")?null:data;
      pod=data.pod||"";node=data.node||"";
      if(data.plane){
        view="ub";plane=data.plane;
      }else if(id.includes("|")||id.includes("spine")||/-leaf-\d+$/.test(id))view="roce";
    }
  }
  renderMap();side();document.querySelector("aside").scrollTop=0;
}
async function loadPaths(){
  const seq=++routeToken;
  resetSelection();side();routeResult=null;renderMap();
  const data=await api("paths",{src:from,dst:to,network:routeNet,plane});
  if(seq===routeToken){routeResult=data;renderMap()}
}
async function readCard(file){
  if(!file||file.size>32*1024*1024)throw Error("请选择不超过 32 MB 的任务卡 HTML 报告");
  const content=await file.text();
  // Never parse or execute HTML from the attachment. Only read the bounded data suffix.
  const marker="<!--sre-demo-view-v1:";
  const pos=content.lastIndexOf(marker);
  if(pos<0||!content.endsWith("-->")||content.length-pos>4200000)throw Error("该报告没有可用的拓扑快照，请使用新版模拟任务报告");
  const data=JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(content.slice(pos+marker.length,-3)),c=>c.charCodeAt(0))));
  if(data.job?.job_uid!=="sim-training"||data.job?.run_id!=="sim-run"||data.job?.attempt_id!=="sim-attempt"||
      data.format!==1||data.source!=="synthetic"||data.cluster_id!==topol.cluster_id||
      data.topology_version!==topol.topology_version||!Number.isSafeInteger(data.start)||
      !Number.isSafeInteger(data.end)||data.start>=data.end||!/^[0-9a-f]{32}$/.test(data.task)||
      !Array.isArray(data.items)||data.items.length>10000)throw Error("任务或拓扑版本不匹配");
  // Rebind edges to the local inventory; no imported markup, paths or links are trusted.
  const objects=unique(data.items.map(r=>r.obj).filter(Boolean));
  if(objects.length>512)throw Error("标记对象过多，请查看原始报告");
  const lookups=new Map();
  for(let i=0;i<objects.length;i+=8){
    await Promise.all(objects.slice(i,i+8).map(async id=>{
      if(typeof id!=="string"||id.length>256)throw Error("无效对象");
      lookups.set(id,await api("detail",{id}));
    }));
  }
  const rows=data.items.map(r=>{
    if(!["bad","gap","pending","impact"].includes(r.kind)||typeof r.text!=="string"||r.text.length>1024)throw Error("无效证据");
    const ref=lookups.get(r.obj);
    return {obj:ref?.obj||null,kind:r.kind,text:r.text,ref:String(r.ref||""),decision:String(r.decision||""),
      relation:String(r.relation||""),entity:String(r.entity||""),value:r.value,start:Number(r.start),end:Number(r.end),
      pod:ref?.pod,node:ref?.node,plane:ref?.plane,edge:ref?.obj.includes("|")?ref.edges[0]:null};
  });
  clearTimeout(timer);++request;++routeToken;resetSelection();
  page=0;filter="";node=pod="";view="stack";mode="file";
  state={items:rows,end:data.end,start:data.start,coverage:data.coverage,title:"本地任务卡报告 · "+data.task};
  revision="";error("");paint();
}
async function refresh(){
  if(mode==="file")return;
  const seq=++request;
  clearTimeout(timer);
  try{
    const data=await api("state",{mode});
    if(seq!==request)return;
    last=fmt(data.as_of_ms);failures=0;error("");
    const key=mode+data.revision+data.title;
    state=data;
    if(key!==revision){
      revision=key;page=0;filter="";paint();
    }else{
      const focused=document.activeElement?.dataset?.filter;
      summary();
      if(focused)document.querySelector('[data-filter="'+focused+'"]')?.focus({preventScroll:true});
    }
  }catch(e){
    if(seq!==request)return;
    if(++failures>=2||!state)error("状态失效 · "+e.message+" · 上次成功 "+(last||"无"));
  }finally{
    // A paused topology only needs an explicit refresh or a return to this tab.
    if(seq===request&&!document.hidden&&(failures||mode!=="live"||state?.running!==false))
      timer=setTimeout(refresh,topol.poll*1000);
  }
}
function resetSelection(){
  ++selection;chosen="";detail=null;offset=0;focusGraph=null;bundle=null;expandedLinks=false;
}
async function find(){
  const seq=++selection;
  const q=$("search").value.trim().toLowerCase();
  if(!q)return;
  const slot=ordered.find(n=>n.slot.toLowerCase()===q);
  if(slot)return choose(slot.id);
  const result=await api("search",{q});
  if(seq!==selection)return;
  if(!result.ids.length){error("找不到设备或端口，请检查名称。");return}
  if(result.ids.length===1)return choose(result.ids[0]);
  $("detail").innerHTML='<h2>匹配对象 · '+result.total+'</h2>'+hint("请选定一个对象，最多显示 30 项")+result.ids.map(id=>button("obj",id,id,"entry")).join("");
}
async function click(b){
  const d=b.dataset;
  if("railpath" in d){
    from=chosen;to=detail.peer;routeNet="roce";view="route";return loadPaths();
  }
  if("inject" in d)return inject(d.inject);
  if("expand" in d){expandedLinks=!expandedLinks;renderMap();return}
  if("returnmap" in d){resetSelection();node="";renderMap();side();return}
  if("bundle" in d){
    resetSelection();view="roce";bundle=topol.bundles[Number(d.bundle)];pod=bundle.pod;node="";
    renderMap();side();return;
  }
  if(["live","inspection"].includes(b.id)){
    if(mode===b.id)return;
    mode=b.id;state=null;revision="";filter="";page=0;resetSelection();pod=node="";
    view="stack";routeResult=null;++routeToken;paint();return refresh();
  }
  if(b.id==="stack"){view="stack";pod=node="";resetSelection();renderMap();side();return}
  if(["ub","roce","route"].includes(b.id)){
    if(b.id==="route"&&view!=="route"){
      routeNet=view==="ub"?"ub":"roce";
      const local=topol.nodes.find(n=>n.pod===pod);
      if(node)from=detail?.channel?.id||(!chosen.includes("|")&&chosen.startsWith(byNode.get(node).host+"/npu-")?chosen.replace(/\/optic$/,""):node);
      else if(local&&owner(from).pod!==pod)from=local.id;
      if(routeNet==="ub"&&(owner(from).logical!==owner(to).logical||
          (owner(from)===owner(to)&&(from===to||byNode.has(from)||byNode.has(to)))))sameDomain();
    }
    view=b.id;resetSelection();if(view==="route")return loadPaths();
  }else if(b.id==="find")return find();
  else if(b.id==="refresh")return refresh();
  else if("peer" in d){sameDomain();return loadPaths()}
  else if("go" in d)return loadPaths();
  else if("preset" in d){
    from=topol.nodes[0].host+"/npu-0";to=topol.nodes[3].host+"/npu-0";
    view="route";routeNet="roce";resetSelection();side();return loadPaths();
  }else if("filter" in d){
    filter=d.filter;page=0;resetSelection();summary();side();list();document.querySelector("aside").scrollTop=0;return;
  }else if("page" in d){page=Number(d.page);list();$("list").scrollIntoView({block:"nearest"});return}
  else if("item" in d){
    const it=items[Number(d.item)];
    if(it.obj)return choose(it.obj);
    resetSelection();$("detail").innerHTML=evidence(it)+reportLink();document.querySelector("aside").scrollTop=0;return;
  }else if("obj" in d||"node" in d)return choose(d.obj||d.node);
  else if("offset" in d)return choose(chosen,Number(d.offset));
  else if("home" in d){pod=node="";view="stack";resetSelection()}
  else if("pod" in d){if(view==="stack")view="roce";pod=d.pod;node="";resetSelection()}
  else if("plane" in d){view="ub";[pod,plane]=d.plane.split("_");plane=Number(plane);node="";resetSelection()}
  else if("close" in d)resetSelection();
  renderMap();side();
}
async function init(){
  topol=await api("topology");
  if(topol.nightingale)topol.nightingale=topol.nightingale.replace(/\/nightingale-ai\/?$/,"");
  // Sort the display copy only. The simulator's first six IDs are legacy scenario bindings.
  chipIndex=new Map(topol.chips.map(c=>[c.id,c]));
  ordered=[...topol.nodes].sort((a,b)=>a.host.localeCompare(b.host));
  ordered.forEach((n,i)=>{n.slot="H"+String(i+1).padStart(3,"0")});
  byNode=new Map(topol.nodes.map(n=>[n.id,n]));byHost=new Map(topol.nodes.map(n=>[n.host,n]));
  from=topol.nodes[0].host+"/npu-0";to=topol.nodes[3].host+"/npu-0";
  $("scale").textContent=unique(topol.nodes.map(n=>n.pod)).length+" 超节点　/　"+byNode.size+" 服务器　/　"+byNode.size*8+" NPU　/　"+topol.dual.dies+" Die　/　"+topol.dual.optics+" 光模块";
  $("objects").innerHTML=ordered.map(n=>opt(n.id,n.slot+" · "+n.host)).join("");
  $("plane").innerHTML=Array.from({length:7},(_,i)=>opt(i+1,"P"+i,plane)).join("");
  if(topol.nightingale){$("dashboard").href=topol.nightingale.replace(/\/$/,"")+"/dashboards/11";$("dashboard").hidden=false}
  $("loadFile").onclick=()=>$("localFile").click();
  $("localFile").onchange=async e=>{
    const file=e.target.files[0];e.target.value="";
    if(file)try{await readCard(file)}catch(err){error(err.message)}
  };
  document.addEventListener("click",e=>{const b=e.target.closest("button,[data-bundle],g[data-obj]");if(b)click(b).catch(ex=>error(ex.message))});
  document.addEventListener("change",e=>{
    const {id,value}=e.target;
    if(id==="plane")plane=Number(value);
    else if(id==="net"){
      routeNet=value;
      if(value==="ub"&&owner(from).logical!==owner(to).logical)sameDomain();
    }
    else if(id==="from")from=selectHost(from,byNode.get(value));
    else if(id==="fromCard")from=value;
    else if(id==="to")to=selectHost(to,byNode.get(value));
    else if(id==="toCard")to=value;
    else return;
    if(view==="route")loadPaths().catch(ex=>error(ex.message));
    else{resetSelection();renderMap();side()}
  });
  document.addEventListener("keydown",e=>{
    if(e.key==="Escape")click({dataset:{home:""}});
    if(e.key==="Enter"&&e.target===$("search"))find().catch(ex=>error(ex.message));
  });
  window.matchMedia("(max-width:710px)").addEventListener("change",()=>{if(focusGraph)renderMap()});
  document.addEventListener("visibilitychange",()=>{clearTimeout(timer);if(!document.hidden)refresh()});
  paint();await refresh();
}
init().catch(e=>{error(e.message);$("refresh").onclick=()=>location.reload()});
