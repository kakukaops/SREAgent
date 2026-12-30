<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>第三轮 · 混合并行 Trace 实验</title>
<style>
*{box-sizing:border-box}body{margin:auto;max-width:1220px;background:#f2f6f8;color:#18334a;font:15px/1.6 system-ui;padding:2vw}nav,section,header{margin-bottom:14px}header,section{border-radius:14px;padding:20px;background:white}header{background:#10324c;color:white}h1,h2,p{margin:5px 0}small{color:#7de0c9}a{color:#076860}button,select{font:inherit;color:inherit;cursor:pointer;border:1px solid #c7d8df;border-radius:7px;padding:6px 10px;background:white;margin:2px}button[aria-pressed=true]{background:#146658;color:white}#summary{background:#def1ec;padding:12px;margin:10px 0;border-radius:8px}.scroll{overflow:auto}#chart{min-width:850px;padding:12px 20px 10px 0}.row{display:grid;grid-template-columns:132px 1fr;align-items:center;border-bottom:1px solid #dfe6eb;height:38px;font-size:14px}.track{position:relative;height:100%;background:repeating-linear-gradient(90deg,#e1e9ee 0 1px,transparent 1px 10%)}.bar{position:absolute;border:none;color:white;height:25px;top:6px;padding:0;margin:0;border-radius:3px;overflow:hidden;font-size:12px;white-space:nowrap}.bar:hover,.bar:focus,.picked{outline:2px solid #122b40;outline-offset:1px;z-index:2}.cause{box-shadow:inset 0 -5px #ffb24c}.tick{position:absolute;transform:translateX(-50%);top:7px;color:#45667b}#info{border-left:4px solid #12796b;padding:12px;background:#f0f6fb;overflow-wrap:anywhere}details{margin-top:8px}summary{cursor:pointer}code{overflow-wrap:anywhere}#desc{min-height:3em}
</style>
<nav><a href="capability.html">客户定界全景图</a>　<a href="../../../archive/step_trace/versions/index.html">回放验收</a>　<a href="sparse.html">第二轮 · 稀疏采样</a>　<a href="../../../archive/step_trace/versions/design.html">技术方案</a>　<a href="budget.html">第四轮 · 采样预算</a></nav>
<header><small>第三轮　 /　 Xing4.1 · A3　 /　 8192 Rank 离线模拟</small>
<h1>同样慢了 20 ms，从哪条轨道开始查？</h1>
<p>每个场景计算 173,568 个逻辑活动。时间轴只展开 Rank 4097 及其通信组，点击活动可查看成员与前序。橙色底边标出影响完成时间的异常增量所在活动。</p></header>
<section><div id="cases"></div><div id="summary" aria-live="polite"></div><p id="desc"></p>
<div id="zooms"></div><div class="scroll"><div id="chart"></div></div>
<label>查看活动 <select id="select"></select></label>
<div id="info"></div></section>
<section><h2>沿同一个 Rank 看三种分组</h2>
<p>示例在域 D16 内按 2 × 2 × 4 切分。R4097 与 R4096 做 TP，与 R4099 做 CP，与 R4101、R4105、R4109 做 EP。三个组都包含 R4097，组长编号用于标识集合活动。RS 属于域 D16，AR 属于跨域复制组 P1。</p>
<p>专家负载场景把 40 个 Token 从 R4101 转给 R4097。EP 组总量不变。对照同量计算场景，两者的 Step 都为 402 ms。仅靠通信等待无法区分。</p>
<h2>采集与定界边界</h2>
<p>分组来自建组记录，专家工作量优先读已有路由摘要，活动起止优先读已有框架事件，路径和告警由平台及网管提供。无实际转发路径时保留通信组。实验不采集生产数据。完整图结果不直接用于节点驱逐，稀疏证据的限制见第二轮。</p>
<p>本图使用<a href="https://arxiv.org/html/2611.22115v2#S3">训练报告 §3.1</a>的通信重叠思路。按一个微批、四个代表层建模，简化前向为注意力、CP、TP、EP 分发、专家计算、合并，反向层内计算折叠。层号从 0 起。这里将每个代表层视作一批融合梯度。分组、时长、路径与告警均为合成假设。</p>
<p>复现命令　<code>python3 -m modules.step_trace.lab.hybrid_report</code></p></section>
<script>
const data=__DATA__;
const labels={healthy:'健康基线',skew:'专家负载',compute:'同量计算',tp:'TP 延迟',cp:'CP 延迟',ep:'EP 分发',hidden:'预取被掩盖',fabric:'共享路径',unmapped:'路径缺失'};
const notes={healthy:'观察 292–297 ms。第 1 层反向、下层 AG、上层 RS 和更早梯度 AR 同时在途。',skew:'R4097 接收 104 个 Token，健康时为 64 个。单位工作耗时相同，先查路由。',compute:'仍为 64 个 Token，计算从 32 增至 52 ms。缺少独立设备证据，只列计算候选。',hidden:'第 0 层 AG 从 6 增至 10 ms，仍在第 1 层反向结束前完成。',fabric:'P0、P1 两个复制组的 AR 同时延长，模拟路径记录与同窗链路告警指向 uplink-0，仅作候选。',unmapped:'与共享路径场景的活动完全相同。撤掉转发记录后，即使有告警也只能定位到 P0、P1。'};
const tracks=[['输入 / 损失 / 更新','input loss update','#45647b'],['前向权重聚合','weights','#5061ac'],['注意力','attention','#16766d'],['上下文 CP','cp','#456eb2'],['张量 TP','tp','#7352a0'],['EP 分发 / 回收','ep combine','#a35b28'],['专家计算','expert','#12766a'],['反向计算','backward','#174970'],['权重预取 AG','ag','#5061ac'],['分片归约 RS','rs','#7f4f99'],['跨域归约 AR','ar','#a34c26']];
const id=x=>document.getElementById(x);
let current='skew',zoom=0,chosen;
const ranges=[['完整 Step',0,410],['放大专家层',120,210],['放大三路重叠',260,340],['同步与更新',300,410]];
function buttons(root,items,selected,click){
 id(root).replaceChildren();
 for(const [key,label] of items){const b=document.createElement('button');b.textContent=label;b.setAttribute('aria-pressed',selected===key);b.onclick=()=>click(key);id(root).append(b)}
}
function pick(key){
 chosen=key;
 const e=data[current].rows.find(x=>x.key===key),base=data.healthy.rows.find(x=>x.key===key);
 id('select').value=key;
 document.querySelectorAll('.bar').forEach(b=>b.classList.toggle('picked',b.dataset.k===key));
 id('info').innerHTML='<b>'+key+'</b>　'+e.a+' → '+e.b+' ms　耗时 '+(e.b-e.a)+' ms　健康 '+(base.b-base.a)+' ms'+(e.work?'　Token '+e.work+' / 健康 '+base.work:'')+
 '<br>参与 Rank　'+e.members.slice(0,6).join('、')+(e.members.length>6?' … 共 '+e.members.length+' 人':'')+
 '<br>直接前序　'+(e.deps.slice(0,4).join('、')||'无')+(e.deps.length>4?' … 共 '+e.deps.length+' 项':'')+
 '<details><summary>展开全部成员与直接依赖</summary>'+e.members.join(' · ')+'<br>'+e.deps.join(' · ')+'</details>';
}
function draw(){
 const d=data[current], [,lo,hi]=ranges[zoom],pct=x=>100*(x-lo)/(hi-lo);
 buttons('cases',Object.entries(labels),current,k=>{current=k;zoom=0;chosen=null;draw()});
 buttons('zooms',ranges.map((x,i)=>[i,x[0]]),zoom,k=>{zoom=k;chosen=null;draw()});
 id('summary').textContent='Step '+d.step+' ms　较健康 +'+d.delta+' ms　｜　'+d.verdict+'　'+d.evidence.join(' · ');
 id('desc').textContent=notes[current]||'组内服务区间增加 20 ms。对照该次操作的全部成员和上游依赖，不能归因于单卡。';
 id('chart').replaceChildren();id('select').replaceChildren();
 function row(label){const r=document.createElement('div');r.className='row';r.innerHTML='<b>'+label+'</b><div class="track"></div>';id('chart').append(r);return r.lastChild}
 const axis=row('时间 / ms');
 for(let i=0;i<=10;i++)axis.insertAdjacentHTML('beforeend','<span class="tick" style="left:'+i*10+'%">'+(lo+(hi-lo)*i/10)+'</span>');
 const visible=d.rows.filter(e=>e.a<hi&&e.b>lo);
 for(const [label,kinds,color] of tracks){
 const lane=row(label);
 for(const e of visible){
 const [kind,layer]=e.key.split('/');
 if(!kinds.split(' ').includes(kind))continue;
 const b=document.createElement('button'),w=pct(Math.min(hi,e.b))-pct(Math.max(lo,e.a));
 b.className='bar'+(d.evidence.includes(e.key)?' cause':'');b.dataset.k=e.key;
 b.style.cssText='left:'+pct(Math.max(lo,e.a))+'%;width:'+w+'%;background:'+color;
 b.title=e.key+' · '+e.a+'–'+e.b+' ms';b.setAttribute('aria-label',b.title);b.onclick=()=>pick(e.key);
 b.textContent=w>3.5&&e.key.split('/').length===3?'L'+layer:'';lane.append(b);
 id('select').add(new Option(e.key,e.key));
 }}
 const preferred=zoom===2?'backward/1/4097':current==='hidden'?'ag/0/D16':'expert/2/4097';
 const has=k=>visible.some(e=>e.key===k);
 pick([chosen,...d.evidence,preferred].find(has)||visible[0].key)
}
id('select').onchange=e=>pick(e.target.value);draw();
</script></html>
