<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>慢 Step 节点定界 · 离线盲测</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#19354a;background:#f1f5f7;font:15px/1.65 system-ui,"Noto Sans CJK SC",sans-serif}
main,.wrap{width:min(1120px,94%);margin:auto}header{background:#112e43;color:white;border-bottom:4px solid #1bb29b}
.wrap{padding:24px 0 22px}header a,header small{color:#9ee6db}a{color:#066e62;text-underline-offset:4px}h1,h2,h3,p{margin:0}
h1{font-size:clamp(24px,4vw,34px);margin:8px 0}h2{font-size:20px;margin-bottom:10px}h3{font-size:16px;margin-top:16px}
header p{color:#d2e0e8}.row,nav{display:flex;flex-wrap:wrap;align-items:center;gap:10px 20px}nav{justify-content:space-between}
section{padding:20px 24px;background:white;border:1px solid #d8e4eb;border-radius:12px;margin:16px 0}
select,button{font:inherit;color:inherit;background:white;border:1px solid #a2b7c4;padding:5px 12px;border-radius:6px;max-width:100%}
label{font-weight:650}button{cursor:pointer;color:#086e63}button:hover{background:#e5f5f2}
.note,small,figcaption{font-size:13px;color:#516c80}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:16px 0}
.grid div{border-left:3px solid #168f81;padding-left:14px}strong{display:block;font-size:28px;line-height:1.4;font-variant-numeric:tabular-nums}
.grid div:last-child{border-color:#d48a35}.strip{display:flex;height:22px;overflow:hidden;border-radius:4px;background:#dae4ea;margin:6px 0}
.strip span{background:#108676}.strip span+span{background:#efb95c}.strip span+span+span{background:#bacad5}
.legend{display:flex;flex-wrap:wrap;gap:8px 22px;margin:6px 0 14px}.legend b:before{content:"";display:inline-block;width:10px;height:10px;background:#108676;margin-right:5px}
.legend b:nth-child(2):before{background:#efb95c}.legend b:last-child:before{background:#bacad5}
.wide{overflow:auto}table{border-collapse:collapse;width:100%;text-align:left;font-variant-numeric:tabular-nums;white-space:nowrap}
th,td{padding:9px 12px;border-bottom:1px solid #e1eaf0;font-size:14px}th{background:#eef4f7}tr.active{background:#ecf8f6}
td button{font-size:14px;border:none;padding:0;background:none;text-decoration:underline;text-underline-offset:4px}
aside{background:#fff3dd;border-left:3px solid #e1a14a;padding:11px 15px;margin:12px 0}
#example{background:#f1f7f9;padding:14px;border-radius:8px;margin:12px 0;overflow-wrap:anywhere}
dl{display:grid;grid-template-columns:120px 1fr;gap:5px;margin:12px 0 0}dd{margin:0}dt{color:#516c80}
svg{display:block;width:100%;min-width:740px}figure{margin:8px 0}pre{background:#153549;color:#fff;padding:16px;overflow:auto;border-radius:8px}
code{overflow-wrap:anywhere}footer{padding:12px 0 32px}li{margin:6px 0}.fail{color:#a22e17}#result{margin-left:auto}
@media(max-width:760px){section{padding:14px}.grid{grid-template-columns:repeat(2,1fr)}strong{font-size:24px}dl{grid-template-columns:86px 1fr}#result{margin:0}label{max-width:100%}}
@media print{.wide{overflow:visible}body{font-size:12px;background:white}th,td{font-size:11px;padding:4px}svg{min-width:0}*{print-color-adjust:exact}pre{white-space:pre-wrap}section{padding:8px}tr,figure,#example{break-inside:avoid}}
</style>
<header><div class="wrap"><nav><small>STEP TRACE　 /　 P0.5　 /　 合成回放</small><a href="xing.html">诊断目录 ↗</a></nav>
<h1>慢 Step 发生后，哪些节点能被找全？</h1><p><a href="requirements.html#r20">R20 · 适用范围</a>　聚焦仍能推进的慢 Step，含极慢后完成的步。超时保留未决，完全 Hang、进程退出和节点离线由独立路线诊断。</p>
<p id="intro"></p></div></header>
<main>
<section>
<div class="row"><label>模拟规模　<select id="size"></select></label><label>回放方案　<select id="mode"></select></label><b id="result"></b></div>
<p id="config" class="note"></p>
<div class="grid" id="cards"></div>
<b>有节点故障的样本</b>
<div class="strip" id="strip" aria-hidden="true"></div><div class="legend" id="legend"></div>
<p id="finding"></p><aside>“名单匹配”仅比较复核节点与注入真值。“匹配且闭合”另外要求状态为 review。范围未闭合时，已匹配的节点仍计入命中，未决不等于漏报。所有结果仅供实验室验收，未执行驱逐，实际误驱率和恢复 SLA 未验证。</aside>
<h2>两种时间口径</h2>
<div class="wide"><table><thead><tr><th>统计范围</th><th>样本</th><th>P50</th><th>P95</th><th>P99</th></tr></thead><tbody id="latency"></tbody></table></div>
<p class="note">单位为毫秒。分位数按升序取第 ⌈样本数 × 分位⌉ 项。样本少时 P99 接近最大值。未闭合或未匹配的事故没有完成时延，需结合未决数阅读。</p>
</section>
<section><h2>逐例比对真值和复核清单</h2>
<div class="row"><label>故障场景　<select id="scenario"></select></label><label>随机种子　<select id="seed"></select></label></div>
<div id="example" aria-live="polite"></div>
<div class="wide"><table><thead><tr><th>点击查看场景</th><th>样本</th><th>名单匹配</th><th>匹配且闭合</th><th>命中 / 真值节点</th><th>多报</th><th>未决</th><th>本机 P95</th></tr></thead><tbody id="matrix"></tbody></table></div>
<p class="note">真值为空的对照不参加名单匹配率和节点召回率计算。负例误报按出现任意多报节点的对照样本数计。共享域和等待者按节点 UID 单独核对，同机等待者与故障卡共享一个 UID。</p>
</section>
<section><h2>诊断进程看到了什么</h2>
<figure><div class="wide"><svg viewBox="0 0 1040 195" role="img" aria-label="注入器生成两路数据，观测量进入独立进程，进程退出后评分器才用真值核对输出">
<defs><marker id="arr" markerWidth="7" markerHeight="7" refX="8" refY="5" orient="auto" viewBox="0 0 10 10"><path d="M0 0L10 5L0 10Z" fill="#55788e"/></marker></defs>
<g fill="#e3eef4"><rect x="0" y="12" width="151" height="75" rx="9"/><rect x="194" y="12" width="180" height="75" rx="9"/><rect x="662" y="12" width="170" height="75" rx="9"/></g>
<rect x="417" y="12" width="202" height="75" rx="9" fill="#c9f1e7"/><rect x="879" y="12" width="159" height="75" rx="9" fill="#c9f1e7"/>
<rect x="194" y="126" width="425" height="52" rx="9" fill="#ffebc5"/>
<g stroke="#55788e" fill="none" stroke-width="2" marker-end="url(#arr)"><path d="M151 49H190"/><path d="M374 49H413"/><path d="M619 49H658"/><path d="M832 49H875"/><path d="M75 87V152H190"/><path d="M619 152H958V91"/></g>
<g fill="#163a50" text-anchor="middle" font-size="16"><text x="76" y="43">拓扑与故障注入</text><text x="76" y="66">随机位置和幅度</text>
<text x="284" y="43">匿名观测数据</text><text x="284" y="66">仅通过标准输入</text><text x="518" y="43">独立诊断进程</text><text x="518" y="66">真实调查队列与定界代码</text>
<text x="747" y="43">复核节点 UID</text><text x="747" y="66">证据与重试结果</text><text x="959" y="43">集合比对</text><text x="959" y="66">与时延统计</text>
<text x="406" y="158">故障类型、种子与真值留在父进程，诊断结束后评分</text></g></svg></div>
<figcaption>仅替换 ES、Prometheus、拓扑查询和时间源。每例使用独立临时 SQLite 调查库。全程不连接客户服务，不启动训练，也不启用设备探针。</figcaption></figure>
<h3>规模与证据条件</h3>
<p>默认 1024 Rank 采用仓库候选配置，Replica 4、Shard 2、CP 32、TP 4、PP 1。8192 Rank 仅把 Replica 调到 32，每台默认 8 Rank。CP 用作同角色比较组，TP 与 CP 各预选一组供通信汇总对照。合成角色、连续放置和组成员均需现场核实，未推断 EP 或真实物理布线。</p>
<ul>
<li><b>基础监控</b>复用全局成功步、配置、工作量、放置与设施指标。进度筛查和阶段摘要缺失时，系统可以确认持续慢步，但无法据此指向具体机器。</li>
<li><b>已有 Rank 摘要</b>假设框架已保存每 Rank 5 个健康步与 3 个观测步的同步前进度，以及已有的计算、主机和取数阶段汇总。工作量变化时禁止同负载归因。模拟器用最慢进度加固定尾部时间和共享传输增量生成全局耗时，未模拟完整训练图或真实网络。</li>
<li><b>轮换查询实验</b>使用与“已有 Rank 摘要”完全相同的数据。候选超过 8 个时，仅在同一份冻结的合成输入中复用已查明细，下一轮优先查未读取的 Rank。每轮仍核对拓扑、时间和资源。九机样例可对比固定查询的 8 → 8 → 8 和轮换查询的 8 → 1。每次调查最多三轮。该模式仅供离线验证，现场需先证明各轮原始数据版本一致。</li>
<li><b>读取预算</b>单轮只对最多 8 个 Rank 做一次定向查询，按最近 3 个连续慢步分别核对步号、时间、Pod、设备与节点。三种阶段最多返回 72 条常规记录，接口硬上限 100 条。设施旁证最多查 32 个绑定。通信成员的拓扑核对另计。</li>
<li><b>指标成本</b>实验中的健康设施样本间隔 15 秒，最后取一次事件期样本。频率取自设备监控，CPU 压力和读盘时延模拟主机计数差分。仅作条件对照。生产沿用已有采集周期，缺数据时降级。禁止为达到回放覆盖率新增全量跟踪、强制同步、额外集合通信、阻塞写盘或逐步张量回读。</li>
</ul>
<h3>如何读时延</h3>
<p>本机耗时从提交告警到取出末次结果，包含同组比较、按需读取、资源核验、SQLite 操作及实际重试的计算成本，不含生成输入、进程传输和虚拟等待。第二行仅对匹配且闭合的事故，从第 6 步完成开始计时，累计第 7、8 步、模拟投递 500 ms、虚拟重试等待和本机耗时。明细晚到样本在第 8 步后 2.5 秒可见。正常与瞬时对照也走同一调查入口。</p>
<p>固定分层样本用于暴露边界，同一个种子会复用部分位置。结果无法外推为生产概率。现场还需核验告警发现与投递、真实查询并发、样本新鲜度、SRE 人工交接和恢复时间，测量同负载下吞吐、Step P95/P99、主机负载及输出量。开销未知的新增指标默认关闭。</p>
<h3>复现与调整</h3>
<pre>python3 -m modules.step_trace.lab.acceptance
python3 -m modules.step_trace.lab.acceptance --size 8192 --seed 41 --case across too_many --output /tmp/replay.html
python3 -m unittest modules.step_trace.tests.test_acceptance</pre>
<p>从仓库根目录执行。可用 <code>--per-node</code> 调整均匀放置，或用 <code>--mesh</code> 传入与 <code>modules/step_trace/fixtures/xing/config.json</code> 同结构的脱敏配置。支持 rank_order、runtime_groups、完整 bindings。绑定值必须含 node、node_uid、physical_npu、pod_uid。套件要求每个 CP 组至少 8 人并有足够独立组与节点覆盖所选场景。报告含节点标识，仅使用脱敏输入。命令完成后如发现多报、错误闭合、预期降级失效或超限，会保留报告并返回非零状态。</p>
</section>
<footer class="row"><a href="ablation.html">P0.6 最小采集集</a><a href="node-scope.html">多节点证据门槛</a><a href="../../../archive/step_trace/versions/rolling.html">滚动复判</a><a href="handoff.html#recovery-guide">恢复核验</a><a href="xing-collection.html">采集字典</a><a href="../../../archive/step_trace/versions/plan.html">开发计划</a></footer>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
const $=id=>document.getElementById(id), data=JSON.parse($("data").textContent), all=data.rows;
const add=(parent,tag,label)=>{const n=document.createElement(tag);n.textContent=label;parent.append(n);return n};
const fill=(id,items)=>items.forEach(([k,v])=>$(id).add(new Option(v,k)));
const names={basic:"基础监控",existing:"已有 Rank 摘要",rotate:"已有摘要 + 轮换查询（实验）"}, states={review:"可供人工复核",normal:"正常",pending:"待确认",partial:"范围未闭合",shared_domain:"共享域",undetermined:"无法定界"};
const fraction=(x,y)=>y?x+" / "+y:"—";
const pct=(x,y)=>y?(100*x/y).toFixed(1)+"%":"—";
const n=(rows,f)=>rows.reduce((a,r)=>a+Number(f(r)),0);
const q=(values,p)=>values.length?values.slice().sort((a,b)=>a-b)[Math.ceil(values.length*p/100)-1].toFixed(2):"—";
const scenarios=[...new Set(all.map(r=>r.case))];
fill("size",data.configs.map(c=>[c.size,c.size+" Rank"]));fill("mode",data.modes.map(m=>[m,names[m]]));
fill("scenario",scenarios.map(c=>[c,data.cases[c]]));fill("seed",data.seeds.map(s=>[s,s]));
if(scenarios.includes("too_many"))$("scenario").value="too_many";
$("intro").textContent=scenarios.length+" 个场景 × "+data.seeds.length+" 个种子 × "+data.configs.length+" 种规模 × "+data.modes.length+" 种方案，共 "+all.length+" 次独立调查。仅使用合成输入。";
const filtered=()=>all.filter(r=>r.size===+$("size").value&&r.mode===$("mode").value);
function details(){
 const r=filtered().find(x=>x.case===$("scenario").value&&x.seed===+$("seed").value);
 const ex=$("example");ex.replaceChildren();
 add(ex,"b",data.cases[r.case]+"　·　"+r.attempts.map(s=>states[s]||s).join(" → "));
 const dl=add(ex,"dl","");
 const show=xs=>xs.join("、")||"无";
 for(const [k,v] of [["注入 Rank",show(r.ranks)],["故障节点",show(r.truth)],["复核清单",show(r.selected)],["遗漏 / 多报",show(r.missed)+" / "+show(r.extra)],
 ["观测范围","可比 Rank "+(r.comparable??"未筛查")+"　等待 "+r.waiting.length+"　共享通信组 "+show(r.shared)+"　共同偏移组 "+r.common],
 ["明细查询",r.pages.length?r.pages.join(" → ")+" 个 Rank":"未发起"],["读取量","末次可用明细 "+r.details+" 条　资源绑定 "+r.resources+" 个　累计拓扑查询 "+r.topology+" 次"],
 ["时延","本机 "+r.elapsed_ms+" ms　首慢步至完整清单 "+(r.list_ms==null?"未取得":r.list_ms+" ms")],
 ["回归检查",r.failure||"符合本场景预期"]]){add(dl,"dt",k);add(dl,"dd",v)}
 for(const tr of $("matrix").rows)tr.classList.toggle("active",tr.dataset.case===r.case);
}
function draw(){
 const rows=filtered(),pos=rows.filter(r=>r.truth.length),neg=rows.filter(r=>!r.truth.length),exact=pos.filter(r=>r.exact);
 const hit=n(rows,r=>r.hits),expected=n(rows,r=>r.truth.length),proposed=n(rows,r=>r.selected.length);
 const unresolved=n(pos,r=>r.unresolved),bad=n(neg,r=>!!r.selected.length),errors=n(rows,r=>!!r.failure);
 const c=data.configs.find(x=>x.size===+$("size").value);
 $("config").textContent=c.version+"　·　"+c.nodes+" 台模拟节点　·　"+c.cp+" 个 CP 组　·　"+c.tp+" 个 TP 组";
 $("result").textContent=rows.length+" 例　·　"+errors+" 项回归异常";$("result").className=errors?"fail":"";
 for(const id of ["cards","strip","legend","latency","matrix"])$(id).replaceChildren();
 for(const [k,x,y] of [["名单匹配率",n(pos,r=>r.matched),pos.length],["节点召回率",hit,expected],["复核节点精确率",hit,proposed],["未决率",unresolved,pos.length]]){
 const cell=add($("cards"),"div",k);add(cell,"strong",pct(x,y));add(cell,"small",y?fraction(x,y):"无分母")}
 const partial=pos.filter(r=>!r.matched&&r.hits>0).length, matched=n(pos,r=>r.matched);
 for(const [label,value] of [["名单匹配",matched],["命中但名单不符",partial],["未命中",pos.length-matched-partial]]){
 add($("strip"),"span","").style.width=(100*value/(pos.length||1))+"%";add($("legend"),"b",label+" "+value+" 例")}
 $("finding").textContent="名单匹配且范围闭合 "+fraction(exact.length,pos.length)+"，匹配但未闭合 "+(matched-exact.length)+" 例。对照场景错误建议 "+fraction(bad,neg.length)+"，累计多报 "+(proposed-hit)+" 个节点，漏报 "+(expected-hit)+" 个节点。误列仅等待节点 "+n(rows,r=>r.wait_errors.length)+" 次。"+(proposed?"":"未给出复核节点，精确率无分母。");
 for(const [label,values] of [["本机调查耗时 · 全部样本",rows.map(r=>r.elapsed_ms)],["首慢步至完整复核清单 · 模拟",exact.map(r=>r.list_ms)]]){
 const tr=add($("latency"),"tr","");for(const v of [label,values.length,...[50,95,99].map(p=>q(values,p))])add(tr,"td",v)}
 for(const key of scenarios){
 const rs=rows.filter(r=>r.case===key), tr=add($("matrix"),"tr","");tr.dataset.case=key;
 const button=add(add(tr,"td",""),"button",data.cases[key]);button.onclick=()=>{$("scenario").value=key;details();$("example").scrollIntoView({block:"center"})};
 for(const v of [rs.length,fraction(n(rs,r=>r.matched),n(rs,r=>!!r.truth.length)),fraction(n(rs,r=>r.exact),n(rs,r=>!!r.truth.length)),fraction(n(rs,r=>r.hits),n(rs,r=>r.truth.length)),n(rs,r=>r.extra.length),n(rs,r=>r.unresolved),q(rs.map(r=>r.elapsed_ms),95)])add(tr,"td",v)}
 details()
}
for(const id of ["mode","size"])$(id).onchange=draw;
for(const id of ["scenario","seed"])$(id).onchange=details;
draw();
</script></html>
