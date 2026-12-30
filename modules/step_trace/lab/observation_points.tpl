<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>一个慢 Step 需要哪些观测点？</title>
<style>
*{box-sizing:border-box}body{margin:auto;max-width:1150px;padding:2%;font:16px/1.7 system-ui;color:#17354a;background:#edf4f6}header,section{padding:20px 3%;margin-bottom:16px;border-radius:14px;background:white}header{color:white;background:#11354d}a{color:#057364}header a{color:#a6edde}h1,h2,h3{line-height:1.35;margin:8px 0}h2{font-size:21px}h3{font-size:17px;margin-top:18px}figure{overflow:auto;margin:12px 0}svg,table{width:100%;min-width:830px}td,th{padding:9px;border-bottom:1px solid #d8e6ec;text-align:left;vertical-align:top}th{background:#e4eef4}table{font-size:14px;border-collapse:collapse}td:first-child{font-weight:bold;white-space:nowrap}aside{padding:12px;background:#fff0d9;border-left:4px solid #d38531}select,button{font:inherit;padding:6px;border-radius:6px;border:1px solid #97b3c2;background:white;color:#164158;max-width:100%}button{cursor:pointer}small{color:#4c6575}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:9px;margin:12px 0}.grid div{background:#eef6f5;padding:9px;font-size:14px}.grid b{display:block;color:#056858;font-size:17px}.grid .lost{background:#fff0da}.lost b{color:#9f5109}.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center}.controls label{max-width:100%}code{overflow-wrap:anywhere}tr.active{background:#fff0d9}summary{cursor:pointer;color:#086957}#verdict{padding:10px;background:#e3f2f1}li{margin-bottom:6px}@media(max-width:680px){.grid{grid-template-columns:1fr 1fr}h1{font-size:25px}}@media print{body{background:white}figure{overflow:visible}table,svg{min-width:0}table{font-size:11px}tr,figure{break-inside:avoid}}
</style>
<header><a href="xing.html">Xing4.1 诊断目录</a>　/　单节点定界 · 观测点设计
<h1>从 R138 到更新结束，哪些时间点不能缺？</h1>
在 1024 Rank 候选拓扑上，只展开目标更新的一条跨组依赖及其竞争分支。时间为合成数据，单位 ms。每项结论有独立的证据要求。</header>
<section><h2>01　切换场景，试着删掉一项证据</h2>
<p>R138 与 R10 同属 Shard 组 10。R10 的消费流依赖本次 AllGather 的结果，之后进入 TP 组 2。R8、R9、R11 的输入取最晚值。其他必需分支用最晚到达汇合的时刻代表。</p>
<div class="controls"><label>场景　<select id="mode"></select></label><label>删去　<select id="drop"><option value="">保留全部</option></select></label><button id="reset">恢复证据</button></div>
<figure><svg id="timeline" viewBox="0 0 1010 428" role="img" aria-label="R138 计算流、通信流、R10 生产和消费流、TP 其他成员与更新汇合的时间线"></svg></figure>
<small>蓝色为本地执行区间，青色为通信或输入边界，橙色为消费者等待，紫色为并行分支。区间的端点有缺失时隐藏该区间。图中没有画出的空隙不等于设备空闲。删去上下文时仍显示原始时刻供对照。</small>
<div class="grid" id="cards"></div><div id="verdict" aria-live="polite"></div>
<p>“未知”表示此口径缺证。单步线索与恢复收益分别计算。<a href="requirements.html#scope">节点定界</a>还需核实多步重复退化及传播关系。</p>
</section>
<section><h2>02　最小集合随问题变化</h2>
<figure><table><tr><th>要回答的问题</th><th>本例需要的输入</th><th>公式与限制</th></tr>
<tr><td>更新是否变慢</td><td>B、U 或同边界的成功更新耗时，加健康基线</td><td>U−B。例中健康 110。单次延长不能代替连续慢步判定。</td></tr>
<tr><td>谁的计算变慢</td><td>C、K 及同工作量基准 H</td><td>δ=K−C−H。H=60，实测跨度 80，增加 20。需明确是否包含等待。</td></tr>
<tr><td>输入谁最晚</td><td>完整组的 R、A，操作身份和误差界</td><td>若 R−A 大于两端误差之和，可确定 R138 最晚。输入进度 R−B 另需起点。</td></tr>
<tr><td>通信尾段多长</td><td>R、A、E</td><td>E−max(R,A)。不等于传输时间。</td></tr>
<tr><td>估计传输段</td><td>同次设备操作 S、D 和本地完成 E</td><td>E−max(S,D)。沿用<a href="metric-review.html">审查报告</a>中的论文估计口径。不能解释为纯链路耗时。</td></tr>
<tr><td>消费流等了多久</td><td>N、L。要分解则加 E 和可信单一依赖</td><td>W=L−N，阻塞 Z=max(0,E−N)，剩余 J=W−Z。要求 L≥max(E,N)。E 早于 N 时阻塞为零。</td></tr>
<tr><td>只恢复 R138 有用吗</td><td>本例保守核对前述全部边界，加 T、Q、F、P、汇合关系和固定时长假设</td><td>重放新的通信完成、消费放行、TP 汇合与更新完成。收益是实际完成减重放完成。缺并行分支时保留未知。</td></tr>
<tr><td>落到哪台节点</td><td>可比计算退化、唯一迟到、依赖、事故绑定及独立旁证</td><td>本例映射到 uid-n0017。此处仅展示单步线索。绑定缺失时可以讨论 Rank 的模拟收益。</td></tr>
</table></figure>
<h3>如何重新排程</h3>
<p>只将 R138 的计算缩短 δ。假定其通信开始相应前移，R10 的通信开始、消费需求和其他分支保持不变。设 V 为估计传输段，J 为放行剩余间隔。</p>
<ol><li>新的本地通信完成 E′ = max(S−δ, D) + V。</li>
<li>新的消费放行 L′ = max(N, E′) + J。</li>
<li>新的 TP 最晚就绪 M′ = max(Q, L′ + T−L)。</li>
<li>消费分支 F′ = M′ + F−max(T,Q)。最终完成 U′ = max(F′, P)。收益 U−U′。</li></ol>
<aside>这里把最终汇合直接作为更新完成，要求 U=max(F,P)。若汇合后还有优化器、主机调度或其他工作，须单独建模。固定时长、无额外前驱、时钟已对齐都是本例假设。0.1 ms 为单端模拟误差，显示值是点估计，未覆盖多段时钟误差累积。收益不能直接作为驱逐授权。</aside>
</section>
<section><h2>03　逐项删除后的能力边界</h2>
<p>下表随场景变化。每行只删除一项，列出原可计算而后变为未知的结果。空白损失不表示该项在其他场景无用。这里验证单项必要性，不证明所有实现的全局最小性。</p>
<figure><table><thead><tr><th>代号</th><th>原始边界或条件</th><th>本例值</th><th>单独删除后失去的结论</th></tr></thead><tbody id="matrix"></tbody></table></figure>
</section>
<section><h2>04　哪些能从配置得到？</h2>
<figure><table><tr><th>来源</th><th>能确定的内容</th><th>仍需验证</th></tr>
<tr><td>静态配置</td><td>拓扑候选表、并行维度、操作类型和依赖模板</td><td>现场 Rank 排序、实际成员、组世代、重算分支和动态调度。候选组表不能证明实际阻塞。</td></tr>
<tr><td>启动及变更记录</td><td>运行尝试、实际组成员和节点 UID、Pod、物理设备绑定</td><td>事故时刻在绑定有效期内。按变更复用快照。</td></tr>
<tr><td>运行时已有摘要</td><td>更新、微批、桶、操作序号、流、生产者、消费等待和完成边界</td><td>同一更新同一微批。实际最后写入、事件放行和所有汇合前驱需有依据。不能把多个采样步拼为一条链。</td></tr>
<tr><td>已有设备监控</td><td>频率等独立旁证和采样时间</td><td>设备匹配、基线与新鲜度。低频监控不能用于补齐设备时间轴。</td></tr></table></figure>
<h3>能否减少观测量</h3>
<p>15 个逻辑时间量不等于 15 个新增设备事件。若确认 K 就是 R 的最后写入，可复用同一记录。R 与 S 即使数值相同也不能据此合并。Q、P 是完整兄弟分支的聚合量，缺成员时不可用。起止差可由已有同口径摘要替代，但跨流排程仍需时间关系。</p>
<p>参见<a href="lightweight.html">A3 轻量采集可行性与现场核对步骤</a>。此页没有增加训练端采集，不依赖全量跟踪，不要求额外同步或集合通信。任何新增点在开销验证前保持关闭。</p>
<p>复现命令　<code>python3 -m modules.step_trace.lab.observation_points</code>。时间线是前一轮 R138 合成样例的独立细化，使用单个目标更新，未替换线上判定。<a href="blocking.html">原三步回放</a> · <a href="xing-collection.html">现场采集字典</a></p>
</section>
<script type="application/json" id="data">__DATA__</script>
<script>
const $=id=>document.getElementById(id),d=JSON.parse($('data').textContent),keys={...d.times,...d.context};
for(const [k,v] of Object.entries(d.modes))$('mode').add(new Option(v,k));
for(const [k,v] of Object.entries(keys))$('drop').add(new Option(k+" · "+v,k));
function chart(t,drop){
let svg=$('timeline');svg.replaceChildren();
function draw(tag,attrs,txt){let el=document.createElementNS("http://www.w3.org/2000/svg",tag);for(let [k,v] of Object.entries(attrs))el.setAttribute(k,v);if(txt!=null)el.textContent=txt;svg.append(el)}
const x=n=>195+n*5.5, text=(a,b,s)=>draw('text',{x:a,y:b,fill:"#17354a","font-size":14},s);
for(let i=0;i<=140;i+=20){draw("path",{d:"M"+x(i)+" 28v390",stroke:"#dae6ea"});text(x(i)-5,20,i)}
text(5,20,"对齐时间 / ms");
const lines=[
["R138 · 计算流","CKR","#356c9a"],["R138 · 通信开始","S","#087765"],["R10 · 输入生产流","A","#087765"],["R10 · 通信流","DE","#087765"],["R10 · 消费等待","NL","#c56b20"],["R10 · 放行到 TP 就绪","LT","#356c9a"],["TP · 其余三人最晚输入","Q","#087765"],["消费分支完成","F","#356c9a"],["其他分支最晚完成","P","#815e9f"],["更新起止","BU","#153c52"]];
lines.forEach(([title,s,c],i)=>{
 const y=51+i*39; text(5,y+5,title);
 const visible=[...s].filter(k=>k!==drop);
 if(s.length>1&&s[0]!==drop&&s[1]!==drop)draw("rect",{x:x(t[s[0]]),y:y-6,width:x(t[s[1]])-x(t[s[0]]),height:12,fill:c,rx:3});
 for(const n of new Set(visible.map(k=>t[k]))){
 const a=x(n),label=visible.filter(k=>t[k]===n).join("/")+" "+n;
 draw("circle",{cx:a,cy:y,r:5,fill:c});text(s.length>1&&n===t[s[0]]&&n!==t[s[1]]?a-49:a+8,y+5,label)
 }
})
}
function show(){
 const r=d.cases[$("mode").value],k=$("drop").value,lost=r.drops[k]||[];
 chart(r.times,k);$("cards").replaceChildren();$("matrix").replaceChildren();
 for(const [id,label] of Object.entries(d.outputs)){
 const el=document.createElement('div'),b=document.createElement('b'),v=r.full[id];
 if(lost.includes(id))el.className="lost";
 b.textContent=lost.includes(id)?"未知":v===null?"未知":typeof v==="number"?v+" ms":v;
 el.append(label,b);$("cards").append(el)
 }
 for(const [id,label] of Object.entries(keys)){
 const tr=$("matrix").insertRow();if(id===k)tr.className="active";
 for(const val of [id,label,id in r.times?r.times[id]+" ms":"成立",r.drops[id].map(x=>d.outputs[x]).join("、")||"无新增缺口"])tr.insertCell().textContent=val
 }
 $("verdict").textContent=k?"删除 "+keys[k]+" 后，"+(lost.length?"无法确认"+lost.map(i=>d.outputs[i]).join("、"):"没有新增缺口。"):"完整证据下，"+({tie:"两条分支并列，单独恢复无收益。",hidden:"其他分支决定完成时间。",early:"通信早于消费需求完成，减少计算不会提前放行。",queue:"最晚输入与最晚通信开始相差 4 ms，传输段仅 1 ms。",release:"实等 32 ms，其中 5 ms 不能归给生产者。",exposed:"R138 的计算恢复后，Step 从 130 ms 缩短至 110 ms。"}[$("mode").value])
}
$("mode").onchange=$("drop").onchange=show;$("reset").onclick=()=>{$("drop").value="";show()};show();
</script></html>
