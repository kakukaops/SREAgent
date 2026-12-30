<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Xing4.1｜慢 Step 故障定界与处置决策全景图</title>
<style>
*{box-sizing:border-box}body{margin:auto;max-width:1240px;padding:2vw;background:#edf3f5;color:#19364b;font:15px/1.63 system-ui}header,section{border-radius:16px;background:white;padding:22px;margin-bottom:16px}header{background:#102f46;color:white}small{color:#8fe5ce;letter-spacing:1px}h1,h2,h3,p{margin:6px 0}h1{font-size:clamp(24px,3vw,36px)}a{color:#036656}b{color:#104669}header b{color:#93f1dc}.muted{color:#486477;font-size:14px}.banner,.warn,#total{padding:12px 16px;background:#e4f4ee;border-radius:9px}.warn{background:#fff1db;color:#734514}.map{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:12px 0;text-align:center}.map>div{background:#f1f6fb;padding:12px;border-radius:12px}.map h3{font-size:16px}.box{background:white;border:1px solid #ccdce6;border-radius:9px;padding:9px}.box strong{display:block;color:#086557}.down{color:#337495;font-size:20px;line-height:1.25}.mid{text-align:center}.cap{background:#17526a;border-radius:9px;padding:9px;color:white}.map .cap{margin-top:9px}.source{font-size:13px;color:#486477}button,label{font:inherit;padding:7px 10px;border-radius:8px;background:white;border:1px solid #c6d6e1;cursor:pointer;color:inherit}button:hover,button:focus-visible{outline:2px solid #278f81}button[aria-pressed=true],.active{background:#0c685d;color:white}#presets{display:flex;gap:6px;flex-wrap:wrap;margin:12px 0}#checks{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin:12px 0}input{accent-color:#16765e}label:has(:checked){background:#e5f5ef;border-color:#389984}.scroll{overflow:auto}table{border-collapse:collapse;text-align:left;width:100%;font-size:14px}td,th{padding:9px;border-bottom:1px solid #dae5eb;vertical-align:top}th{background:#edf3f7}#matrix td,#matrix th{white-space:nowrap;padding:6px}#matrix td:first-child{font-weight:bold}#matrix td:nth-last-child(2){border-left:3px solid #1c7e77;font-weight:bold}td.hit{background:#d8f2e7;color:#07584a}td.part{background:#fff0d5;color:#76460a}td.none{color:#647785;background:#f5f7f8}td button{padding:2px 8px}#explain{margin:12px 0;padding:14px;border-left:4px solid #1c7e77;background:#eff6fa}.key{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0}.key span{padding:3px 10px;border-radius:5px;font-size:13px}.split{display:grid;grid-template-columns:1fr 1fr;gap:14px}.heat{display:grid;grid-template-columns:96px repeat(12,1fr);gap:3px;align-items:center;text-align:center;font-size:12px;min-width:415px}.heat i{height:16px;background:#dce8ee;border-radius:2px}.heat i.ok{background:#0a846f}.heat i.err{background:#b83b26}.heat div{text-align:left}summary{cursor:pointer;font-weight:bold}details{margin-top:12px}footer{margin-bottom:20px}code{overflow-wrap:anywhere}
@media(max-width:800px){.map,.split{grid-template-columns:1fr}#checks{grid-template-columns:1fr 1fr}section,header{padding:14px}.map>div{padding:9px}#catalog{min-width:760px}}
@page{size:A3 landscape;margin:11mm}@media print{body{max-width:none;padding:0;background:white;font-size:14px}*{print-color-adjust:exact}section,header{margin:0;padding:10px}#presets,footer,.noprint{display:none}.page{break-before:page}.scroll{overflow:visible}tr,.map,.split{break-inside:avoid}#matrix td,#matrix th{padding:5px}.heat i{height:14px}}
.routes{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:0 0 14px}.routes article{display:flex;flex-direction:column;padding:14px;background:#f1f6fa;border-top:4px solid #196b62;border-radius:10px}.routes article:nth-child(2){border-color:#345c91}.routes article:nth-child(3){border-color:#b7761e}.routes article div{background:white;border-radius:9px;padding:12px;margin:8px 0}.routes article strong{color:#075f55;font-size:17px}.routes article:nth-child(2) strong{color:#2d507d}.routes article:nth-child(3) strong{color:#88540f}.fork{text-align:center;color:#396080;font-size:21px}.brief{background:#edf4fa;display:grid;grid-template-columns:150px 1fr;gap:10px;padding:16px;border-radius:10px}.guide{table-layout:fixed}.guide th:first-child{width:25%}.guide th:nth-child(2){width:36%}.guide tr:nth-child(even){background:#f2f7fa}#next{margin:12px 0}.routes h3{font-size:18px}#next div{padding:12px;border-radius:9px;background:#e9f2f9}#next p{margin:4px 0}#next small{color:#495e71}#total{background:none;font-size:14px;padding:0}.guide{margin-top:10px}
@media(max-width:800px){.routes{grid-template-columns:1fr}.fork{display:none}.brief{grid-template-columns:1fr}.guide,.guide tbody,.guide tr,.guide td{display:block;width:100%}.guide thead{display:none}.guide tr{margin-top:8px}.guide td:first-child{font-weight:bold;color:#134c66}}
@media print{.routes,.brief,#next{break-inside:avoid}.routes article{padding:10px}.guide td{font-size:13px}}
#stepview{border:1px solid #cadbe4;border-radius:12px;padding:14px;margin:12px 0;background:#f8fbfd}
#stepview h3{margin:0}#stepview svg{width:100%;display:block;min-width:870px;font:15px system-ui;fill:#18364c}
#stepview text{text-anchor:middle;dominant-baseline:central}
#stepview .left{text-anchor:start;font-weight:600}
#stepview .seg rect{fill:#e2e9ee;stroke:#a5b6c1;stroke-dasharray:4 2}
#stepview .seen rect{fill:#087568;stroke:none}
#stepview .indirect rect{fill:#ffdf9b;stroke:none}
#stepview .seen text{fill:white}
#stepview .seg{cursor:help}
#stepview .seg:hover rect{stroke:#112d47;stroke-width:2px}
#stepview .tick{stroke:#a9becb;stroke-dasharray:3 3}
#stepview .panel{fill:white;stroke:#d5e4ec}
#stepview .slegend{display:flex;gap:8px;flex-wrap:wrap;padding:6px 0;font-size:14px}
.slegend span{padding:2px 9px;border-radius:5px}
#stepmsg{padding:9px 12px;background:#e4eef7;border-radius:8px}
@media print{#stepview{break-inside:avoid}#stepview svg{min-width:0;max-height:510px}#matrixTitle{break-before:page}}
</style></head><body>
<header><small>昇腾 A3　/　MindSpore　/　Xing4.1　　客户决策指南</small>
<h1>Step 变慢后，该换哪台机器，还是先查共享资源？</h1>
<p>项目目标是缩短从发现降速到决定下一步行动的时间。每次定界都要说清<b>影响范围、可疑对象、处置建议和仍缺的证据</b>。</p>
</header>
<section id="decision">
<p><b>适用范围</b>　以下为证据要求和合成实验。限时多节点清单与恢复尚未通过生产验收。<a href="sla-review.html">慢步定界生产评审</a></p>
<h2>01　先判断，换机有没有依据</h2>
<div class="banner mid"><b>训练日志确认进度下降，吞吐指标交叉核对</b><br>与相同训练阶段、相近工作量的健康窗口比较。先分开预热、恢复、保存和跳步。</div>
<div class="down mid">↓</div>
<div class="mid"><b>沿拖慢完成时间的依赖往前查。谁先偏离？其他慢成员是否都在等它？</b></div>
<div class="fork" aria-hidden="true">↙　　　　　　　　　↓　　　　　　　　　↘</div>
<div class="routes">
<article><h3>个别节点反复先慢</h3><p>同等工作下，同一台机器上的计算反复先变慢。其他成员随后等待，且有独立设备异常支持。</p>
<div><strong>建议进入换机复核</strong><p>列出主机、物理卡、受影响的 Rank 和时间窗。只复核证据指向的范围。</p></div>
<p><b>训练平台与设备运维</b>　核对换卡记录、同机其他卡及异机对照。确认没有共同上游后，评估检查点、备用资源和重启代价，再决定是否驱逐。</p></article>
<article><h3>多个组或节点同时受影响</h3><p>不同主机的通信组共同变慢，或多台主机同时等数据。尚未发现单个成员能解释全部延迟。</p>
<div><strong>暂缓逐台驱逐，查共同路径</strong><p>列出受影响与正常对照组，圈出共有的链路、端口或存储服务。</p></div>
<p><b>网络或存储团队</b>　核对当时转发、切路、双端错误或共享读延迟。若各组都在等同一台主机，回到左侧复核该主机。</p></article>
<article><h3>只有慢现象，或证据冲突</h3><p>仅有平均耗时、部分成员记录，或工作量、采样和时钟条件无法支持先后判断。</p>
<div><strong>保留节点，先缩小排查范围</strong><p>报告最后能证实的位置，例如保存窗口、某个通信组、晚到成员。明确哪些嫌疑仍不能排除。</p></div>
<p><b>训练研发与值班人员</b>　优先查实际工作量、缺失成员或上游记录。若专家多收了 Token，先查路由和负载分配。</p></article>
</div>
<div class="warn"><b>多台一起慢，也可能只有一台先慢。</b> 等待时间最长的 Rank 可能是受害者。若没有证据表明换掉某台机器有助于恢复训练，不建议根据等待排名驱逐。系统提供人工决策依据，不自动换机。</div>
<p class="muted">以下为离线回放和建议的现场验收口径。真实集群的采集能力、定界率和处置用时尚待验证。 <a href="#example">看同一故障的证据变化</a>　<a href="#gaps">查数据缺口</a>　<a href="#assessment">评估现场配置</a></p>
</section>
<section id="example" class="page">
<h2>02　同一个慢 Step，证据多一点，决策怎样改变？</h2>
<p>示例取自<a href="../../../archive/step_trace/versions/index.html">第一轮 8192 Rank 合成回放</a>。正常用时 90 ms，异常用时 130 ms。下表逐行增加能看到的证据。最后一行的现场排除检查是建议的验收条件。</p>
<div class="scroll"><svg viewBox="0 0 1030 215" role="img" aria-label="Rank 4097 反向多用40毫秒，导致组内和跨组归约推迟，Rank 0 等待35毫秒，4097自身最后完成" style="min-width:740px;width:100%">
<rect width="1030" height="215" rx="10" fill="#edf4f8"/>
<g fill="#143650" font-size="15"><text x="18" y="24">时间 / ms</text><text x="206" y="24">0</text><text x="556" y="24">60</text><text x="706" y="24">85</text><text x="794" y="24">100</text><text x="914" y="24">120</text><text x="972" y="24">130</text>
<text x="18" y="64">Rank 4097 · 先慢</text><text x="18" y="112">梯度归约 · 传递延迟</text><text x="18" y="161">Rank 0 · 等待</text></g>
<path stroke="#24766c" stroke-width="32" d="M210 59H570 M210 156H720"/><path stroke="#b74b2e" stroke-width="32" d="M570 59H810"/>
<path stroke="#315c85" stroke-width="32" d="M810 59H960 M810 107H930"/><path stroke="#edc271" stroke-width="32" d="M720 156H930"/>
<path stroke="#18354b" stroke-width="32" d="M960 59H990 M930 156H960"/>
<path stroke="#173a56" stroke-dasharray="4 2" fill="none" d="M810 33V125 M930 91V174"/>
<g fill="white" font-size="15"><text x="256" y="64">取数 → 前向 → 损失 → 反向</text><text x="616" y="64">本地反向多用 40 ms</text><text x="833" y="64">剩余计算 25</text><text x="819" y="112">组内 → 跨组</text><text x="258" y="161">本地工作在 85 ms 已完成</text></g>
<g fill="#173a56" font-size="15"><text x="761" y="161">被动等待 35 ms</text><text x="210" y="197">深色末段为参数更新。Rank 0 在 125 ms 完成，Rank 4097 在 130 ms 完成。</text></g></svg></div>
<table class="guide"><thead><tr><th>本轮能看到什么</th><th>定界到哪里</th><th>此时怎么做</th></tr></thead><tbody>
<tr><td>① 日志与作业指标<br>Step 增加 40 ms</td><td>只能确认作业降速。若日志是多步均值，范围更大。</td><td><b>不换机。</b> 核对更新口径、有效 Token、保存和恢复事件。</td></tr>
<tr><td>② 再有通信组和等待记录<br>Rank 0 等待 35 ms</td><td>Rank 0 所在的复制组 P0 受影响。尚不清楚在等输入，还是网络慢。</td><td><b>先查 P0 的输入。</b> 找出哪个域的梯度分片晚到，保留 Rank 0。</td></tr>
<tr><td>③ 再有同一步跨组 Trace<br>可追到 D16 的组内归约</td><td>沿 P0 回查 D16。Rank 4097 的梯度晚就绪，其他成员被它拖住。</td><td><b>查 4097 和它的上游。</b> 核实它是否多做了工作、等待数据或被前一段拖慢。</td></tr>
<tr><td>④ 再有本段起止、工作量与历史绑定<br>同量反向多用 40 ms</td><td>计算候选映射到 D16-H0 / N1。尚未证明设备异常。</td><td><b>优先复查这一台。</b> 对照其他卡、其他主机与前后多个 Step，核对独立设备事件。</td></tr>
<tr><td>⑤ 多步重复，独立设备告警吻合，已排除共同上游</td><td>支持将 D16-H0 提交换机复核。证据只指向一张卡时也要标明。</td><td><b>由平台决定是否隔离或替换。</b> 处置后在相同负载下验证吞吐和尾延迟是否恢复。</td></tr>
</tbody></table>
<h3>换一组证据，为什么处置方向也要变？</h3>
<div class="split">
<div class="banner"><b>两个组一起慢，先交给网络团队</b><p>另一组模拟中，P0 和 P1 的跨域归约都延长 20 ms。如果实际转发记录显示共用 uplink-0，且同期有链路告警，先核查该路径及对端。若缺转发记录，只能列出 P0 和 P1，不能指定端口。</p></div>
<div class="banner"><b>同样慢 20 ms，先交给训练研发</b><p>Rank 4097 接收的 Token 从 64 增到 104，单位工作耗时不变。先检查专家路由和负载分配。若缺 Token 记录，无法把工作量增加与设备变慢区分开。</p></div>
</div><p class="muted">后两个案例来自<a href="hybrid.html">第三轮独立模拟</a>，与上方 90 → 130 ms 的案例采用不同训练配置。更多数据也可能帮助排除一台原本被怀疑的机器。</p>
</section>
<section id="gaps" class="page"><h2>03　客户能提供哪些数据，决定了哪些问题能答</h2>
<p>按希望做的决策倒查缺口。日志说明当时发生的训练事件，指标帮助比较影响范围，Trace 还原先后依赖，拓扑把活动对应到设备和路径。已有其他来源能证明同一件事时可以复用。</p>
<table class="guide"><thead><tr><th>希望做的决策</th><th>最值得核对的证据</th><th>缺失后如何收窄结论</th></tr></thead><tbody>
<tr><td>是否立即启动排查</td><td><b>日志 + 指标</b>　成功更新、耗时、吞吐、阶段、保存与重启。最后进度要与日志采集心跳对照。</td><td>只有一条长耗时，没有相同阶段基线，先确认是否为正常保存、编译或日志中断。</td></tr>
<tr><td>先查训练代码还是设备</td><td><b>负载指标 + 本地 Trace</b>　同角色实际工作量、同段设备起止、同组对照。查看慢成员是否真的本地多用时。</td><td>只有就绪晚，不能断言这一段执行慢。补该段起点，检查之前的微批。</td></tr>
<tr><td>个别节点还是范围问题</td><td><b>跨组 Trace + 逻辑拓扑</b>　同一步的组成员、梯度就绪、消费者等待、前序边和归约完成。对比正常组。</td><td>只采到一个组时，报告受影响组和可见的晚到成员。不能证明组外没有问题。</td></tr>
<tr><td>是否优先隔离具体节点</td><td><b>历史绑定 + 设备指标和故障日志</b>　把反复先慢的 Rank 对回当时的主机和卡，独立告警、对照组和替代解释一起看。</td><td>没有当时绑定时只报 Rank。没有独立异常证据时列候选，暂不建议换机。</td></tr>
<tr><td>是否转交网络或存储</td><td><b>多组指标 + 访问路径 + 平台事件</b>　网络核实共用路径与双端异常。存储核实多个客户端的取数阻塞、相同后端与读延迟。</td><td>路径未知只列共同受影响对象。存储分支为现场排查建议，尚未完成专项模拟。</td></tr>
</tbody></table>
<div class="warn"><b>采到了多少，要看覆盖的位置。</b> 同一个专家组内的四个时间点，有助于区分本地计算和分发区间。但若异常在另一个组、前一微批或未采的 Step，四个点可能都正常。不能据此排除整台机器或整个集群。</div>
<h3>验收时建议客户拿到这样一张处置单</h3>
<div class="brief"><b>当前建议</b><span>暂缓驱逐。先核查 D16-H0 / N1，同时保留正常对照。</span>
<b>影响与对象</b><span>示例 Step 由 90 增至 130 ms。P0 受影响，4097 先慢，0 被动等待。其他组是否受影响仍待核对。</span>
<b>依据与保留意见</b><span>同量计算多用 40 ms，能够解释整步增量。尚缺重复性与独立设备证据，无法认定硬件故障。</span>
<b>下一步与责任方</b><span>平台核对历史分配和设备事件，训练研发排除负载差异，网络团队核查共享路径。若重复指向同一设备，再提交替换复核。</span></div>
<p class="muted">这是第④阶段的交付样例。建议验收同时记录从告警到首次给出可执行建议的用时、可疑对象是否正确、误建议换机次数和未定界次数。具体目标应由客户与项目组在真实样本上共同确定。</p>
</section>
<section class="page" id="assessment">
<h2>04　勾选已有数据，判断下一步能否行动</h2>
<p>选择一个起点，再按真实情况增减。只勾选已核实字段含义、历史窗口和原始样本的项目。下方结果评估可以开展的检查，不代表已检测到故障。</p>
<div id="presets"></div><div id="checks"></div><div id="total" aria-live="polite"></div>
<div id="stepview">
<h3>一个 Step 里，哪些时间能看见？</h3>
<p>健康步 <b>1046 ms</b> → 慢步 <b>1066 ms</b>。沿时间轴从左到右读，先看三个微批，再看下方两处放大。试着切换「仅进度日志」「计算两点」「EP 四点」和「全选」。</p>
<div class="slegend"><span style="background:#087568;color:white">绿色　有对应计时</span><span style="background:#ffdf9b">黄色　只见部分边界或关联线索</span><span style="background:#e2e9ee">灰色　缺少这段计时</span><span>红线　模拟中的新增耗时</span></div>
<div class="scroll"><svg id="stepchart" viewBox="0 0 1120 540" role="img" aria-label="完整更新包含三个微批，第二个微批专家计算增加20毫秒，末尾通信与反向重叠，计算结束后再等待45毫秒更新"></svg></div>
<div id="stepmsg" aria-live="polite"></div>
<p class="muted">这是<a href="budget.html">第四轮三微批回放</a>，与第 02 节的单微批案例分开。时间数字始终显示模拟真值，颜色按勾选项变化，前提是命中图示操作且时间口径可信。单条日志若覆盖多个更新，只能看到区间均值。图中未展开异步保存和下一步预取。</p>
<noscript>时间线需在浏览器中启用本地脚本。第 1、2、3 微批的计算分别在 332、684、1016 ms 结束，最后等待 45 ms，更新 5 ms。</noscript>
</div>
<div id="next" class="split" aria-live="polite"></div><h3 id="matrixTitle">各场景能定界到哪里？</h3><div class="key"><span style="background:#d8f2e7">绿色 · 满足本行目标的前提</span><span style="background:#fff0d5">黄色 · 只能给出较粗范围</span><span style="background:#f5f7f8">灰色 · 该场景证据不足</span></div>
<div class="scroll"><table id="matrix"><thead><tr><th>希望回答的问题</th><th>A 进度</th><th>A–D 两点</th><th>A–E 四点</th><th>A+B+F 通信</th><th>A–J 全部</th><th>当前勾选</th><th>缺项 / 详情</th></tr></thead><tbody></tbody></table></div>
<div id="explain" aria-live="polite"></div>
<p class="muted">每一行按独立目标评估。绿色表示数据条件允许开展验证，不能当成现场通过率。所有 Rank 比较都要求同角色健康基线、同组完整覆盖、可靠时间对齐和真正命中。若只有本卡时长，可比较同卡历史，不能判定跨卡先后。</p>
<noscript>交互矩阵需启用本地脚本。上方三条路径和下方字段表可直接阅读。</noscript>
</section>
<section class="page"><h2>附录一　采集清单 · 数量与来源分别核对</h2>
<p>数量按本页最小示例计算。作业数值、设备时间点、通信记录和拓扑资料分开计数。相同字段可以跨场景复用。一个数据包包含多项字段，不能用勾选数量推断覆盖率。</p>
<div class="scroll"><table id="catalog"><thead><tr><th>包</th><th>数据及最小样例</th><th>优先来源 / 补采办法</th><th>粒度、开销与缺失降级</th></tr></thead><tbody>
<tr><td>A</td><td>4 项作业进度。区间起止、时区、下沉和累积口径另附</td><td>原始训练日志、已有回调。缺字段时评估主机计数</td><td>按作业原日志周期。无成功更新分母只报窗口变化；无心跳不能区分停步与日志中断</td></tr>
<tr><td>B</td><td>1 份分组快照 + 样本键。启动轮次、更新、微批、角色、层、桶、组版本、操作序号、完整成员</td><td>并行框架建组记录与启动配置，核实丢样和时间误差</td><td>建组或变化时保存。不能按 384 卡或连续 Rank 猜分组</td></tr>
<tr><td>C</td><td>示例 2 项工作量。有效 Token、专家接收 Token。按场景补长度、分块和重算</td><td>装箱器和路由已有主机统计</td><td>每命中成员每段一份。缺实际工作量，不能排除负载不均</td></tr>
<tr><td>D</td><td>2 个时间点。目标段计算开始和输出就绪，例如专家计算或反向计算</td><td>已有生产流事件，缺失时评估 MindSpore Event</td><td>同一组同一操作每人两点。主机提交时间不能替代设备时间</td></tr>
<tr><td>E</td><td>再加 2 个时间点。EP 分发输入就绪、合并结果可用</td><td>复用原有生产与消费边界。无钩子时由框架研发验证最小补点</td><td>与 D 同步抽样，合计每人四点。单靠这四点无法复原完整 DAG</td></tr>
<tr><td>F</td><td>每次通信至少 3 个值。起止、字节数，附类型、组、序号、时间域</td><td>已有 TaskD、msMonitor、msPTI 摘要。核对设备或主机口径</td><td>仅已有受限记录，按组汇总。无操作映射只报区间异常</td></tr>
<tr><td>G</td><td>同一步的前序、生产者、消费者、真实等待起止和 Step 完成边</td><td>已有框架依赖与流事件。若没有，单独评估观测段，不能拼不同步</td><td>只读已有链。判定等待必须排除区间内其他工作，缺边停在最后可证节点</td></tr>
<tr><td>H</td><td>Rank → Pod UID → 主机 → 物理卡 / 端口及生效区间</td><td>调度事件、RankTable 或动态分配与设备插件</td><td>启动、重调度或换卡时更新。无历史绑定不指向机器</td></tr>
<tr><td>I</td><td>同窗独立健康事件、同机异卡及异机同角色对照、重复慢步</td><td>已有 NPU、主机监控及告警。排查共同上游及共享设施</td><td>按原监控周期，每设备一份。孤立告警只做关联</td></tr>
<tr><td>J</td><td>故障时转发路径、多组端点交集、双端计数增量和链路告警</td><td>网络团队提供路径快照、切路和端口监控</td><td>按路径变化及原网管周期。仅有静态连线不认定实际经过</td></tr>
</tbody></table></div>
<p class="warn">新增设备点默认关闭。仅在隔离测试按组每 20 步选 1 步、1 微批、1 层、1 操作，每命中成员最多 4 个新事件。G 若要求额外事件，需替换观测点或维持缺证。固定事件池、队列和输出上限，异步读，满则丢样。禁止额外集合通信、强制同步、阻塞写盘、逐步张量回读及全量跟踪。</p>
</section>
<section class="page"><h2>附录二　同样的事件预算，固定看一个位置还是轮转？</h2>
<p>8192 个模拟 Rank。只在预选的两个 EP 组、三个微批和两层间选择，共 12 个观察位置。每次只看一个位置的四名成员，连续 12 次采样共 192 个事件，另有同成本的健康基线。下面每一行是一处独立的计算拖尾实验，每列是一个采样机会。绿色表示正确找到该位置与 Rank。</p>
<div class="split"><div><h3>固定 · 反复观察第一个位置</h3><div class="scroll"><div id="fixed" class="heat"></div></div></div><div><h3>轮转 · 每次换一个位置</h3><div class="scroll"><div id="rotate" class="heat"></div></div></div></div>
<div id="scores"></div>
<p>固定方案能连续复核同一处异常。轮转方案对持续异常覆盖更广，但一圈只看每处一次，不能单凭本圈满足多次复核。固定每 20 步采一次，12 个位置重访间隔为 240 步。单次异常若落在两次采样之间，两个方案都可能漏掉。</p>
<p class="muted">实验对每处持续异常复用同一份确定性慢步图，改变采样计划与步号。短时对照枚举异常只落在其中一个采样机会的全部位置 × 时机组合。未模拟现实故障分布和采集耗时。仅测计算拖尾，未轮转 TP、CP 和跨域组。</p>
<h2>建议验收顺序</h2>
<ol><li><b>先核样本。</b> 客户提供同一轮训练的正常与异常窗口，核对一次成功更新的定义，任选一个真实通信组回查全部成员。</li>
<li><b>再做盲测。</b> 在隔离环境复放同量计算拖尾、路由倾斜、共享路径、缺样与误差重叠。按场景记录正确对象、错误对象、未定界和误报。不能把未定界算作正常。</li>
<li><b>最后决定上线范围。</b> 交替开关验证吞吐、整体及命中步 P99、CPU、HBM、队列、输出和丢样。与客户先定预算，未达标回退已有日志和设施监控。主机替换需人工确认。</li></ol>
<div class="banner">已验证的是合成回放中的部分判定逻辑。真实 A3 分组、字段可用性、时钟精度、长期采集开销和现场定界率均待验收。自动驱逐、准确定位硬件根因、保证单步异常必捕获不在本次交付范围。</div>
</section>
<footer><a href="xing-collection.html">指标采集手册</a>　<a href="xing-diagnosis.html">诊断思路全解</a>　<a href="xing.html">六阶段诊断目录</a>　<a href="../../../archive/step_trace/reports/Xing4.1-A3-%E5%AE%A2%E6%88%B7%E7%8E%B0%E5%9C%BA%E6%95%B0%E6%8D%AE%E7%A1%AE%E8%AE%A4%E4%B8%8E%E8%A1%A5%E9%87%87.html">现场确认表</a>　<a href="budget.html">四点采样对照</a>　<a href="hybrid.html">完整模拟时间线</a>　<a href="../../../archive/step_trace/versions/index.html">开发验收</a></footer>
<script>
const trials=__TRIALS__;
const id=x=>document.getElementById(x);
const packs=['作业进度','分组与身份','实际工作量','本地计算两点','分发与合并两点','通信摘要','依赖与等待','历史物理绑定','设备独立证据','网络路径证据'];
const configs=['A','ABCD','ABCDE','ABF','ABCDEFGHIJ'];
const scenes=[
['是否发生降速','A','慢窗口','用相同阶段和有效工作量作对照，确认每次成功更新平均耗时。区间平均值不能分解到每个 Rank。','现场核对日志分母'],
['专家负载是否倾斜','ABC','负载差异','比较同角色每个专家实际接收量，排除填充和路由差异。仅有工作量可识别分布变化，不能证明拖慢 Step。','第三轮、第四轮模拟'],
['同量计算是否变慢','ABCD','Rank 候选','核对同组成员、工作量与同卡计算时长。若某成员本地时长增长且输出就绪显著偏晚，列为计算候选。','第四轮模拟'],
['EP 分发是否变慢','ABCDE','分发区间','在成员齐全且时钟可靠时，对照最后输入就绪到首个专家计算的间隔，核实合并边界。区间增长可能包含排队。','第四轮模拟'],
['TP / CP 哪组异常','ABF','异常组','比较同组、同序号、同数据量和同角色基线。区间含被动等待时只列受影响组。','第三轮完整图模拟，摘要适配待验'],
['跨域归约哪组异常','ABF','复制组','关联分片位置和融合批次，核对所有参与域。不能把 384 卡当成真实业务组大小。','第三轮完整图模拟'],
['延迟是否被计算掩盖','ABFG','暴露区间','沿已知消费依赖核对计算结束、结果可用与更新结束。若计算仍未结束，延长部分可被覆盖。','第三轮完整图模拟'],
['谁先慢、谁在等','ABCDFG','已证依赖段','逐组追至最早可证的本地偏离。必须同一步、同一段工作，有前序和等待边。缺一段就停在该段，不能跨步拼接。','第一、二轮模拟'],
['候选 Rank 在哪台主机','ABCDH','历史绑定','用发生时刻匹配启动轮次、Pod UID、主机与卡。这里只回答当时在哪里。','第一轮合成绑定'],
['是否建议复核主机','ABCDFGHI','人工复核','要求多次同量先慢、独立同卡异常、同机异机对照并排除共享上游。未排除共享影响时仍保留候选。','部分模拟，现场审批待验'],
['多组是否共用异常路径','ABFHJ','路径候选','需要至少两个独立组同时变慢、实际路径交集和同期链路证据。只有网管告警不能证明影响训练。','第三轮合成路径模拟']
];
const fallbacks=[[],[],[['ABC','负载对照']], [['ABF','EP 组异常']],[],[],[['ABF','通信区间']], [['ABCD','计算候选'],['ABF','受影响组']], [['ABCD','仅 Rank']], [['ABCDH','仅物理映射'],['ABCD','计算候选'],['ABF','受影响组']], [['ABF','受影响组'],['HJ','设施线索']]];
const presets=[['仅进度日志','A'],['计算两点','ABCD'],['EP 四点','ABCDE'],['通信组','ABF'],['网络排查','ABFHJ'],['主机复核','ABCDFGHI'],['全选','ABCDEFGHIJ'],['清空','']];
const key=i=>String.fromCharCode(65+i);
const missing=(need,have)=>[...need].filter(k=>!have.includes(k));
function stepView(have){
 const has=k=>!missing(k,have).length;
 const state=(need,hint=false)=>has(need)?'seen':hint?'indirect':'';
 const comm=state('BF',has('F')), calc=state('D'), ep=state('DE',has('F')||has('E'));
 const wait=state('G',has('F')), group=has('B');
 let html='';
 function text(x,y,t,c=''){html+='<text x="'+x+'" y="'+y+'" class="'+c+'">'+t+'</text>'}
 function line(x,a,b){html+='<path class="tick" d="M'+x+' '+a+'V'+b+'"/>'}
 function axis(start,end,marks,y,h){
  const x=v=>150+(v-start)*948/(end-start);
  for(const m of marks){line(x(m),y+12,y+h);text(x(m),y,m)}
  return x;
 }
 function block(x,a,b,y,label,status='',tip=''){
  const w=x(b)-x(a);
  html+='<g class="seg '+status+'"><title>'+(tip||label)+' · '+a+'–'+b+' ms · '+(b-a)+' ms</title><rect x="'+x(a)+'" y="'+(y-13)+'" width="'+Math.max(2,w-1)+'" height="26" rx="3"/>';
  if(label)text((x(a)+x(b))/2,y,label);
  html+='</g>';
 }
 function red(x,a,b,y){html+='<path d="M'+x(a)+' '+y+'H'+x(b)+'" stroke="#c34c34" stroke-width="5"/>'}
 function heading(y,t){text(10,y,t,'left')}
 const top=axis(0,1066,[0,332,684,1016,1066],18,103);
 heading(18,'时间 / ms');heading(53,'A　一次更新');
 block(top,0,1066,53,has('A')?'1066 ms　·　作业进度可见，内部阶段需另取证':'1066 ms　·　未勾选作业进度',state('A'));
 heading(87,'训练阶段');
 for(const [i,start,loss,back,end] of [[1,0,242,252,332],[2,332,594,604,684],[3,684,926,936,1016]]){
  block(top,start,start+10,87,'','','输入');
  block(top,start+10,loss,87,'微批 '+i+' · 前向',(has('F')||(i===2&&(has('D')||has('E'))))?'indirect':'');
  block(top,loss,loss+4,87,'','','损失');
  block(top,loss+4,back,87,'',comm,'权重聚合');
  block(top,back,end,87,'反向',i===3&&has('G')?'indirect':'');
 }
 block(top,1016,1061,87,'等',wait,'更新前等待');block(top,1061,1066,87,'','','参数更新');
 red(top,513,533,102);
 text(top(166),117,'取数 → 前向 → 损失 → 反向');
 text(top(508),117,'放大 ① · 前向多出 20 ms ↓');
 text(top(860),117,'放大 ② · 最后一轮梯度同步 ↓');
 heading(151,'放大 ①　第二个微批 · 第 3 个代表层（458–536 ms）');
 const m=axis(458,536,[458,472,478,513,536],178,97);
 heading(210,'计算与通信');
 block(m,458,464,210,'聚合',comm,'权重 AllGather');
 block(m,464,472,210,'注意力');
 block(m,472,475,210,'CP',comm);block(m,475,478,210,'TP',comm);
 block(m,478,481,210,'发',ep,'EP 分发');
 block(m,481,513,210,'专家计算 · 健康时 32 ms',calc);
 block(m,513,533,210,'同量多用 20 ms',calc);
 red(m,513,533,224);
 block(m,533,536,210,'收',ep,'EP 合并');
 heading(253,'D / E 设备点');
 for(const [t,k,dx,desc] of [[478,'E',-70,'478 分发输入'],[481,'D',54,'481 计算开始'],[533,'D',-65,'533 计算结束'],[536,'E',-40,'536 合并可用']]){
  const y=t===536?275:251;
  html+='<path d="M'+m(t)+' 226V'+(y-11)+'" stroke="#8398aa"/><circle cx="'+m(t)+'" cy="230" r="4" stroke="#396579" fill="'+(has(k)?'#087568':'white')+'"/>';
  text(m(t)+dx,y,k+' · '+desc);
 }
 heading(295,'放大 ②　最后一个微批 · 反向与通信重叠 → 等待 45 ms → 更新 5 ms（930–1066 ms）');
 const z=axis(930,1066,[930,956,976,996,1016,1036,1061],323,202);
 heading(355,'计算流');
 block(z,936,1016,355,'反向计算 80 ms',has('G')?'indirect':'');
 block(z,1016,1061,355,'等待梯度 45 ms',wait);
 block(z,1061,1066,355,'更新','','更新 5 ms');
 heading(394,'F　权重聚合');
 heading(433,'F　域内归约');
 heading(472,'F　跨域归约');
 for(let i=0;i<4;i++){
  const ag=[930,936,956,976][i],rs=956+20*i,ar=961+25*i;
  block(z,ag,ag+6,394,'AG',comm);
  block(z,rs,rs+5,433,'RS',comm);
  block(z,ar,ar+25,472,'AR · 第 '+(4-i)+' 层',comm);
 }
 heading(512,'G　完成依赖');
 block(z,961,1016,512,'与反向重叠 55 ms',state('FG',has('F')||has('G')));
 block(z,1016,1061,512,'反向结束后 45 ms',wait);
 id('stepchart').innerHTML=html;
 const local=!has('A')?'缺少进度基线，无法确认本次 Step 变慢。':!group?'日志可确认多用 20 ms，但没有组和操作身份，不能把增量分给某个 Rank。':!has('D')?'缺少专家计算起止，不能确认 20 ms 是否来自本地计算。':!has('C')?'能看见专家计算耗时 52 ms，缺少工作量，不能判断是否多处理了 Token。':'若命中本例，本地计算从 32 增至 52 ms，且接收量同为 64 个 Token。优先复核 Rank 4097 的计算。';
 const tail=has('ABFG')?'健康步和慢步末尾都等了 45 ms。这段等待没有增加，不能解释本次多出的 20 ms。':'末尾 45 ms 是模拟值。需同时核对通信、消费依赖和健康基线，才能判断等待有没有增加。';
 id('stepmsg').innerHTML='<b>按当前选择能判断什么？</b>　'+local+' '+tail;
}
function decision(have){
 const has=s=>!missing(s,have).length;
 const lines=[];
 if(!has('A'))lines.push(['暂不能确认训练降速','先取同阶段的进度与吞吐，验证日志采集是否正常。即使有硬件告警，也不能仅据此认定它拖慢了训练。']);
 else if(!has('B'))lines.push(['先查慢窗口，不建议换机','训练研发先排除保存、重启、跳步与数据量变化。再取本轮实际分组和采样身份，避免把不同角色混在一起。']);
 else{
 const host=has(scenes[9][1]);
 const net=has(scenes[10][1]);
 let local=host?'可评估单机替换':has('ABCDH')?'可列主机候选，暂缓驱逐':has('ABCD')?'先查计算候选 Rank':'暂不能圈定单机';
 let action=host?'若多步重复指向同一卡且排除共同上游，由平台复核替换。字段齐全本身不是换机依据。':!has('C')?'请训练团队核对实际工作量，先排除负载倾斜。':!has('D')?'按同一段工作补起止时间，区分本地多用时与前序晚到。':!has('H')?'按异常时刻补 Rank 到主机和卡的历史映射。':!has('FG')?'补齐同一步的通信与前序依赖，先排除被动等待。':'由设备团队复查重复性、独立设备告警和同机异机对照。';
 lines.push([local,action]);
 lines.push([net?'可查共享路径候选':has('F')?'先圈定受影响通信组':'暂不能判断是否跨组',
 net?'若多个独立组共同变慢，网络团队核实路径交集与双端异常，并排除它们在等待同一个成员。':!has('F')?'补同一次通信的组、操作、时段和字节数。单组局部时间点无法说明其他组的情况。':!has('H')?'先核实受影响组实际绑定的主机和端口。':'补故障时的实际路径和切路记录。没有共同路径证据，先查各组最晚输入。']);
 }
 id('next').innerHTML=lines.map(([title,action])=>'<div><b>'+title+'</b><p>'+action+'</p></div>').join('');
}
let detail=9;
function evaluate(i,have){
 const [,need,goal]=scenes[i], absent=missing(need,have);
 if(!absent.length)return ['hit',goal];
 for(const [requires,label] of fallbacks[i])if(!missing(requires,have).length)return ['part',label];
 return have.includes('A')?['part','仅慢窗口']:['none','证据不足'];
}
function draw(){
 const have=packs.map((_,i)=>id(key(i)).checked?key(i):'').join('');
 document.querySelectorAll('#presets button').forEach((b,i)=>b.setAttribute('aria-pressed',have===presets[i][1]));
 const events=2*Number(have.includes('D'))+2*Number(have.includes('E'));
 const goals=scenes.filter((_,i)=>evaluate(i,have)[0]==='hit').length;
 id('total').textContent='已选 '+have.length+' / 10 个证据包　·　作业指标 '+(have.includes('A')?4:0)+' 项　·　工作量示例 '+(have.includes('C')?2:0)+' 项　·　设备点 '+events+' / 命中成员　·　具备 '+goals+' / '+scenes.length+' 个目标的核验前提';
 stepView(have);
 decision(have);
 const body=id('matrix').tBodies[0];body.replaceChildren();
 scenes.forEach(([label,need],i)=>{
 const tr=body.insertRow();tr.insertCell().textContent=label;
 for(const combination of [...configs,have]){
 const cell=tr.insertCell();[cell.className,cell.textContent]=evaluate(i,combination);
 }
 const b=document.createElement('button'),lack=missing(need,have);
 b.textContent=lack.length?'缺 '+lack.join(' '):'查看依据';
 b.setAttribute('aria-label',label+' '+b.textContent);b.setAttribute('aria-pressed',detail===i);
 b.onclick=()=>{detail=i;draw();id('explain').focus({preventScroll:true});id('explain').scrollIntoView({block:'nearest'})};tr.insertCell().append(b)
 });
 const [title,need,goal,reason,status]=scenes[detail],lack=missing(need,have);
 id('explain').tabIndex=-1;
 id('explain').innerHTML='<b>'+title+'　·　当前上限为'+evaluate(detail,have)[1]+'</b><br>'+reason+'<br><b>目标所需</b>　'+[...need].join(' + ')+'　｜　<b>验证状态</b>　'+status+'<br><b>还需补齐</b>　'+(lack.map(k=>k+' '+packs[k.charCodeAt(0)-65]).join('、')||'无缺包，仍需实测有效性和覆盖率');
}
function select(s){packs.forEach((_,i)=>id(key(i)).checked=s.includes(key(i)));draw()}
packs.forEach((name,i)=>{const label=document.createElement('label');label.innerHTML='<input type="checkbox" id="'+key(i)+'"> '+key(i)+' '+name;label.onchange=draw;id('checks').append(label)});
presets.forEach(([label,s])=>{const b=document.createElement('button');b.textContent=label;b.onclick=()=>select(s);id('presets').append(b)});
select('A');
const scores=[];
for(const mode of ['fixed','rotate']){
 const el=id(mode);let ok=0,seen=0,repeat=0,errors=0;
 el.innerHTML='<div>Rank / 批 / 层</div>'+trials.map((_,i)=>'<span>'+(i+1)+'</span>').join('');
 for(const r of trials){
 const v=r[mode];ok+=v.hits.length;seen+=Number(v.hits.length>0);repeat+=Number(v.hits.length>=2);errors+=v.errors.length;
 const tag='R'+r.rank+' / '+r.mb+' / '+r.layer;
 el.insertAdjacentHTML('beforeend','<div>'+tag+'</div>');
 for(let i=1;i<=12;i++){const cell=document.createElement('i');cell.className=v.hits.includes(i)?'ok':v.errors.includes(i)?'err':'';cell.title=tag+'　第 '+i+' 次 '+(cell.className==='ok'?'命中':cell.className?'错误':'未命中');el.append(cell)}
 }
 scores.push([seen,repeat,ok,errors])
}
id('scores').innerHTML='<table><thead><tr><th>等事件预算</th><th>持续异常至少命中一次</th><th>持续异常至少命中两次</th><th>只持续一个采样机会</th><th>错误定界次数</th></tr></thead><tbody>'+scores.map(([a,b,c,d],i)=>'<tr><td>'+(i?'轮转':'固定')+'</td><td>'+a+' / 12 个位置</td><td>'+b+' / 12 个位置</td><td>'+c+' / 144 种组合</td><td>'+d+'</td></tr>').join('')+'</tbody></table>';
</script></body></html>
