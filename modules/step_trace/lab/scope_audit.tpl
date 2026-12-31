<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>慢 Step 能定界到哪里？｜Xing4.1 · 场景验收</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f6f8;color:#173447;font:16px/1.7 system-ui,"Microsoft YaHei",sans-serif}
main,.wrap{width:min(1140px,94%);margin:auto}header{background:#102f45;color:white;border-bottom:5px solid #1ba58c}
.wrap{padding:22px 0 28px}nav,.controls,footer{display:flex;flex-wrap:wrap;align-items:center;gap:10px 20px}
nav{justify-content:space-between}nav,header a{color:#a8eade;font-size:14px}a{color:#06695f;text-underline-offset:4px}
h1,h2,h3{line-height:1.35}h1{font-size:clamp(24px,4vw,36px);margin:15px 0 8px}
h2{font-size:22px;margin:0 0 12px}h3{font-size:17px;margin:18px 0 4px}
p{margin:7px 0}section{border:1px solid #d2e0e6;background:white;border-radius:12px;margin:16px 0;padding:22px}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:15px}.grid div{border-left:4px solid #167967;padding-left:12px}
.grid div:nth-child(n+3){border-color:#d8943a}.grid b{font-size:28px;display:block;line-height:1.3}
small,figcaption,.note{font-size:14px;color:#506879}aside{padding:12px 16px;margin:14px 0;background:#e4f4f0;border-left:4px solid #087868}
.warn{border-color:#bc681d;background:#fff1de}figure{margin:16px 0}.wide{overflow-x:auto}svg{width:100%;min-width:740px;display:block}
table{width:100%;border-collapse:collapse;text-align:left;font-size:14px;min-width:790px}td,th{border-bottom:1px solid #dce7ec;padding:10px;vertical-align:top;overflow-wrap:anywhere}
th{background:#dfebf0}tr:nth-child(even){background:#f6f9fb}td:first-child{font-weight:650;width:20%}td:nth-child(2){width:26%}td:nth-child(3){width:24%}
select,input,button{border:1px solid #97acb6;background:white;color:#19394d;font:inherit;padding:6px 8px;border-radius:6px;max-width:100%}
button,summary{cursor:pointer;color:#07695f;font-weight:600}label{max-width:100%}.controls{margin:14px 0}
.tag{display:inline-block;padding:1px 7px;border-radius:6px;background:#e3ebf4;color:#244963;font-weight:bold}
.review{background:#d6f3e8;color:#00664e}.partial{background:#ffedce;color:#864809}.shared_domain{background:#ede7ff;color:#503592}
code,pre{overflow-wrap:anywhere}pre{white-space:pre-wrap;background:#16364d;color:white;padding:10px;border-radius:6px;font-size:13px}
summary{margin:6px 0}footer{margin-bottom:30px}li+li{margin-top:6px}
@media(max-width:720px){section{padding:14px}.grid{grid-template-columns:1fr 1fr}
#matrix,#matrix tbody,#matrix tr,#matrix td{display:block;min-width:0;width:100%}#matrix th{display:none}
#matrix td{border:0;padding:5px 8px}#matrix tr{padding:10px 0;border-top:1px solid #d2e0e6}#matrix tr[hidden]{display:none}}
@media print{body{background:white;font-size:11px}.controls,nav,footer,summary{display:none}.wide{overflow:visible}table,svg{min-width:0}
table,small,.note{font-size:10px}td,th{padding:5px}section{padding:8px}tr,figure,aside{break-inside:avoid}*{print-color-adjust:exact}}
</style>
<header><div class="wrap"><nav><b>STEP TRACE　/　P0.7　/　确定性场景验收</b><a href="xing.html">诊断目录 ↗</a></nav>
<h1>慢 Step 能定界到哪里？</h1><p><a href="requirements.html#r20">R20 · 适用范围</a>　聚焦仍能推进的慢 Step，含极慢后完成的步。超时保留未决，完全 Hang、进程退出和节点离线由独立路线诊断。</p>
<p>先查证据能支持哪些节点，再查还有哪些范围没有核实。固定同一批故障和缺口，只追加健康组，逐条核对两种模拟规模的输出。</p></div></header>
<main>
<section><h2 id="total"></h2><div class="grid" id="summary"></div>
<p class="note">以上按场景计数，每个场景分别在 1024 和 8192 Rank 执行一次。未进入定界、只能到组、保留部分节点都可能是正确结果。合成样本没有客户故障分布或生产时延含义。</p>
<aside><b>值班先看两个字段。</b> <code>review_node_uids</code> 列出可人工复核的节点。<code>node_scope.status</code> 表示整体范围。即使第一项有节点，第二项为 partial 时仍需补证。所有回放均禁止自动驱逐。</aside>
<nav><a href="#matrix-title">逐场景查结果</a><a href="#rules">复核条件</a><a href="#limits">能力缺口与现场任务</a><a href="#replay">复现方法</a></nav></section>
<section><h2>一个成员缺进度，怎样判断还能否定界？</h2>
<figure><div class="wide"><svg viewBox="0 0 1030 237" role="img" aria-label="进度缺失时对比没有迟到线索、只有迟到记录和已有本地证据三种情况">
<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#50798d"/></marker></defs>
<g fill="#e6eff5"><rect x="4" y="77" width="188" height="82" rx="10"/>
<rect x="260" y="5" width="315" height="63" rx="9"/><rect x="260" y="87" width="315" height="63" rx="9"/><rect x="260" y="169" width="315" height="63" rx="9"/></g>
<g fill="#fff0d8"><rect x="636" y="5" width="390" height="63" rx="9"/><rect x="636" y="87" width="390" height="63" rx="9"/></g>
<rect x="636" y="169" width="390" height="63" rx="9" fill="#d9f3e9"/>
<g stroke="#50798d" stroke-width="2" fill="none" marker-end="url(#a)"><path d="M192 118H224V36H256"/><path d="M192 118H256"/><path d="M224 118V200H256"/><path d="M575 36H632"/><path d="M575 118H632"/><path d="M575 200H632"/></g>
<g text-anchor="middle" font-size="16" fill="#163a50">
<text x="98" y="109">连续三个慢步</text><text x="98" y="134">异常成员进度缺测</text>
<text x="417" y="31">无可核实的通信迟到记录</text><text x="417" y="54">无其他直接阶段证据</text>
<text x="417" y="113">TP 组确认 R781 迟到</text><text x="417" y="136">缺本地阶段摘要</text>
<text x="417" y="195">CP 组确认 R884 迟到</text><text x="417" y="218">同卡计算重复延长且频率降低</text>
<text x="831" y="31">只能确认作业变慢</text><text x="831" y="54">缺少可追查的成员</text>
<text x="831" y="113">追查 R781，保留三个可能等待者</text><text x="831" y="136">没有可复核节点</text>
<text x="831" y="195">可复核 uid-n0110，保留 31 个可能等待者</text><text x="831" y="218">整体仍为 partial，暂停交接</text></g></svg></div>
<figcaption>三个独立的固定用例分别为 missing、only_late 和 late_detail。通信记录只决定优先查谁。阶段明细从已有记录读取，不能根据等待时长推断谁是故障源。</figcaption></figure>
<p><b>本轮修正了两个分支。</b> 以前可比且正常的通信被标为证据不足，导致同组独立的计算证据被否决。现在该次操作标为 within_baseline。另一个问题是迟到者缺进度时，原流程跳过已有明细。现在优先保留进度候选，空余名额可查获证实的迟到者。每轮上限仍是 8 个 Rank。</p>
</section>
<section><h2 id="matrix-title">按输入证据核对实际输出</h2>
<p>每行的期望由独立断言给出。展开“核对记录”查看两种规模的实际 UID、可比人数、查询成员、等待成员与复核旁证。</p>
<div class="controls"><label>结论　<select id="state"><option value="">全部</option><option value="review">范围闭合</option><option value="partial">范围未闭合</option><option value="shared_domain">仅共享范围</option><option value="other">其余状态</option></select></label>
<label>检索　<input type="search" id="query" placeholder="场景、UID、缺口或用例名"></label><button id="reset">重置</button><output id="count" aria-live="polite"></output></div>
<div class="wide"><table id="matrix"><thead><tr><th>场景与用例</th><th>判定所依赖的事实</th><th>两个规模的共同输出</th><th>允许的结论与下一步</th></tr></thead><tbody id="body"></tbody></table></div>
<noscript>请在本地浏览器启用 JavaScript 查看逐项回放记录。页面不发起网络请求。</noscript>
</section>
<section id="rules"><h2>复核条件与停止位置</h2>
<ol>
<li><b>确认慢步。</b> 输入为同一作业和尝试的已完成训练更新。按配置和 tokens 匹配至少五次健康样本。单步耗时严格大于<a href="../../cluster_inspection/docs/step-baseline.html">动态上界</a>为超限。目标步超限且最近十个连续可比更新内至少两次超限即可调查。连续三步才确认持续慢。保存、评估、记录缺失或配置变化会中断计数。现场需先确认日志分母和有效更新语义。</li>
<li><b>找候选。</b> 同步前进度按同角色组比较。每步至少 8 人且覆盖该组至少 90%，32 人组至少 29 人。相对个人健康中位数的增幅为 r，同组增幅中位数为 m。取 min(r, r−m)，需同时达到 3%、6 × 1.4826 × 组内 MAD 和折算后的 5 ms，至少两步命中。组中位增幅达到 10% 且中位绝对增量达到 5 ms，重复两步记共同偏移。主事件中可比的目标步阶段异常、已验证的通信迟到也能独立提供调查线索。</li>
<li><b>辨认通信。</b> 必须有完整成员、同次操作、同字节量、健康就绪差与传输基准、跨 Rank 时钟依据。记就绪差 D，单端误差 e，健康上界 L。若 D−2e &gt; L 且传输不超过健康值 1.10 倍，列出距最晚就绪不超过 2e 的成员，其余列为可能等待。若 D+2e ≤ L，传输超过 1.10 倍时保留通信组，否则该操作在基线内。区间跨界、两类延迟同时出现或证据不全，相关成员暂停复核。</li>
<li><b>节点复核。</b> 同一 Rank、同一 compute、host 或 data 阶段，在事故时同一节点 UID、主机名、Pod UID、物理卡绑定下，至少两步可比且耗时严格超过健康值的 1.10 倍，当前节点需含目标步。<a href="incident-review.html">早期异常</a>按历史步独立复核。每个支持步都须明确排除该阶段的等待，即使没有通信摘要。合成样例将通信前的独立阶段显式标为 true。需要同阶段同资源的支持信号，并检查绑定冲突、相反旁证、已知等待、共同偏移和共享通信。一个节点至少一名成员满足条件，按 UID 合并。</li>
<li><b>旁证限度。</b> 回放分别使用设备频率、CPU PSI、绑定盘读时延。资源至少三份可比健康测量。方向一致的变化需严格超过绝对门槛、健康中位数绝对值的 20% 和健康最大偏差。三项绝对门槛依次为 50 MHz、0.05、5 ms。频率和温度都不是硬件损坏证明。</li>
<li><b>检查闭合。</b> 已执行初筛时，存在成员不足两次可比、未绑定候选、调查中节点、查询截断、相关采集错误或证据冲突等，范围保持 partial。缺失整类观测不能靠通过其他检查来证明完整。review 只表示当前可见证据满足规则。交接另查作业版本、覆盖、审批、检查点和备机。</li>
</ol></section>
<section id="limits"><h2>哪些场景仍不能直接交给 SRE 换机？</h2>
<p>即使输入固定，观测也可能同时符合多种原因。下表区分可修的流程限制、缺失的现场记录，以及在当前观测下无法唯一判断的情况。</p>
<div class="wide"><table><thead><tr><th>场景</th><th>当前能力</th><th>主要缺口</th><th>下一项可验证的工作</th></tr></thead><tbody>
<tr><td>九个独立节点并发</td><td>too_many 两轮读取 8+1，九台进入复核。</td><td>超出时限或查不到的成员单列。</td><td>现场须核实历史记录更正是否会更新证据版本。</td></tr>
<tr><td>专家路由、DSA、Muon Owner、重算改变</td><td>在线依赖上游提供的 comparable。离线可按专家 Token 对照，检查 DSA 桶、Owner、重算及布局变化。</td><td>适配与负载语义。相同作业 tokens 无法证明 Rank 的工作量相等。</td><td>查已有路由和配置摘要。用 <a href="xing-workload.html">负载对照</a>验证负载变化与剩余耗时，缺同负载历史就停止归因。</td></tr>
<tr><td>跨组等待、重叠掩盖、尾部更新</td><td>在线 rank_layout 每人仅一个比较组。可检查目标步的通信记录，不能自动串联整条阻塞链。</td><td>缺消费者需求时刻或前驱标识时，同样的延长可能被掩盖，也可能阻塞更新。</td><td>用同一步、同微批、同操作的已有依赖复核。<a href="xing-dependency.html">离线前驱回查</a>能沿已验证的边从 R10 到 R138。无证据不推断。</td></tr>
<tr><td>RoCE、HCCS 或交换端口异常</td><td>可列受影响通信组。物理邻接仅供调查。现场路径需当次操作的已验证路径、引用及绑定交集。</td><td>多条路径能产生相同组耗时。只有组时间无法识别故障端口。</td><td>核对实际路径、端口映射和同期双端计数。<a href="xing-domains.html">同机、跨机与超节点对照</a>属于离线分析。</td></tr>
<tr><td>多个节点共同取数变慢</td><td>可分别列本地阶段及存储旁证。不能从节点列表反推共享后端故障。</td><td>当前记录不足以区分本地问题与共享服务慢。</td><td>核对存储挂载、服务端时延和不经过同一路径的对照节点，再决定是否交存储侧。</td></tr>
<tr><td>缺关键进度、绑定、基线或只有多步均值</td><td>只能保留已有线索，不能伪造单步时长或用当前部署代替事故绑定。</td><td>采集与数据质量。缺失与零不同。</td><td>核对日志分母、更新号、时钟、拓扑版本、历史快照和已有监控新鲜度。<a href="xing-collection.html">采集项与降级规则</a></td></tr>
<tr><td>挂死、硬故障、训练停步、日志断流</td><td>本流程依赖已完成更新。没有后续更新时无法按连续慢步确认。</td><td>独立告警路径。只看进度停滞不能区分训练阻塞与监控断流。</td><td>先对照最后成功更新、进程与设备健康、采集心跳和调度事件。另行验收故障与无进度告警。</td></tr>
</tbody></table></div>
<aside class="warn"><b>交接前还要核实因果和影响。</b> 仅有局部退化与旁证不能证明它阻塞了全局更新。若没有通信记录或其他上游依赖，在线规则无法自动排除所有传播。先核对工作量和影响，再走<a href="handoff.html">平台核验与人工交接</a>。本次未接客户集群，未测生产 SLA。</aside>
</section>
<section id="replay"><h2>如何复现与维护</h2>
<p>在仓库根目录执行。第一条命令逐条比对并生成此页，期望不符时中止。第二条运行固定场景、通信边界和离线分析测试。</p>
<pre>python3 -m modules.step_trace.lab.scope_audit
python3 -m pytest -q modules/step_trace/tests/test_scope_audit.py modules/step_trace/tests/test_node_scope.py modules/step_trace/tests</pre>
<p>输入由 <code>inject.py</code> 和 <code>scope_audit.py</code> 固定生成，种子 41。候选拓扑采用 TP 4、CP 32、Shard 2、PP 1，Replica 从 4 扩到 32，按每节点 8 个 Rank 构造绑定。8192 是模拟扩展，现场成员清单未核实。仅追加健康成员，原始事故和缺口保持一致。</p>
<p>回放沿用 <code>blind_worker.py</code> 的本地队列和模拟数据源。测量交给 <code>observed_window.py</code>，经 <code>rank_screening.py</code>、<code>fault_isolation.py</code>、<code>resource_evidence.py</code> 和 <code>node_scope.py</code> 输出。用例名、期望与注入答案均不进入诊断输入。页面只在每个断言通过后生成，两种规模分别比对，不以二者碰巧相同代替正确性。</p>
<p>基线为第 1 至 5 步，观察第 6 至 8 步。目标更新完成后模拟查询时刻为 0.5、2.5、6.5 秒。每轮进度最多展开 32 名候选，阶段最多查 8 人、最近 3 步、100 条记录，资源最多查 32 个绑定。已有通信成员和主事件可单独触发拓扑核验。</p>
<p class="note">不新增训练侧采集。补查使用已有摘要，可能增加诊断侧读取量。生产不依赖全量跟踪，新增采集在开销验证前保持关闭。只读回放验证规则与边界。端到端交接时间还取决于更新周期、日志可见性、告警投递、查询和人工操作。</p>
</section>
<footer><a href="node-scope.html">节点复核条件</a><a href="ablation.html#scale">规模对照</a><a href="acceptance.html">冻结样本轮换</a><a href="../../../archive/step_trace/versions/plan.html">开发计划</a></footer></main>
<script type="application/json" id="data">__ROWS__</script>
<script>
"use strict";
const byId=id=>document.getElementById(id);
const rows=JSON.parse(byId("data").textContent);
const labels={normal:"当步正常",pending:"未连续三步",insufficient_baseline:"基线不足",review:"范围闭合",partial:"范围未闭合",shared_domain:"仅共享范围",undetermined:"未定界"};
const group=s=>["review","partial","shared_domain"].includes(s)?s:"other";
function add(parent,tag,text,cls=""){const el=document.createElement(tag);el.textContent=text;el.className=cls;parent.append(el);return el}
function list(xs,prefix=""){return xs.length?xs.map(v=>prefix+v).join("、"):"无"}
byId("total").textContent=rows.length+" 个固定场景，按定界结果分类";
for(const [label,count] of [["有复核节点，范围闭合",rows.filter(x=>x.small.status==="review").length],
 ["未闭合，仍有复核节点",rows.filter(x=>x.small.status==="partial"&&x.small.selected.length).length],
 ["仅共享范围",rows.filter(x=>x.small.status==="shared_domain").length],
 ["暂无复核节点或共享组",rows.filter(x=>!x.small.selected.length&&x.small.status!=="shared_domain").length]]){
 const div=add(byId("summary"),"div","");add(div,"b",count);div.append(label);
}
for(const row of rows){
 const tr=byId("body").insertRow(),a=row.small;
 tr.id="case-"+row.name;tr.dataset.group=group(a.status);
 const title=tr.insertCell();title.append(row.title);add(title,"small","　"+row.name);
 tr.insertCell().textContent=row.evidence;
 const output=tr.insertCell();add(output,"span",labels[a.status],"tag "+a.status);
 add(output,"div",a.selected.length?list(a.selected):"无复核节点");
 if(a.investigate.length)add(output,"div","调查中　"+list(a.investigate));
 if(a.waiting.length)add(output,"div","可能等待　"+a.waiting.length+" 人");
 if(a.common.length||a.shared.length)add(output,"div","保留组　"+list([...a.common,...a.shared]));
 if(a.unbound.length)add(output,"div","未绑定　"+list(a.unbound,"R"));
 const cell=tr.insertCell();cell.append(row.limit);
 const detail=add(cell,"details","");add(detail,"summary","核对记录");
 add(detail,"div","期望　"+row.expected.status+" ／ "+list(row.expected.selected));
 for(const [n,r] of [[1024,row.small],[8192,row.large]]){
  add(detail,"b",n+" Rank 实际");
  add(detail,"div",r.attempts.join(" → ")+" ／ "+list(r.selected));
  add(detail,"div",r.comparable==null?"未进入初筛":"可比 "+r.comparable+" / "+n+"，进度候选 "+r.candidates);
  add(detail,"div","末轮查明细　"+list(r.detail,"R"));
 }
 add(detail,"div","通信　"+list(a.operations));add(detail,"div","可能等待　"+list(a.waiting,"R"));
 for(const s of a.support)add(detail,"div","R"+s.rank+" · "+s.phase+" · Step "+s.supporting_steps.join("/")+" · "+s.metric);
}
function filter(){
 const text=byId("query").value.trim().toLowerCase(),scope=byId("state").value;
 let n=0;
 for(const tr of byId("body").rows){
  tr.hidden=!!((scope&&scope!==tr.dataset.group)||!tr.textContent.toLowerCase().includes(text));
  if(!tr.hidden)n++;
 }
 byId("count").textContent="显示 "+n+" / "+rows.length+" 项";
}
byId("query").oninput=filter;byId("state").onchange=filter;
byId("reset").onclick=()=>{byId("query").value="";byId("state").value="";filter()};
filter();
if(location.hash.startsWith("#case-"))byId(location.hash.slice(1))?.scrollIntoView();
</script></html>
