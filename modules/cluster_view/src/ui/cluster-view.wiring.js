"use strict";
// These views share the selected inventory version and current evidence map with cluster-view.js.
const severity=["bad","pending","impact","child","gap"];
let bundle=null, focusGraph=null, expandedLinks=false;
function highest(kinds){
  const values=new Set(kinds);
  return severity.find(k=>values.has(k))||"";
}
function planeMark(p,n){
  return highest(items.filter(x=>x.pod===p&&x.plane===n).map(x=>x.kind));
}
function rollup(keys){
  const statuses=keys.map(kind).filter(Boolean);
  return {total:keys.length, marked:statuses.length, bad:statuses.filter(k=>k==="bad").length,
          status:highest(statuses)};
}
function bundleLabel(b){
  const r=rollup(b.keys);
  const label=r.bad?"异常 "+r.bad:r.marked?"标记 "+r.marked:"标记 0";
  return short(b.spine).toUpperCase()+" · "+label+"/"+r.total;
}
function wires(pods){
  const lines=topol.bundles.map((b,index)=>{
    const siblings=topol.bundles.filter(v=>v.pod===b.pod);
    const fraction=(siblings.indexOf(b)+.5)/siblings.length;
    const x=(pods.indexOf(b.pod)+fraction)*1000/pods.length;
    const y=(topol.spines.indexOf(b.spine)+.5)*1000/topol.spines.length;
    const d="M"+y+" 1 C"+y+" 34 "+x+" 15 "+x+" 51";
    return '<g data-bundle="'+index+'"><title>'+esc(b.pod+" · "+bundleLabel(b))+
      '</title><path class="'+rollup(b.keys).status+'" d="'+d+'"/><path class="hit" d="'+d+'"/></g>';
  });
  return '<svg class="wires" viewBox="0 0 1000 52" preserveAspectRatio="none" aria-hidden="true">'+lines.join("")+'</svg>';
}
function aggregateButtons(p){
  return '<div class="bundles">'+topol.bundles.map((b,i)=>{
    if(b.pod!==p)return "";
    const r=rollup(b.keys);
    return button("bundle",i,b.spine.slice(-1).toUpperCase()+" · "+(r.bad?"！"+r.bad:r.marked?glyph[r.status]+r.marked:"0")+"/"+r.total,
      r.status,bundleLabel(b)+" · 查看各 Leaf 上联");
  }).join("")+'</div>';
}
function sampled(ep){
  return ep.sampled||!!state?.extra_ports?.some(([device,port])=>ep.device===device&&ep.port===port);
}
function coverage(e){
  const n=Number(sampled(e.left))+Number(sampled(e.right));
  const evidence=mode!=="live"&&edgeMap.has(e.id)?" · 本窗信号":"";
  return ["仅布线","单侧采样","双侧采样"][n]+evidence;
}
function routeSegment(e,forward){
  if(!kind(e.id))return tile(e.id,"→","obj","link");
  // A directional injection in the opposite direction must not colour this arrow.
  const directional=mode==="live"&&["switch-fault","lingqu-fault","ub-shared"].includes(state.scene);
  if(directional&&!forward)return button("obj",e.id,"← 对向标记","link pending",e.id);
  return tile(e.id,directional?"→":"↔","obj","link");
}
function endpointButton(ep){
  return tile(ep.target,short(ep.target));
}
function connection(e){
  return '<div class="flow" data-edge="'+esc(e.id)+'">'+endpointButton(e.left)+
    tile(e.id,names[e.segment]+" ↔","obj","link")+endpointButton(e.right)+
    '<small>'+esc(coverage(e))+'</small></div>';
}
function linkStrip(p){
  const edges=[...edgeMap.values()].filter(e=>e.pod===p&&
    (view==="roce"?e.segment.startsWith("roce"):e.plane===plane));
  if(!edges.length)return "";
  edges.sort((a,b)=>severity.indexOf(kind(a.id))-severity.indexOf(kind(b.id))||a.id.localeCompare(b.id));
  const visible=expandedLinks?edges:edges.slice(0,6);
  return '<div class="flex"><b class="grow">标记链路 · 已展示 '+visible.length+' / '+edges.length+'</b>'+
    (edges.length>6?button("expand","all",expandedLinks?"收起":"展开全部","text"):"")+'</div>'+
    visible.map(connection).join("");
}
function chipGrid(){
  const chips=topol.chips.filter(c=>c.pod===pod&&c.plane===plane).sort((a,b)=>a.index-b.index);
  const groups=unique(chips.map(c=>c.group));
  return '<h3>P'+(plane-1)+' · '+chips.length+' 颗 L2 芯片</h3><div class="grid chips">'+
    groups.map(g=>{
      const controls=chips.filter(c=>c.group===g).map(c=>{
        const edges=[...edgeMap.values()].filter(e=>e.right.target===c.id);
        const k=highest(edges.map(e=>kind(e.id)));
        return button("obj",c.id,"L2["+c.index+"]"+(edges.length?" · "+edges.length+" 标记":""),k||"fabric",short(c.id)+" · 展开下联");
      }).join("");
      return '<div>'+tile(g,"模拟分组 "+g.split("cage").pop(),"obj","groupname")+controls+'</div>';
    }).join("")+'</div>'+hint("分组仅用于模拟端口归属。选芯片看本平面下联，选分组看两颗芯片的端口。");
}
function domain(){
  const hosts=ordered.filter(n=>n.pod===pod);
  if(bundle){
    return '<div class="flex"><b class="grow">'+esc(bundle.pod+" → "+bundleLabel(bundle))+'</b>'+
      button("pod",pod,"返回全域","text")+'</div>'+hint("逐条上联 · 线上的异常不表示整台 Leaf 或 Spine 故障")+
      bundle.keys.map(key=>{
        const edge=topol.uplinks[key];
        return '<div class="flow">'+endpointButton(edge.left)+tile(key,coverage(edge)+" ↔","obj","link")+
          tile(bundle.spine,short(bundle.spine))+'</div>';
      }).join("");
  }
  if(view==="roce")return linkStrip(pod)+hint("选择 Leaf 展开上下联，选择服务器查看卡与接入端口。")+
    '<div class="grid">'+unique(hosts.map(n=>n.leaf)).map(l=>
      '<div class="pod">'+tile(l,"Leaf "+l.slice(-2),"obj","fabric")+hint("↓ 下挂服务器")+
      hosts.filter(n=>n.leaf===l).map(n=>tile(n.id,short(n.id),"node")).join("")+'</div>').join("")+'</div>';
  return linkStrip(pod)+chipGrid()+'<h3>服务器与板载 L1</h3><div class="grid">'+hosts.map(n=>
    '<div class="hostpair">'+tile(n.id,n.slot,"node")+tile(n.host+"/l1-p"+plane,"L1["+(plane-1)+"]","obj","fabric")+'</div>').join("")+'</div>';
}
function fan(title,edges,sideName,hubName){
  if(!edges.length)return "";
  const count=rollup(edges.map(e=>e.id));
  // Each row fans out independently from the same hub. No edge joins two peers.
  const width=window.matchMedia("(max-width:710px)").matches?4:8;
  let html='<h3>'+esc(title)+' · '+edges.length+' 条 · '+count.marked+' 标记</h3>';
  for(let i=0;i<edges.length;i+=width){
    const group=edges.slice(i,i+width);
    const curves=group.map((e,j)=>{
      const x=(j+.5)*800/group.length;
      const d="M400 0 C400 16 "+x+" 10 "+x+" 29";
      return '<g data-obj="'+esc(e.id)+'"><title>'+esc(e.id)+'</title><path class="'+kind(e.id)+'" d="'+d+'"/><path class="hit" d="'+d+'"/></g>';
    });
    html+='<div class="fanRow"><div class="junction">'+esc(hubName)+'</div>'+
      '<svg class="wires" viewBox="0 0 800 30" preserveAspectRatio="none" aria-hidden="true">'+curves.join("")+'</svg>'+
      '<div class="fan">'+group.map(e=>{
        const ep=e[sideName], local=e[sideName==="left"?"right":"left"];
        const label=ep.chip?"L2["+(ep.chip-1)+"]":short(ep.target).replace("npu-","卡").replace(" · Leaf "," / L");
        const status=kind(e.id);
        const text=local.port.replace(/^sim-/,"").replace("uplink-","↑ ").replace("down-host","↓ 口").replace("down-","↓ ").replace("chip-","口 ");
        return '<div class="branch">'+button("obj",e.id,(glyph[status]||"")+text,
          "branchEdge "+status+(chosen===e.id?" selected":""),local.port+" ↔ "+ep.port+" · "+coverage(e))+
          tile(ep.target,label,"obj","branchEnd")+'<small>'+esc(coverage(e))+'</small></div>';
      }).join("")+'</div></div>';
  }
  return html;
}
function adjacency(data){
  const edges=data.adjacent||data.edges;
  const up=edges.filter(e=>e.left.device===data.obj);
  const down=edges.filter(e=>e.right.target===data.obj||e.right.device===data.obj);
  const chip=chipIndex.get(data.obj);
  const heading=chip?short(chip.id)+" · 模拟分组 "+chip.group.split("cage").pop():short(data.obj);
  const group=edges.some(e=>e.right.chip&&e.right.device===data.obj);
  const note=group?"本页汇总两个独立芯片的下联，不能跨芯片拼接路径。":"点击端口对查看单段，点击端点继续展开。采样表示配置范围，不保证本窗有读数。";
  const groups=group?unique(down.map(e=>e.right.target)):[];
  return '<div class="flex"><strong class="grow">'+esc(heading)+'</strong>'+
    button("returnmap","","返回拓扑","text")+'</div>'+hint(note)+
    fan("上联",up,"right",short(data.obj))+
    (group?groups.map(id=>fan(short(id)+" 下联",down.filter(e=>e.right.target===id),"left",short(id))).join(""):
      fan("下联",down,"left",short(data.obj)));
}

