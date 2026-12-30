<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>第四轮 · 采样预算与定界能力</title>
<style>
*{box-sizing:border-box}body{max-width:1200px;padding:2vw;margin:auto;background:#eff4f6;color:#17344b;font:15px/1.6 system-ui}a{color:#006956}section,header{background:white;border-radius:14px;padding:20px;margin:14px 0}header{background:#12364f;color:white}h1,h2,p{margin:6px 0}small{color:#8ae3cd}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.grid div{border-radius:10px;background:#e6f4f0;padding:14px}.grid strong{display:block;color:#095e54;font-size:24px}.scroll{overflow:auto}table{width:100%;border-spacing:4px;white-space:nowrap;text-align:left}th,td{padding:4px 7px}td{background:#f0f4f7}button{color:inherit;font:inherit;cursor:pointer;background:transparent;border:2px solid transparent;border-radius:6px;width:100%;text-align:left}td.ok{background:#d1f0e6;color:#075843}td.bad{background:#ffdfce}button[aria-pressed=true],button:hover{border-color:#14658a}#detail{border-left:4px solid #127466;background:#f0f7fa;padding:12px}code{overflow-wrap:anywhere}.muted{font-size:14px;color:#52657a}summary{cursor:pointer}pre{overflow:auto} @media(max-width:680px){.grid{grid-template-columns:1fr}section{padding:12px}}
</style>
<nav><a href="capability.html">客户定界全景图</a>　<a href="../../../archive/step_trace/versions/index.html">回放验收</a>　<a href="sparse.html">稀疏证据</a>　<a href="hybrid.html">混合并行时间线</a>　<a href="../../../archive/step_trace/versions/design.html">技术方案</a></nav>
<header><small>第四轮　/　8192 个模拟 Rank　/　每步 3 个微批 × 4 个代表层</small>
<h1>每个 Rank 只记四个时间点，能查到哪里？</h1>
<p>固定观察同一个专家并行组。增加两个边界可以识别本组分发区间变长，仍无法判断上游 TP、CP 或下游跨域归约是否先慢。</p></header>
<section><h2>同一批慢步，三种采样预算</h2><div id="totals" class="grid"></div>
<p>分母为 10 个合成慢步，另有 2 个对照。每个场景只计一次。同范围要求判定类别和对象都匹配。候选级结论不等于故障主机。各场景没有按真实频率加权，不能用这里的比例预测生产检出率。</p>
<p class="muted">完整模拟图每步 <span id="size"></span> 个活动。健康步 1046 ms，慢步 1066 ms。实验阈值为增量超过 10 ms。各预算均保留作业进度和既有工作量信息。健康基线取第 20 步，观测取第 40 步，错过采样的对照为第 41 步。</p></section>
<section><h2>点击任一采样结论，核对实际用到的证据</h2>
<p>绿色表示与完整图同范围。灰色包括未定界与正常对照。完整图看全部活动，采样分类器只收到当前预算的两条记录，即健康步和观察步。</p>
<div class="scroll"><table><thead><tr><th>构造场景</th><th>完整图参考</th><th>只看进度</th><th>两点 / Rank</th><th>四点 / Rank</th></tr></thead><tbody id="matrix"></tbody></table></div>
<div id="detail" aria-live="polite"></div></section>
<section><h2>四个点怎么放</h2>
<div class="scroll"><svg viewBox="0 0 960 120" style="min-width:680px;width:100%" role="img" aria-label="分发前、专家计算起止、合并返回四个设备边界">
<g stroke-width="28"><path d="M90 55H315 M645 55H870" stroke="#37648e"/><path d="M315 55H645" stroke="#0d796d"/></g>
<path stroke="#12364f" stroke-width="3" d="M90 30V79 M315 30V79 M645 30V79 M870 30V79"/>
<g text-anchor="middle" fill="#14354d"><text x="90" y="21">A 分发输入就绪</text><text x="315" y="21">B 专家计算开始</text><text x="645" y="21">C 专家输出就绪</text><text x="870" y="21">D 合并结果可用</text>
<text x="480" y="101">两点记录 B、C　｜　四点增加 A、D　｜　示意宽度不代表时长</text></g>
<g fill="white" text-anchor="middle"><text x="200" y="61">EP 分发</text><text x="480" y="61">本地专家计算</text><text x="762" y="61">等待与合并</text></g></svg></div>
<p>固定观察 D16 内的 R4097、R4101、R4105、R4109，微批和层从 0 起，选择 mb1、L2。第 20 步和第 40 步各采一次。每次命中，四个成员合计分别新增 0、8 或 16 个事件。对照基线也计入总成本。</p>
<p>同卡时长取 C−B，按实际接收 Token 对照。全组最晚 A 到最早 B 表示分发阶段剩余区间，最晚 C 到最早 D 辅助排除合并异常。每个时刻假设误差 ±1 ms。比较当前区间下界和基线上界，保守增量超过 10 ms 才报告分发候选。区间可能包含排队，不能归因为链路或某台设备。</p>
<h2>生产试点前还缺什么</h2>
<p>优先复用已有日志、路由计数、实际分组及生产流事件。点位缺失时只在同类测试任务评估 MindSpore Event。每 20 步同组选 1 步、固定层与微批，有界事件池、内存队列和输出限额，溢出丢样。比较开关前后的吞吐、整体和命中步 P99、CPU、HBM、输出与丢样。未验证默认关闭。禁止强制同步、额外集合通信、阻塞写盘、逐步张量回读与全量跟踪。</p>
<p>每个场景只注入单一变化。作业级日志和时钟映射在主实验中可用。错过采样、跨组和错微批均保留未定界。不能拼接不同步的证据。若要覆盖更多故障域，优先验证已有通信摘要能否补上 TP、CP 和跨域组的操作身份和输入边界。</p>
<p>复现　<code>python3 -m modules.step_trace.lab.budget_report</code>　测试　<code>python3 -m unittest discover -s modules/step_trace -t .</code></p></section>
<script>
const data=__DATA__,rows=data.results,el=k=>document.getElementById(k);
const names={healthy:'健康对照',skew:'专家负载倾斜',compute:'同量计算拖尾',tp:'TP 延迟',cp:'CP 延迟',ep:'EP 分发延迟',hidden:'预取被掩盖',fabric:'共享路径异常',unmapped:'缺路径映射',other_mb:'拖尾在前一微批',other_group:'拖尾在另一组',other_step:'拖尾在未采步'};
const budgets=['只看进度','两点','四点'];
el('size').textContent=data.activities.toLocaleString('en-US');
budgets.forEach((title,j)=>{
 const n=k=>rows.filter(r=>r.plans[j].score===k).length;
 el('totals').insertAdjacentHTML('beforeend','<div>'+title+'<strong>'+n('同范围')+' / 10 同范围</strong>'+n('未定界')+' 未定界 · '+n('误判')+' 误判 · '+n('误报')+' 误报</div>');
});
function show(i,j){
 const row=rows[i], p=row.plans[j], obs=p.record,base=data.base[obs.points];
 document.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',b.id==='c'+i+'-'+j));
 let h='<b>'+names[row.name]+' · '+budgets[j]+' · '+p.status+'</b>　'+p.score+'<br>观察步 '+obs.step+'　耗时 '+obs.step_ms+' ms　本步采集 '+p.events+' 个事件';
 if(p.target)h+='　'+(p.status==='EP 分发区间'?'EP 组标识 ':'Rank ')+p.target;
 if(p.min_delta)h+='　分发增量下界 '+p.min_delta+' ms';
 if(p.events){
 h+='<div class="scroll"><table><tr><th>Rank</th><th>Token</th><th>A</th><th>B</th><th>C</th><th>D</th><th>本地耗时 / 基线</th></tr>';
 for(const [r,x] of Object.entries(obs.rows)){
 h+='<tr>'+[r,x.work,x.input??'未采',x.ready-x.local,x.ready,x.release??'未采',x.local+' / '+base.rows[r].local+' ms'].map(v=>'<td>'+v+'</td>').join('')+'</tr>';
 }
 h+='</table></div>';
 }else h+='<p>本步无组内时间记录，只能依靠作业进度。</p>';
 h+='<p>完整图参考（仅评估用）　'+row.full.verdict+'　'+row.full.evidence.join(' · ')+'</p><details><summary>查看分类器收到的原始数据</summary><pre>'+JSON.stringify({base,sample:obs},null,2)+'</pre></details>';
 el('detail').innerHTML=h;
}
rows.forEach((r,i)=>{
 const tr=el('matrix').insertRow();tr.insertCell().textContent=names[r.name];tr.insertCell().textContent=r.full.verdict;
 r.plans.forEach((p,j)=>{
 const td=tr.insertCell(),b=document.createElement('button');
 td.className=p.score==='同范围'?'ok':p.score.startsWith('误')?'bad':'';
 b.id='c'+i+'-'+j;b.textContent=p.status;b.onclick=()=>show(i,j);td.append(b)
 });
});
show(rows.findIndex(r=>r.name==='ep'),2);
</script></html>
