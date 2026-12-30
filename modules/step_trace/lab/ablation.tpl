<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>慢 Step · 最小采集集与定位能力</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#17354b;background:#eff4f6;font:15px/1.7 system-ui,"Noto Sans CJK SC","Microsoft YaHei",sans-serif}
header{background:#112f45;color:white;border-bottom:4px solid #1bb59e}main,.wrap{width:min(1110px,94%);margin:auto}
.wrap{padding:24px 0}nav,.row{display:flex;align-items:center;gap:10px 20px;flex-wrap:wrap}nav{justify-content:space-between}
header small,header a{color:#adeadd}header p{color:#d3e1ed}h1,h2,h3,p{margin:0}h1{font-size:clamp(25px,4vw,34px);margin:8px 0}
h2{font-size:21px;margin:0 0 8px}h3{font-size:16px;margin:15px 0 5px}h2 span,a{color:#056a60}a{text-underline-offset:4px}
section{margin:16px 0;padding:20px 24px;border:1px solid #d5e3ea;border-radius:12px;background:white}
.note,small{font-size:13px;color:#536f82}select,button{font:inherit;color:inherit;background:white;border:1px solid #99b2c3;border-radius:6px;padding:5px 12px}
button{cursor:pointer}label{font-weight:650}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:16px 0}
.grid div{padding-left:14px;border-left:3px solid #158575}.grid div:last-child{border-color:#e9a54d}
strong{display:block;font-size:26px;line-height:1.5}aside{border-left:4px solid #168578;background:#e8f6f1;padding:12px 16px;margin-top:12px}
.warn{border-color:#dc8a2e;background:#fff3dc}.wide{overflow:auto;margin:10px 0}
table{border-collapse:collapse;width:100%;font-size:14px;text-align:left;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid #e2eaf0;padding:8px 10px;white-space:nowrap}th{background:#edf4f8}tr.active{background:#e6f6f2}
#sources{min-width:785px}#sources td{white-space:normal;overflow-wrap:anywhere;vertical-align:top}#sources td:first-child{width:15%;font-weight:bold}
#sources td:nth-child(2){width:34%}#sources td:nth-child(3){width:23%}
td button{color:#00695e;background:transparent;border:none;text-decoration:underline;text-underline-offset:4px;padding:0}
.bar{width:110px;display:inline-block;height:9px;background:#dce7ee;border-radius:3px;margin-right:10px;overflow:hidden}
.bar i{display:block;height:100%;background:#138778}#loss .bar{width:70px}
#change{margin-bottom:10px;padding:12px;background:#edf4f8;border-radius:8px}
.slots{display:flex;gap:6px;align-items:center;margin:10px 0}.slots b{font-size:14px;padding:6px 10px;border-radius:5px;background:#e4ecf1;color:#466175}
.slots .on{background:#c8efe3;color:#096152}.slots .off{background:#f6ebd9;color:#8b500f}
#schedule{max-width:100%}#chart{display:grid;grid-template-columns:repeat(auto-fit,minmax(214px,1fr));gap:10px;margin-top:12px}
#chart article{border:1px solid #d9e5eb;border-radius:8px;padding:10px}#chart article.good{border-color:#27a493}
figure{margin:10px 0}svg{width:100%;min-width:790px;display:block}
pre{background:#14354d;color:white;border-radius:8px;padding:15px;white-space:pre-wrap;overflow-wrap:anywhere}
code{overflow-wrap:anywhere}footer{padding:4px 0 30px}summary{cursor:pointer;color:#066b61;font-weight:bold;margin-top:12px}
@media(max-width:750px){section{padding:14px}.grid{grid-template-columns:1fr 1fr}.grid div{padding-left:8px}strong{font-size:22px}label{max-width:100%}}
@media print{*{print-color-adjust:exact}.wide{overflow:visible}body{background:white;font-size:12px}section{padding:10px}th,td{padding:4px;font-size:11px}#sources,svg{min-width:0}.bar,#loss .bar{width:40px}tr,aside,article,figure{break-inside:avoid}}
</style>
<header><div class="wrap"><nav><small>STEP TRACE　 /　 P0.6　 /　 离线对照实验</small><a href="xing.html">诊断目录 ↗</a></nav>
<h1>慢 Step 定界，哪些指标不能少？</h1>
<p id="intro"></p></div></header>
<main>
<section>
<div class="row"><label>模拟规模　<select id="size"></select></label><a href="#scale">规模对照</a><a href="#drop">逐项删除</a><a href="#sampling">采样频率</a><a href="#quality">缺失与晚到</a><a href="#minimum">现场采集清单</a></div>
<h3>同一批故障，只改变可读证据</h3>
<div class="grid" id="cards"></div>
<p id="main-result"></p>
<aside><b>优先复用已有记录。</b> 保留成功更新、同角色分组、事故绑定、同步前进度和可比工作量。按计算、主机和取数三类阶段，分别核对设备频率、CPU 压力和存储时延。涉及等待传播或共享通信时还需同组同次的就绪与传输证据。</aside>
<p class="note">“名单匹配”只要求复核节点 UID 集合和故障真值相等。“匹配且闭合”还要求系统返回 review。未决清单也可能与真值相符。真值只能在离线验收时获得。两个指标均以所有有节点故障的样本为分母。覆盖范围限于本算法和本组合成场景，未测训练性能开销。</p>
</section>
<section id="scale"><h2>固定故障组证据，扩容会改变复核名单吗？</h2>
<p>1024 和 8192 Rank 共用一套规则。对照实验在不改变故障组的前提下追加健康组。两种规模都保留同一台有旁证的节点，也都如实标记其他组的证据缺口。</p>
<ol><li><b>按组初筛。</b> 每个 Rank 至少有 5 个可比健康样本。每步每个同角色组至少有 8 个可比样本，且覆盖率达到 90%。这两份模拟拓扑中，32 人的 CP 组需要至少 29 人。组内相对自身和同伴反复偏慢，至少两步命中才进入进度候选。</li>
<li><b>按节点复核。</b> 结合事故时绑定、同阶段重复退化、同资源旁证，并检查传播、组内共同偏移和证据冲突。已验证的通信迟到者也可使用空余名额补查已有明细。仅等待时间长不能判为故障节点。每轮进度候选最多展开 32 个，定向查询最多 8 个 Rank。</li>
<li><b>检查整体范围。</b> 进度初筛中有成员未完成至少两步比较，或有候选因预算未展开时，整体范围为 partial。保留局部复核线索，暂停整单交接。<a href="handoff.html">交接演示的场景 10</a>列出缺证组和可比人数。</li></ol>
<h3>不同进度丢失概率下的回放结果</h3>
<div class="wide"><table><thead><tr><th>进度点丢失概率</th><th>规模</th><th>节点命中</th><th>名单匹配</th><th>匹配且闭合</th><th>匹配但未闭合</th></tr></thead><tbody id="recount"></tbody></table></div>
<p class="note">每个规模按 5 个种子生成缺失位置，同一种子在 21 个场景中复用。上表在两种规模中分别生成事故，故障位置、设备和局部有效样本可能变化。所有节点计数均按事故累计。</p>
<h3>为什么随机丢点 10% 时，两种规模的匹配数仍有差距？</h3>
<p>单独生成两批事故时，名单分别匹配 35 / 75 和 27 / 75。为检验规模本身的影响，另做 105 对回放。保留 1024 Rank 的原始事故、绑定、分组、资源和缺失位置，追加 7168 个健康成员，追加成员的进度点也按 10% 的概率丢失。</p>
<aside><b>105 对的复核名单和范围状态逐对一致。</b> 其中 75 对包含节点故障，两种规模各匹配 35 例。其余 40 例未能完整找出真值节点。两边均未多报节点。一致性只说明这些对照中扩容没有改变判断。具体能定位哪些故障，应逐项核对<a href="scope-audit.html">场景验收记录</a>。</aside>
<p class="note">复现命令为 <code>python3 -m modules.step_trace.lab.paired_loss</code>。这批配对回放独立于上表。恢复缺证时的局部候选后，诊断端会按原上限查询已有阶段明细，缺测期间的读取量可能增加。训练侧没有新增采集。</p>
<h3>固定故障和缺口，只追加健康组</h3>
<p>把 R0 的计算从 50 ms 延长到 95 ms，同时将其设备频率从 1500 MHz 降至 950 MHz。保留前 1024 个 Rank 的输入、分组与物理绑定，扩容时追加 7168 个健康成员。缺测实验只移除第 7、8 步的进度记录。</p>
<div class="wide"><table><thead><tr><th>对照条件</th><th>1024 Rank</th><th>8192 Rank</th></tr></thead><tbody id="controlled"></tbody></table></div>
<aside class="warn">最后一行中，故障组数据齐全。四个其他组缺测后，全作业可比率分别为 87.5% 和 98.4%。修正前，额外的全作业 90% 门槛使 1024 Rank 漏掉该节点。现已移除该门槛，保留每组每步的 90% 要求。第三行中，R0 自身只有一步可比，两种规模都没有足够证据将它列入复核名单。</aside>
<p class="note">复现命令为 <code>python3 -m modules.step_trace.lab.scale_check</code>。这 8 次对照独立于上方指标删减实验。</p>
</section>
<section id="drop"><h2><span>01　</span>每次删除一类证据，会失去哪种定位能力？</h2>
<p>点击指标名称查看哪些场景的名单原本与真值一致，删除后出现偏差。等待、共享通信和同组偏移另行计数。</p>
<div id="change" aria-live="polite"></div>
<div class="wide"><table><thead><tr><th>删除项</th><th>名单匹配</th><th>匹配且闭合</th><th>命中 / 真值节点</th><th>未决</th><th>多报节点</th><th>等待识别</th><th>共享通信</th><th>组内偏移</th></tr></thead><tbody id="drop-table"></tbody></table></div>
<p class="note">“命中”包含部分复核清单中正确的节点。等待识别要求 TP 或 CP 传播例中识别出等待成员。共享通信和组内偏移分别以传输退化例和 CP 全组偏移例计。仅监控等待时长不能判定故障机器。</p>
</section>
<section id="sampling"><h2><span>02　</span>三步慢窗口，采到哪几步才有用？</h2>
<p>假设已有五个健康更新作为基线。故障在第 6 步开始，目标为第 8 步。按相同计划同步保留所有比较组的进度与阶段摘要。其他已有信号保持不变。切换采样周期查看每种对齐位置的结果。</p>
<div class="wide"><table><thead><tr><th>抽样方案</th><th>计划采样比例</th><th>出现匹配的位置</th><th>平均名单匹配率</th><th>平均节点召回率</th></tr></thead><tbody id="periods"></tbody></table></div>
<label>采样周期　<select id="schedule"></select></label>
<div id="chart"></div>
<aside class="warn">周期起点按均匀分布加权，同一保留组合只回放一次。该实验固定三步短故障，并假定已有足量健康样本。长期持续故障的可见性、只采单组的覆盖率和错过基线的影响需要另测。</aside>
</section>
<section id="quality"><h2><span>03　</span>已有日志只读最近两步，能省多少？</h2>
<p id="savings"></p>
<figure class="wide">
<svg viewBox="0 0 1020 174" role="img" aria-label="健康进度样本保留五步，事故进度保留三步。查询阶段摘要可比较三步与两步策略。">
<g font-size="16" text-anchor="middle" fill="#18374e">
<text x="110" y="62">同步前进度</text><text x="110" y="110">阶段明细 · 三步</text><text x="110" y="158">阶段明细 · 两步</text>
<text x="416" y="23">#1 至 #5　健康基线</text><text x="684" y="23">#6</text><text x="808" y="23">#7</text><text x="932" y="23">#8　目标步</text>
<rect x="223" y="36" width="390" height="38" rx="6" fill="#dce9f2"/><text x="418" y="61">每个 Rank 至少 5 个健康进度点</text>
<rect x="223" y="84" width="390" height="86" rx="6" fill="#eff4f6"/><text x="418" y="132">复用已有同负载阶段基准</text>
<g fill="#c9f0e5"><rect x="627" y="36" width="362" height="38" rx="6"/><rect x="627" y="84" width="362" height="38" rx="6"/><rect x="751" y="132" width="238" height="38" rx="6"/></g>
<text x="808" y="61">三步进度全部保留</text><text x="808" y="109">可容忍一个非目标步明细丢失</text>
<rect x="627" y="132" width="114" height="38" rx="6" fill="#ffebc8"/><text x="684" y="157">不读</text><text x="870" y="157">两步均须可用</text>
</g></svg></figure>
<h3>丢失记录后，多少次名单仍然匹配？</h3>
<div class="wide"><table id="loss"><thead><tr><th>设定丢失概率</th><th>进度丢失 · 读三步</th><th>明细丢失 · 读三步</th><th>明细丢失 · 读两步</th></tr></thead><tbody id="loss-table"></tbody></table></div>
<p class="note">丢失实验中每次只改变一种来源。对三步事故窗口内每个 Rank 的每个进度点或整条阶段摘要独立丢弃。各丢失比例及两种读取策略共用对应随机位置，同一规模的 21 个场景复用同一随机位置，每种规模只有 5 组独立掩码。设定概率与实际丢失比例可能有差异。</p>
<h3>为什么已经命中异常节点，仍然无法交出完整清单？</h3>
<p id="gap"></p>
<div class="row"><label for="loss-rate">单个进度点丢失概率</label><input type="range" id="loss-rate" min="0" max="5" step="0.1" value="1"><output id="rate" for="loss-rate"></output></div>
<div id="probability" class="grid" aria-live="polite"></div>
<p class="note">上面是独立丢失假设下的理论计算。任一 Rank 三步至少丢两点的概率 q = 3p²(1−p) + p³。全体 N 个 Rank 都保留至少两个点的概率为 (1−q)ᴺ。未考虑组覆盖门槛、已有缺样、相关丢失与其他证据条件，因此它只描述进度点齐备程度，不能当作名单匹配率。</p>
<h3>明细延迟与复判</h3>
<div class="wide"><table><thead><tr><th>明细最早可见</th><th>名单匹配</th><th>未决</th><th>累计追加查询轮次</th><th>实际返回明细条数</th></tr></thead><tbody id="lag"></tbody></table></div>
<p class="note">从目标更新完成计时，模拟投递在 0.5 秒，复判在 2.5 和 6.5 秒。原始晚到场景固有延迟 2.5 秒，试验延迟取两者较大值。返回条数包含全部样本和重试，按每个 Rank、每步、每阶段一条计，不代表设备事件数、写入字节数或训练吞吐损失。</p>
<aside id="advice"></aside>
</section>
<section id="minimum"><h2><span>04　</span>按目标准备最少证据</h2>
<p>下面列出本次可验证的字段组合。保持完整能力的现场最小集合，还取决于实际工作量、可信的独立旁证和故障类型。表中每类资源仅测试了一种旁证。</p>
<div class="wide"><table id="sources"><thead><tr><th>用途</th><th>已有来源和采集项</th><th>频率与基数</th><th>缺失时的边界</th></tr></thead><tbody>
<tr><td>确认全局变慢</td><td>框架成功更新日志、监控耗时。作业、尝试、步号、时间、阶段、配置、有效 tokens、溢出与耗时</td><td>沿用日志周期。每个全局成功更新一条，按时间对齐</td><td>只有均值保留窗口范围。缺全局耗时无法确认连续慢步</td></tr>
<tr><td>建立同组对照</td><td>启动记录中的成员、角色、通信组和工作量桶。调度与设备清单中的有效期、Rank、Pod UID、节点 UID、物理卡</td><td>启动、变更时更新。每 Rank 每次绑定一条</td><td>缺角色不做同组比较。缺绑定不落到节点</td></tr>
<tr><td>找到退化阶段</td><td>已有同步前进度和 compute、host、data 本地摘要。每个阶段的耗时、健康基准和实际工作量</td><td>原有周期。事故每步每 Rank 最多 1 个进度点、3 条阶段记录，按候选读取</td><td>进度初筛需五个健康进度样本、至少两个可比慢步。迟到者可按通信线索补查。目标步必须有对应阶段证据。负载不可比则保留线索</td></tr>
<tr><td>计算故障</td><td>NPU Exporter 的 npu_chip_info_aicore_current_freq</td><td>现有抓取周期，每物理设备一条序列</td><td>缺频率或其他匹配旁证时只能列为调查对象</td></tr>
<tr><td>主机故障</td><td>节点监控 node_pressure_cpu_waiting_seconds_total 的差分速率</td><td>现有周期，每节点一条序列</td><td>缺 CPU 旁证时不确认主机故障范围</td></tr>
<tr><td>取数故障</td><td>节点监控 node_disk_read_time_seconds_total 与 node_disk_reads_completed_total 同窗差分比值</td><td>现有周期，每块已绑定存储设备两条序列</td><td>缺设备映射、分母为零或缺样时保留未决</td></tr>
<tr><td>传播与共享通信</td><td>已有同组、同次操作的成员就绪、传输区间、操作标识、工作量和时钟误差</td><td>仅复用已有组摘要。成员数与组宽成正比</td><td>缺失时无法可靠区分等待者和共享通信域。禁止凭等待时长判坏机</td></tr>
</tbody></table></div>
<p id="volume"></p>
<aside class="warn"><b>生产开销待验证。</b> 现场先核对既有记录的覆盖率、时间一致性、迟到与丢失。新增采集默认关闭，在同镜像同负载对照中检查有效吞吐、Step P95/P99、主机 CPU、内存、队列峰值、丢样与输出量，通过预算后才按组同步抽样。禁止重度 Profiling、设备强制同步、额外集合通信、阻塞写盘或逐步张量回读。</aside>
<details><summary>方法、复现与限制</summary>
<p>固定随机种子为 17、41、73、101、157。基于 P0.5 常规查询，每轮最多 8 个 Rank、100 条阶段明细和 32 个资源绑定，未启用轮换实验。先在评分进程删除证据，再把匿名测量传给独立诊断进程。各实验使用相同拓扑、随机位置、故障幅度和时间戳。未决与无结果均保留。缺失工作量按不可比降级。全局耗时实验移除当前接口要求的更新耗时。删除同组布局会使进度失去可比较的成员身份。</p>
<p>1024 Rank 使用仓库候选分组。8192 Rank 仅将 Replica 从 4 扩到 32，默认每节点 8 Rank。现场成员未知。健康设施样本间隔 15 秒，并假设末步可取得一次设施样本。真实短故障可能没有对齐的设施样本。样本分层固定，重复使用随机位置，结果不代表实际故障概率。</p>
<pre>python3 -m modules.step_trace.lab.ablation --workers 4
python3 -m unittest modules.step_trace.tests.test_ablation</pre>
</details></section>
<footer class="row"><a href="acceptance.html">P0.5 定界盲测</a><a href="xing-collection.html">完整采集字典</a><a href="node-scope.html">节点复核门槛</a><a href="../../../archive/step_trace/versions/plan.html">开发计划</a></footer>
</main>
<script type="application/json" id="dataset">__DATA__</script>
<script>
"use strict";
const $=id=>document.getElementById(id), d=JSON.parse($("dataset").textContent);
const put=(parent,tag,text="")=>{const el=document.createElement(tag);el.textContent=text;parent.append(el);return el};
const pct=(a,b)=>b?(100*a/b).toFixed(1)+"%":"—";
const pair=(a,b)=>a+" / "+b;
function row(id,cells){
 const tr=put($(id),"tr");for(const v of cells)put(tr,"td",v);return tr;
}
function bar(td,r){
 const track=put(td,"span");track.className="bar";
 put(track,"i").style.width=pct(r.matched,r.positive);
 td.append(pair(r.matched,r.positive));
}
for(const key of ["full",...d.loss.map(rate=>"progress"+rate)]){
 for(const size of d.sizes){
  const r=d.stats[size][key];
  row("recount",[key==="full"?"不额外丢失":key.slice(8)+"%",size,pair(r.hits,r.expected),pair(r.matched,r.positive),pair(r.exact,r.positive),r.matched-r.exact]);
 }
}
for(const test of d.scale_checks){
 row("controlled",[test.label,...test.results.map(r=>(r.selected.length?"定位 "+r.selected.join("、"):"无复核节点")+" · "+(r.status==="review"?"闭合":"未闭合")+" · 可比 "+r.comparable)]);
}
d.sizes.forEach(size=>$("size").add(new Option(size+" Rank",size)));
Object.keys(d.cadence).forEach(label=>$("schedule").add(new Option(label,label)));
$("schedule").selectedIndex=1;
$("intro").textContent=Object.keys(d.cases).length+" 种场景 · "+d.seeds.length+" 个种子 · "+d.sizes.length+" 种规模 · "+Object.keys(d.stats[d.sizes[0]]).length+" 种证据条件，共 "+d.total.toLocaleString("en-US")+" 次合成回放。";
let selected="operations";
const active=()=>d.stats[$("size").value];
function showChange(){
 const r=active()[selected], base=active().full;
 const lost=Object.entries(r.lost).map(([key,count])=>d.cases[key]+" "+count+" 例");
 const box=$("change");box.replaceChildren();
 put(box,"b",selected==="full"?"原始证据":"删除"+d.drops[selected]);
 box.append("　确认慢步 "+pair(r.confirmed,r.n)+"，较原始证据少匹配 "+(base.matched-r.matched)+" 例。");
 put(box,"p",lost.length?"失去匹配的场景包括"+lost.join("、")+"。":
 selected==="operations"?"名单匹配数未变，但失去了对等待传播和共享传输的识别。只看节点召回率会低估这类证据。":"各场景的匹配数量未减少。");
 for(const tr of $("drop-table").rows)tr.classList.toggle("active",tr.dataset.key===selected);
}
function showSlots(){
 const chart=$("chart"),stats=active(),counts=d.cadence[$("schedule").value];
 const total=Object.values(counts).reduce((x,y)=>x+y,0);chart.replaceChildren();
 for(const [key,count] of Object.entries(counts)){
  const bits=key==="full"?7:Number(key.slice(4)),r=stats[key];
  const a=put(chart,"article");if(r.matched)a.className="good";
  put(a,"b","出现 "+count+" / "+total+" 个起始位置");
  const line=put(a,"div");line.className="slots";
  for(let i=0;i<3;i++){const on=bits&(1<<i);put(line,"b","#"+(6+i)+(on?" ✓":" ×")).className=on?"on":"off"}
  put(a,"p","名单匹配 "+pair(r.matched,r.positive)+" 例");
 }
}
function probability(){
 const p=Number($("loss-rate").value)/100,q=3*p*p*(1-p)+p*p*p;
 $("rate").textContent=(p*100).toFixed(1)+"%";
 const cards=$("probability");cards.replaceChildren();
 for(const size of d.sizes){
  const prob=Math.pow(1-q,size);
  put(put(cards,"div",size+" Rank 全员至少两点"),"strong",prob>0&&prob<.0005?"<0.05%":pct(prob,1));
  put(put(cards,"div",size+" Rank 预计缺口成员数"),"strong",(size*q).toFixed(2));
 }
}
$("loss-rate").oninput=probability;probability();
function render(){
 const stats=active(),base=stats.full, recent=stats.recent, seeds=d.seeds.length;
 for(const id of ["cards","drop-table","periods","lag","loss-table"])$(id).replaceChildren();
 for(const [k,a,b] of [["原始 · 名单匹配",base.matched,base.positive],["进度丢失 1% · 名单匹配",stats.progress1.matched,base.positive],
 ["原始 · 匹配且闭合",base.exact,base.positive],["进度丢失 1% · 匹配且闭合",stats.progress1.exact,base.positive]]){
  const card=put($("cards"),"div",k);put(card,"strong",pct(a,b));put(card,"small",pair(a,b)+" 例")}
 const extra=Object.values(stats).reduce((a,r)=>a+r.extra,0),wrong=Object.values(stats).reduce((a,r)=>a+r.wrong_review,0);
 $("main-result").textContent="本规模每种条件 "+base.n+" 例，含 "+base.positive+" 个节点故障和 "+(base.n-base.positive)+" 个对照。全部条件累计多报 "+extra+" 个节点，错误闭合 "+wrong+" 例。";
 for(const [key,label] of Object.entries({full:"原始证据",...d.drops})){
  const r=stats[key],tr=row("drop-table",["","",pair(r.exact,r.positive),pair(r.hits,r.expected),r.unresolved,r.extra,pair(r.wait,2*seeds),pair(r.shared,seeds),pair(r.common,seeds)]);
  tr.dataset.key=key;bar(tr.cells[1],r);
  put(tr.cells[0],"button",label).onclick=()=>{selected=key;showChange();$("change").scrollIntoView({block:"nearest"})};
 }
 for(const [label,counts] of Object.entries(d.cadence)){
  let total=0,wins=0,success=0,hits=0,steps=0;
  for(const [key,count] of Object.entries(counts)){
   total+=count;wins+=stats[key].matched?count:0;success+=stats[key].matched*count;hits+=stats[key].hits*count;
   const mask=key==="full"?7:Number(key.slice(4));steps+=count*[1,2,4].filter(bit=>mask&bit).length;
  }
  row("periods",[label,pct(steps,3*total),pair(wins,total),pct(success,base.positive*total),pct(hits,base.expected*total)]);
 }
 $("savings").textContent="完整保留进度，只保留第 7–8 步的阶段明细供读取。累计返回 "+base.returned+" → "+recent.returned+" 条明细，减少 "+pct(base.returned-recent.returned,base.returned)+"，名单匹配 "+base.matched+" → "+recent.matched+" 例。这是返回内容的离线对照，未缩减线上实际查询范围，训练侧仍需已有记录。";
 for(const rate of [0,...d.loss]){
  const tr=row("loss-table",[rate+"%","","",""]);
  const group=rate?[stats["progress"+rate],stats["phase"+rate],stats["recent"+rate]]:[base,base,recent];
  group.forEach((r,i)=>bar(tr.cells[i+1],r));
 }
 $("gap").textContent="设定进度丢失概率 1% 时，命中节点 "+base.hits+" → "+stats.progress1.hits+" 个，名单匹配 "+base.matched+" → "+stats.progress1.matched+" 例，其中匹配且闭合 "+base.exact+" → "+stats.progress1.exact+" 例。当前程序只要有成员未完成至少两步可比对照，就将范围标为未闭合。已有的异常线索仍能供 SRE 复查，缺测成员不能按健康处理。";
 for(const key of ["full",...d.delays.map(x=>"delay"+x)]){
  const r=stats[key];row("lag",[key==="full"?"原始分布":Number(key.slice(5))/1000+" 秒",pair(r.matched,r.positive),r.unresolved,r.retries,r.returned])
 }
 $("advice").textContent="建议保持三步查询。设定阶段摘要丢失 5% 时，读三步匹配 "+stats.phase5.matched+" 例，读两步匹配 "+stats.recent5.matched+" 例。进度初筛还要求同组可比样本充足。只要有成员无法完成至少两步比较，整体范围就可能保持未决。请在现场优先核对可比成员覆盖和进度缺口。";
 const n=Number($("size").value);
 $("volume").textContent="规模换算　"+n+" Rank 的三步窗口若已有逐步记录，最多涉及 "+(n*3).toLocaleString("en-US")+" 个进度点与 "+(n*9).toLocaleString("en-US")+" 个阶段值。定向查询每轮最多读取 8 × 3 × 3 ＝ 72 条常规阶段记录。两步对照的上限为 48 条。";
 showChange();showSlots();
}
$("size").onchange=render;$("schedule").onchange=showSlots;render();
</script></html>
