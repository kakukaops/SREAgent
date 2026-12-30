<section id="guide" class="panel">
<small>P0.3　/　现场接入与验收</small>
<h2>从调查清单到调度回执</h2>
<p>切换到场景 10，核对覆盖缺口对交接的影响。两台节点的本地证据仍可复核。另有四组未完成两步比较，整体范围为 partial，调查仍在等待复查，交接暂停。界面最多列出八个缺证组及各组可比人数，其余显示组数。可对照<a href="ablation.html#scale">两种规模的同故障回放</a>。</p>
<p>先在上方切换前四个场景，观察节点证据、未通过的条件和交接历史。第三个场景中，事故时清单仍在有效期内，但调度快照已指向新的运行尝试，因此不能确认旧交接。第四个场景中，原单计划替换两台，实际只处理了一台，值班人员需要重新核实剩余影响。</p>
<figure style="margin:16px 0;overflow:auto"><svg viewBox="0 0 1020 168" style="min-width:750px;width:100%;display:block" role="img" aria-label="从有效调查、平台核验、人工确认到外部操作和回执，核验失败则停在交接前">
<defs><marker id="arr" markerWidth="7" markerHeight="7" refX="8" refY="5" orient="auto" viewBox="0 0 10 10"><path d="M0 0L10 5L0 10Z" fill="#547a90"/></marker></defs>
<g fill="#e3edf4"><rect x="2" y="6" width="168" height="68" rx="9"/><rect x="211" y="6" width="168" height="68" rx="9"/><rect x="634" y="6" width="168" height="68" rx="9"/></g>
<g fill="#d9f3ea"><rect x="422" y="6" width="168" height="68" rx="9"/><rect x="844" y="6" width="170" height="68" rx="9"/></g>
<rect x="118" y="111" width="354" height="46" rx="8" fill="#ffebce"/>
<g stroke="#547a90" stroke-width="2" marker-end="url(#arr)"><path d="M171 40H206"/><path d="M380 40H417"/><path d="M591 40H629"/><path d="M803 40H839"/><path d="M295 75V107"/></g>
<g text-anchor="middle" font-size="16" fill="#15354b">
<text x="86" y="33">当前调查版本</text><text x="86" y="56">多节点清单</text>
<text x="295" y="33">平台只读快照</text><text x="295" y="56">逐项核验</text>
<text x="506" y="33">人工确认</text><text x="506" y="56">写入交接台账</text>
<text x="718" y="33">SRE 外部操作</text><text x="718" y="56">原调度系统执行</text>
<text x="929" y="33">登记真实回执</text><text x="929" y="56">另行验证恢复</text>
<text x="295" y="140">缺证、过期、范围不一致 → 暂缓交接</text></g></svg></figure>
<h3>值班步骤</h3>
<ol>
<li>在已启用的管理后台打开“慢 Step 处置交接”，点击加载调查，读取本命名空间最近 20 条观测告警。也支持 <code>/handoff.html?task_id=调查ID</code>。本机回放演示模式不开放交接接口。</li>
<li>核对作业、运行尝试、目标 Step、版本、证据和影响范围。只有当前版本已完成、整体范围为 review、节点集合完整一致，且平台各项条件通过时才可确认。可能等待的 Rank 和共享域不能单独作为换机理由。</li>
<li>输入经办人工号和外部操作单号，勾选核对声明并确认。服务器重新读取最新调查和快照。若提示版本变化，请重新核对。提交成功只写台账，不会调用调度、审批或通知服务。工号由操作者填写，本地记录无法独立证明个人身份。</li>
<li>由 SRE 在调度系统中再次核实最新绑定和容量后操作。返回原单，选择全部执行、失败或部分执行、已取消，填写回执编号并勾选实际节点。全部执行要求完整集合，取消要求空集合，部分失败按实际范围记录。旧调查过期仍可补录既有原单的回执。</li>
</ol>
<aside class="message warn">每个调查最多确认一次，并可登记一次终态回执。重复请求按操作单号和内容去重，不覆盖冲突记录。执行结果为人工登记，尚未与调度系统自动对账。登记全部执行后，按<a href="#recovery-guide">恢复核验流程</a>核对新运行和有效训练进度。</aside>
<h3>平台需要发布的快照</h3>
<p>当前仓库没有客户调度、检查点及审批系统的实时接口。由现场可信适配器按作业发布 JSON，采用同目录临时文件写完后原子替换。快照目录只允许可信发布方写入。管理页面不接受浏览器提交的门禁值。缺文件、标识不一致、快照超时或未审批时保留调查线索并阻止交接。</p>
<p>使用 <code>deploy/compose.yaml</code> 叠加 <code>deploy/admin.compose.yaml</code>。宿主机路径为 <code>deploy/input/handoff/&lt;cluster_id&gt;/&lt;namespace&gt;/&lt;run_id&gt;.json</code>，以实际部署的 Compose 所在目录为准。容器只读目录 <code>/handoff-input</code>。台账单独持久化在 <code>handoff-data</code> 卷内。单独更新工具与管理服务的同版镜像及配置，旧调查缺少 Pod UID 时需等待新证据。</p>
<details><summary>展开完整的双机快照样例（模拟客户接口，禁止作为真实审批）</summary>
<pre id="snapshot">__SNAPSHOT__</pre>
</details>
<ul>
<li>identity 必须对应当前运行尝试和目标步。task_id、revision、check_attempt 取当前调查结果。observed_at 是带时区的快照生成时间，不能早于本轮查询完成或晚于服务器当前时间。服务时钟应对齐。</li>
<li>target_node_uids 为完整候选集合，placements 按候选 Rank 的十进制字符串给出当前节点名、节点 UID、Pod UID 与物理卡。沿用已有平台绑定，禁止从卡数推断。</li>
<li>impact_verified 由训练团队核实可比负载、阻塞传播、对全局更新和其他作业的影响。checkpoint_valid、checkpoint_id、rollback_ref 分别来自检查点校验与回退预案。spare_capacity、spare_node_uids 和 compatible_placement 由调度系统针对整个候选集合确认，按每台一台独立替代机核验。operator_approved 和 approval_ref 由已有审批流程提供。引用填编号，不能填凭据。</li>
<li>快照默认最多有效 30 秒，可用 <code>SRE_ADMIN_HANDOFF_MAX_AGE_SECONDS</code> 调整为 1 至 3600 秒。调查自身到期会更早终止确认。默认时长仅供试点，尚未实测现场 SLA。</li>
</ul>
<h3>负载与验收</h3>
<p>每个可见页面每 5 秒读取所选调查、最近快照和台账，提交时再核验。快照单文件上限 200 KiB。建议仅在待交接期间以及平台状态变化时发布，过期重新核实。交接记录按命名空间和调查隔离。按并发值班人数检查数据库锁等待、读量、接口延迟与台账磁盘增长，制定台账保留与备份策略。后端不可用时暂停确认，训练端无新增采样、同步和写盘。</p>
<pre>python3 -m unittest -v modules.admin.tests.test_handoff
python3 -m modules.step_trace.lab.handoff_report</pre>
<p><a href="node-scope.html">节点定界条件</a>　<a href="../../../archive/step_trace/versions/rolling.html">版本与时限</a>　<a href="../../../archive/step_trace/versions/plan.html">开发计划</a>　<a href="xing-collection.html">采集手册</a></p>
</section>
