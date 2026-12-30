<section class="panel" id="recovery-guide">
<small>P0.4　/　训练恢复核验</small>
<h2>换机完成后，何时可以认定训练恢复</h2>
<p>切换页面顶部的场景 05 至 09。两台目标节点已退出本作业，训练从检查点 #6 重新开始。旧运行最后成功提交的是 #8。只有超过 #8 的有效更新才能贡献新增进度。示例中，首次成功更新距首慢步 72.1 秒，稳定恢复用时 72.7 秒。数据均为合成，现场 SLA 目标尚未设置。</p>
<figure style="overflow:auto;margin:16px 0">
<svg viewBox="0 0 1020 235" style="display:block;min-width:800px;width:100%" role="img" aria-label="第七、八步重算，第九至十三步连续达标，若第十四步再次退化则改报复发">
<g font-size="16" fill="#183951">
<text x="8" y="45">旧运行</text><text x="8" y="132">新运行</text>
<rect x="114" y="14" width="278" height="48" rx="7" fill="#dce9f2"/>
<text x="133" y="45">#6 检查点</text><text x="280" y="45">#8 旧进度</text>
<path d="M160 63V126H211" fill="none" stroke="#547a90" stroke-width="2" marker-end="url(#arr)"/>
<rect x="213" y="100" width="179" height="48" rx="7" fill="#ffe5bb"/>
<rect x="410" y="100" width="480" height="48" rx="7" fill="#c9f0e4"/>
<rect x="908" y="100" width="94" height="48" rx="7" fill="#ffdbcf"/>
<path d="M401 8V190M899 63V190" stroke="#698195" stroke-dasharray="4 4"/>
<g text-anchor="middle"><text x="257" y="131">#7</text><text x="347" y="131">#8</text>
<text x="458" y="131">#9 ✓</text><text x="554" y="131">#10 ✓</text><text x="650" y="131">#11 ✓</text>
<text x="746" y="131">#12 ✓</text><text x="842" y="131">#13 ✓</text><text x="955" y="131">#14 ×</text>
<text x="303" y="178">重算 2 步</text><text x="650" y="178">新增 5 步，耗时和有效吞吐同时达标</text><text x="955" y="178">复发</text></g>
<text x="422" y="44" fill="#006d62">超过旧进度后开始计数</text><text x="710" y="85" fill="#006d62">首次达到连续窗口 ↓</text>
<text x="8" y="220" fill="#526e80">若 #13 耗时仍为 100 ms，但有效 tokens 仅 70，吞吐为 700 tokens/s，连续计数归零。</text>
</g></svg>
</figure>
<h3>值班核对顺序</h3>
<ol>
<li>核对原操作单和完整回执。失败、部分执行或取消时先复核实际影响。即使原告警已解除，仍从原交接记录读取运行身份、检查点、候选 UID 和健康基线。</li>
<li>在同一集群、命名空间和作业内，确认新运行尝试与旧尝试不同，确已加载核验的检查点。用新运行完整节点清单排查残留目标。这里只能证明目标退出该作业，无法由此断言机器已隔离或硬件已修复。</li>
<li>核对回退量、重算量和新增成功更新。跳号、混入预热或评估、未成功提交、负载变化、首慢步不符、时间倒置或证据缺失均暂停核验。等待记录补齐，禁止从等待时间推断故障机器。</li>
<li>新进度每步检查耗时和有效吞吐。达标前退化会清零计数，已达标后再次退化或新运行再告警均报复发。按新运行重新调查，避免复用原单。无自动关单、回滚或驱逐。</li>
</ol>
<h3>怎样采集与发布</h3>
<p>由可信平台在管理后台挂载目录内按调查原子替换 <code>deploy/input/handoff/&lt;cluster_id&gt;/&lt;namespace&gt;/&lt;run_id&gt;/&lt;task_id&gt;.recovery.json</code>。容器根目录为 <code>/handoff-input</code>。管理后台只读，浏览器不能提交恢复状态。所有日期时间必须带时区，使用对齐的时钟。只填引用编号，不填凭据。</p>
<dl>
<dt>原运行健康基线</dt><dd>复用已有 ES 全局成功更新事件与同时间 Prometheus 耗时。在 kind 为 step 的健康事件中取整数 valid_tokens，口径为全局实际参与训练的有效 token 数，排除填充。每个健康更新一个值，至少 5 个同配置、同 tokens 预算的健康训练步。健康吞吐为有效数之和除以耗时总秒数。任一缺失均不以预算代填。旧交接若缺基线，需要人工核验。</dd>
<dt>调度与检查点</dt><dd>从外部操作、检查点加载记录及当前调度清单关联 task_id、operation_id、receipt_ref、old_identity、new_attempt_id、checkpoint_id 和实际处置开始时间。每次快照列出新运行全部去重节点 UID，expected_node_count 取调度期望规模，placement_complete 表示已独立核验覆盖。关联不确定时停止发布。</dd>
<dt>进度与回退</dt><dd>从框架已有全局优化器成功提交日志取 checkpoint_step、旧运行结束前最高提交号 previous_high_water 和新运行最新提交号 through_step。要求编号跨重启连续。回退步数为旧最高号减检查点号。重算数 replayed_updates 为新旧最高号较小值减检查点号。用 contiguous_from_checkpoint 声明确认无缺口、重复或跳步。首慢步号 first_slow_step 为旧事故完整记录中的十进制字符串，不能用告警到达时刻代替。</dd>
<dt>新运行更新</dt><dd>progress_start_at 为首个更新开始时间，first_success_at 为首次成功时间。有重算时提供 last_replay_at。updates 仅含超过旧进度的全部成功训练更新，按号严格递增。每步一条，最多 256 条，不截尾。有效耗时取日志耗时与相邻完成间隔较大者，首步无重算时从更新开始计时。有效吞吐为该步 valid_tokens 除以有效耗时秒数。same_workload_verified 还需由训练团队核对工作量、并行配置与有效计数口径。</dd>
<dt>复发与有效期</dt><dd>从新运行告警历史核实 refired，出现过复发即保留 true。observed_at 为本次平台快照时间。快照及最后成功更新都需在有效期内。平台应防止旧快照覆盖新证据。后台按当前文件复算，台账仅持久化原交接与回执。长期追踪需平台保留历史，窗口超限或过期后无法继续给出稳定结论。</dd>
</dl>
<details><summary>展开场景 08 的完整恢复快照（合成）</summary><pre>__RECOVERY__</pre></details>
<h3>时间线与试点参数</h3>
<p>t0 取首个连续慢步完成时间，t1 取告警入队时间，t2 取人工确认交接时间，t3 取调度开始处置时间，t4 取新运行首次成功更新时间，t5 取首次达到连续窗口的时间。按 t5−t0 核算本次稳定恢复时长。告警入队后的调查预算另算。回执补录时间仅用于核对处置先后。</p>
<pre>SRE_ADMIN_RECOVERY_STEPS=5
SRE_ADMIN_RECOVERY_STEP_RATIO=1.10
SRE_ADMIN_RECOVERY_THROUGHPUT_RATIO=0.90
SRE_ADMIN_RECOVERY_MAX_AGE_SECONDS=60
SRE_ADMIN_RECOVERY_SLA_SECONDS=0</pre>
<p>依次为连续步数（2–256）、单步耗时上限相对健康中位数的倍数（1–2）、最低有效吞吐比例（大于 0 且不超过 1）、有效期秒数（1–3600）及总 SLA 秒数（0 表示未设置）。在部署环境中调整并重新加载管理服务。上述默认值仅供回放和试点。全量验收还需把未决、超时、复发事故单列，不能只统计已恢复样本。</p>
<h3>开销和验收边界</h3>
<p>复用既有日志与调度数据。建议只在核验期间由平台每 5 秒合并发布一次，每单一个文件，单文件不超过 200 KiB，每个可见页面每 5 秒刷新。卡数增加时按作业节点数增长，无逐 Rank 新指标。新增采集开销未知时关闭。禁止为补证引入重度 Profiling、设备同步、额外通信、训练线程写盘或逐步张量回读。</p>
<p>现场先以历史记录影子回放，核对漏报、误报、重算及复发，再对照相同负载下启停适配器的有效吞吐、Step P95/P99、日志延迟、CPU、内存、输出量和查询耗时。缺少有效计数、时钟或完整成员时保留证据缺口。当前没有客户适配器实测、生产开销或 1024 / 8192 卡 SLA 达标结论。</p>
<pre>python3 -m unittest -v modules.admin.tests.test_recovery
python3 -m modules.step_trace.lab.handoff_report</pre>
<p><a href="#case">回到情景选择 ↑</a>　<a href="sla-review.html#budget">时间预算</a>　<a href="xing-collection.html">采集手册</a></p>
</section>
