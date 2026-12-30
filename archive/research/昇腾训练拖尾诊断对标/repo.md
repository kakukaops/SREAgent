# SREAgent 当前实现与生产差距

## 目前掌握什么？

### Takeaway
当前代码已经串起告警调查、逐 rank 固定边界筛查、历史设备证据，以及在已有可信依赖图上的反事实估计。已验证范围是本地合成回放和离线导入，生产时间线生成仍需现场接入。

### Cited Findings
- 收到慢步告警后，按同轮次配置、tokens、阶段识别连续慢步。筛查消费一个固定同步点之前的逐 rank 指标，示例指标名为 `sre_rank_progress_seconds`，要求可逐 Step 通过原始毫秒锚点对齐，等待另有可选序列且不参加打分。现场需核实计时点、同口径健康窗口和角色组标签。算法以个人健康中位数及同角色同组 median/MAD 作对照，至少两步命中，每组每步至少八人可比且覆盖至少 90%。其他组缺测不抹去局部候选，短名单最多展示八人。— [故障定界设计](../../../modules/step_trace/docs/runtime.md#无设备告警的全作业慢-step-筛查)
- 有同次 collective 的组与序列、完整成员到达值、跨 rank 时钟误差及引用、同操作同字节数的传输和健康基线时，规则可区分晚到和传输变慢。缺证或者偏差落入时钟不确定区间时返回证据不足。— [collective_evidence](../../../modules/step_trace/src/isolation/fault_isolation.py#L79)
- 历史绑定可用只读 K8s 采集和 RankTable、Pod 实际分配、设备盘点重建，按版本关联 rank/Pod/节点/NPU。可加载 A3 端口双端库存，实际网络路径归因仍需同次通信的证据。HCCL/CANN/VRP 现有日志可转换为候选资源旁证，HCCL userRank 保留组内语义。— [历史绑定和证据门禁](../../../modules/step_trace/docs/runtime.md#历史绑定采集与导入)
- 已有离线 Ascend Profiling 逐 rank 摘要导入，包含目标 Step、设备、阶段、首个通信及按 Step 汇总的材料。它用于现成制品核对，阶段累计可能重叠，传输时间另核验。— [Profiling 模块](../../../modules/profiling/docs/README.md)
- 图分析已有实现。观测窗口消费外部提供的 `execution_graph`，字段为 `verified_dependencies` 与 `activities`。算法按依赖最长路径求耗时，接受最多 512 个活动，基准拟合误差大于 10% 不输出收益。对候选关联的最多 8 个资源尝试恢复 1 个或 2 个，按预计收益排序。— [图输入](../../../modules/step_trace/src/evidence/observed_window.py#L329) · [图估计](../../../modules/step_trace/src/isolation/fault_isolation.py#L119)
- 本地已验证 19 个合成场景及 5 个错关联/缺证门禁，两个随机种子的 16 次 1,536-rank 合成盲测，以及 7 个新增实时回放场景的告警和恢复复查。调查调度当前每实例两工作线程、SQLite 持久化、失败重试。恢复仍只读和人工复核。— [系统介绍](../../2026-12-26/system/SREAgent%20%E7%B3%BB%E7%BB%9F%E4%BB%8B%E7%BB%8D.html#validation) · [调查与巡检](../../../modules/step_trace/docs/runtime.md#告警调查与巡检)

### Inferences
- 固定点候选筛查与论文的活动级依赖归因是不同粒度：某点变慢可能被并行工作隐藏，某点正常也可能漏掉别的关键边界。本项目 what-if 侧重在已验证输入上估计资源恢复收益；要做细粒度时，需生成足以覆盖计算/通信重叠的事件依赖图。
- 现有 topology 是资源和历史身份关系，可用于把候选映射到 A3 设备和端口；仍需另建执行因果关系，典型的依赖边来自设备 stream 内顺序、stream wait/record 和 collective 的真实输入就绪与后续消费。
- 第一阶段应验证客户一套真实 MindSpore/HyperParallel 配置的少量关键边界生产者，在当前规则和告警链路复用。第二阶段补事件序列、设备/主机口径和不确定性、异步依赖、关键路径图拟合及多拖尾组合；对证据不全的窗口应显式降级。

### Gaps
- 当前仓库没有经生产验证的 NPU 持续 trace Producer、跨 rank 自动依赖图重建或多 stream 等待链的标准接入。
- 1,536-rank 合成通过不等于 8,192 NPU、多作业、长期运行。需要真实故障、健康、缺样、网络慢和计算慢对照；验证吞吐和 Step 尾延迟开销、诊断延迟、字节/Step、事件覆盖和归因准确率。排查阶段的 CPU/设备/端口旁证可解释候选，但不能在缺失必要时间或路径证据时补出因果关系。