// Shared host positions are the only junction between the two drawing layers.
// The fan-out is a schematic of grouped ports, never a forwarding hop between fabrics.
function layeredOverview(){
  const domains=unique(ordered.map(n=>n.pod));
  const groups=domains.map(p=>{
    const hosts=ordered.filter(n=>n.pod===p);
    const leaves=unique(hosts.map(n=>n.leaf));
    const chips=topol.chips.filter(c=>c.pod===p);
    const planes=unique(chips.map(c=>c.plane)).sort((a,b)=>a-b);
    return {p,hosts,leaves,chips,planes};
  });
  function row(cls,name,note,body){
    return '<section class="layer '+cls+'"><div class="axis"><b>'+name+'</b><span>'+note+'</span></div><div>'+body+'</div></section>';
  }
  function columns(draw){
    return '<div class="layercols">'+groups.map(g=>'<div class="cell">'+draw(g)+'</div>').join("")+'</div>';
  }
  const spine='<div class="spines">'+topol.spines.map(s=>tile(s,short(s).toUpperCase())).join("")+'</div>';
  const roce=row("north","RoCE","Spine / Leaf",spine+wires(domains)+columns(({p,leaves})=>{
    const buttons=leaves.map(l=>{
      const access=[...edgeMap.values()].filter(e=>e.segment==="roce_access"&&e.right.device===l);
      const k=highest([kind(l),...access.map(e=>kind(e.id))]);
      return button("obj",l,(glyph[k]||"")+l.slice(-2),k,l+" · "+access.length+" 条接入标记");
    }).join("");
    return aggregateButtons(p)+'<div class="leafrow">'+buttons+'</div><div class="stem"></div>';
  }));
  const servers=row("middle","服务器","双网接入",columns(({p,hosts})=>
    '<div class="pod">'+button("pod",p,"超节点 "+p.slice(-2)+" · "+hosts.length*8+" 卡","podtitle")+
    '<div class="hosts">'+hosts.map(n=>tile(n.id,n.slot,"node")).join("")+'</div></div>'));
  const ub=row("south","灵衢 UB","域内互联",columns(({p,planes,chips})=>{
    const entries=planes.map(n=>{
      const k=planeMark(p,n);
      const size=chips.filter(c=>c.plane===n).length;
      const label="P"+(n-1)+" · "+size+" 颗 L2";
      return '<div class="planeLane">'+button("plane",p+"_"+n,(glyph[k]||"")+"P"+(n-1),k,label)+
        button("plane",p+"_"+n,String(size),"chipCount",label)+'</div>';
    }).join("");
    return '<div class="stem"></div><div class="l1bar">板载 L1 · 每机 '+planes.length+' 颗</div>'+
      '<div class="ubplanes">'+entries+'</div><div class="l2bar">L2 · 每域 '+chips.length+' 颗</div>';
  }));
  return '<div class="layer-scroll"><div class="layered '+(groups.length===2?"sample":"")+'">'+roce+servers+ub+'</div></div>';
}
