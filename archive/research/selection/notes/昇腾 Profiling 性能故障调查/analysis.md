# 昇腾离线分析和智能体工具

## 如何把 Profile 变成可复核的证据？

### Takeaway
先验证采集完整性，再按相同 Step 和可比角色做 rank 对照。使用 msprof-analyze 定型统计、Insight 人工复核时间线、msprof-mcp 做限定范围的结构化取证。

### Cited Findings
- `msprof-analyze cluster -m all -d ./cluster_data -o ./output` 可汇总通信时长和通信矩阵；`--agent` 可输出 JSON 到 stdout，结果写在 `cluster_analysis_output`。DB 模式可导出 `cluster_analysis.db`；文本结果包括 `cluster_step_trace_time.csv`、通信算子时长、矩阵以及通信域信息。当前官方仓库支持 msProf DB、Ascend PyTorch Profiler 和 MindSpore Profiler 的 text/DB、msMonitor DB，具体依版本。推荐 Level1 或更高看小通信任务/链路带宽；Level0 能力缩减，master 文档指出 26.3.0 起可用于超大集群基础汇总。没有启用通信采集时可能缺 `analysis.db`。同批次保持原始子目录、`ASCEND_PROFILER_OUTPUT` 和 `profiler_info_*.json`；串批或缺 rank 会令通信矩阵映射不准。部分超大集群可仅携带 `analysis.db` 加 profiler info 做基础汇总，不能据此承诺下钻时间线。官方“相同类型时长差异 >5% 可进一步检查”是启发式，不能设为通用生产阈值。950PR/950DT 的 CCU 场景缺通信矩阵及算子带宽，这是特定设备/场景限制，不能机械套到 910C。 — [官方集群分析指南](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/user_guide/cluster_analyse_instruct.md)
- `msprof-analyze advisor all -d PROFILE_DIR -o OUT_DIR` 给潜在瓶颈建议，可加 `-bp BASELINE_DIR`，也可分别用 `advisor computation` 和 `advisor schedule`。计算侧关注动态 shape、AICPU、算子融合、频率等，调度侧关注 GC、编译、同步 API 等。历史版本数据兼容有约束。报告和建议是线索，仍需与业务数据复核。 — [Advisor 指南](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/user_guide/advisor_instruct.md)
- 高级 recipes 按问题选择。总览 `msprof-analyze -m cluster_time_summary -d ./cluster_data -o ./output` 汇总按 rank/Step 的计算、未重叠通信、重叠通信、Free、等待和传输阶段，表以 μs 为单位；`cluster_time_compare_summary` 可结合 `-bp`；`hccl_sum` Top 通信，`communication_group_map` 域映射，`communication_time_sum` / `communication_matrix_sum` 通信，`communication_bottleneck` 用长通信算子向可能导致等待的 Host/Device 操作追溯；`compute_op_sum` 聚合计算算子，`cann_api_sum` 统计 CANN API，`free_analysis` 看设备长空闲，`pp_chart` 看 Pipeline 阶段。请使用已安装版本的 --help 验证 mode 和参数，master 高级选项说明明确仅部分 recipe 支持 `--rank_list` / `--step_id`，项目本地特定版本跑成功不代表通用。 — [高级分析入口](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/advanced_features/README.md) · [输出表及单位](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/advanced_features/recipe_output_format_introduct.md)
- MindStudio Insight 是可视化复核工具。打开同一次采集时先看 Summary 在计算、通信和空闲上找异常，再在 Communication 比较同域算子，最后用 Timeline 的 Overlap/Host API/NPU task 定位窗口。官方快慢卡教学样例中 rank 15 的首条通信耗时较短，结合高 Free 才形成进一步检查下发、用户代码和 Host 的假设。该样例实际未提供确定 Host 根因。 — [官方系统调优快速入门](https://www.hiascend.com/document/detail/en/mindstudio/2610/visualization_tool/MindStudioInsight/docs/en/quick_start/system_tuning_quick_start.md)
- `msprof-mcp` 是 stdio 分析适配层，官方接入文档列有 `execute_sql`/`execute_sql_to_csv` 读 DB，`analyze_overlap`/`find_slices`/`get_flow_data`/`execute_sql_query` 读时间线，`analyze_kernel_details` 等读 CSV，`analyze_communication`/`analyze_communication_trace` 读通信 JSON，`get_profiler_config` 读采集配置。文档列 Python >=3.11、glibc >=2.34（Perfetto TraceProcessor Shell），应按实际安装版本测试。它提供证据访问，msAgent Profiler 是另一个具备分析工作流的领域智能体。 — [msAgent 接入指南](https://gitcode.com/Ascend/msagent/blob/master/docs/en/user_guide/integration-guide.md) · [msAgent](https://gitcode.com/Ascend/msagent)

### Inferences
- 采集 manifest 保留集群、作业、attempt、全局 Step 与 profile Step 映射、时间基/对齐、rank/device/node、组/角色、工具版本、采集等级、完整性和原始制品引用；工具负责强类型和版本适配。先以放在同一可比角色的各 rank 或 DP 副本为分母，PP 首末 stage 耗时本可不同。
- 先开经过验证的固定 recipe 查询，msprof-mcp 的有限查询做下钻，专项 Agent 用于探索型分析。MCP 安装和标准格式能读取 DB，与字段口径、合并偏差及根因是否成立仍是独立问题。

### Gaps
- 本轮没有连接生产 910C 去验证当前版本所有 recipe、许可、采样开销和数据完整性。技能回归应将这些标成待现场验证。

## 常见性能故障按什么证据下钻？

### Takeaway
以关键路径受损处决定专项分析。等待方向、传输退化、Host 下发、计算和内存压力需要不同的证据组合。

### Cited Findings
- **慢卡/等待**：比较同一 Step、同一个 collective 的同组成员，先查哪些 rank 的计算、空闲或下发异常，再看 Notify Wait / 同步时间与传输时间。算子通信总耗时高的 rank 可能较早到达而在同步点等待；必须结合通信前时间线。资料明确建议优先确认 Profile 有没有覆盖故障 Step、并行策略和 rank→物理节点/设备映射。 — [官方快慢卡案例](https://mindstudio-docs-master.readthedocs.io/zh-cn/latest/msinsight/docs/zh/best_practices/Cluster_Slow_Rank_Analysis/) · [Insight 快速入门](https://www.hiascend.com/document/detail/en/mindstudio/2610/visualization_tool/MindStudioInsight/docs/en/quick_start/system_tuning_quick_start.md)
- **通信传输异常**：通信矩阵记录 src/dst rank、传输类型、字节量、传输时间和带宽；LOCAL/HCCS/PCIe/RDMA 口径不同。对比相同链路类型及可比操作和数据规模，不凭 wait 或一个算子决定链路故障。 — [集群分析输出字段](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/user_guide/cluster_analyse_instruct.md)
- **HostBound/供数**：设备有明显空泡，Host API→CANN→NPU task 时间线揭示算子下发节奏。需要 ftrace 对照 CPU 调度问题时，用 Insight 系统调优的 Linux Kernel Trace/Ftrace Sched；同步类 API 可能在等前一个 NPU 操作，API duration 长本身不是 CPU 慢证据。 — [Insight 系统调优指南](https://mindstudio-docs-master.readthedocs.io/zh-cn/latest/msinsight/docs/en/user_guide/system_tuning/) · [Host Bound 排查](https://www.hiascend.com/document/detail/en/mindstudio/2610/practicalcases/GeneralPerformanceIssue/MindStudio/26.1.0/en/cases/general_performance_issue_troubleshooting_guide/solution_to_top3.md)
- **算子劣化**：先以 `compute_op_sum`、`advisor computation` 或 Insight Timeline 的算子按次数/耗时拆开，同 shape、dtype、op、batch 的正常基线区分额外工作与单次变慢。确认热点后才用细粒度单算子 `msprof op --output=... APP`，Insight 可看 pipe、Roofline、指令/算子活动。此接口适用独立算子开发调优，并不代表训练整体采集。 — [高级 recipes](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/advanced_features/README.md) · [CANN 获取算子 Profile](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/900/programug/Ascendcopdevg/atlas_ascendc_best_practices_10_0008.html)
- **显存异常/OOM**：先看 Memory 曲线和异常阶段定位，Insight 官方支持两种深化数据。运行时分配生命周期、框架外分配和泄漏优先 msMemScope；分配器内存池布局和碎片用 PyTorch Snapshot。 — [MindStudio Insight 内存调优](https://www.hiascend.com/document/detail/en/mindstudio/2610/visualization_tool/MindStudioInsight/docs/en/user_guide/memory_tuning.md)

### Inferences
- 必须区分 rank 的计算到达晚、通信执行慢、与计算重叠减少三类。两侧等待相近不能推出同时到达；duration−wait 是否是传输取决于版本和字段口径；Free 不是 Host、I/O、通信等待或链路坏的判据。只在时钟已校验、同组覆盖足够且关键操作匹配时确认跨 rank 因果；否则只比较本地 duration，并交代缺哪些证据。
- 跨源升级取证：供数查队列、I/O、数据集/批次和 worker 指标；Host 查节点 CPU 限流/抢占、调度与同步依赖；通信查链路同窗口拥塞、错误/重传计数、拓扑和设备事件；算子要据调用数、shape/dtype 筛掉工作量差。根因确认宜在同配置下重跑并验证症状与预测同时消失。

### Gaps
- 用户现有官方双 rank 回放只能验 Profile 查询、数值解读和克制归因。跨 rank 基线和通信组全覆盖、真实 910C 传输故障、现场监控联动需要额外样本。

## 如何职责分配到 Nightingale Skill？

### Takeaway
保留项目已有慢 Step Profile 分支作为事件调查入口，复用官方分析 Skills 和工具的领域取证。先把原始证据、固定查询与专用 Agent 的覆盖验收补齐，再决定是否提取独立通用 Skill。

### Cited Findings
- MindStudio Agent 官方仓库已经有快慢 rank、Profile 数据检查、数据库探索、通信、计算、调度、对比和内存分析 Skills。官方 integration guide 描述其迁移形式，也明确工具依赖。Nightigale 自有 ToolSource 已接入现有专用接口，但不能因为文件同叫 SKILL.md 就认定官方脚本、文件访问或 MCP 工具在夜莺中可直接调用。 — [官方 Profiler Skills](https://gitcode.com/Ascend/msagent/tree/master/skills/profiler) · [官方可移植 Skill/MCP 指南](https://gitcode.com/Ascend/msagent/blob/master/docs/en/user_guide/integration-guide.md) · [SREAgent 现有 Skill](../../../../../modules/step_trace/skills/training-slow-step/SKILL.md) · [SREAgent 接口定义](../../../../../modules/assistant/src/nightingale/sre_tool_source.go)
- 当前项目已提供摘要 `get_training_profile`、异步 `analyze_training_profile` / `get_profile_analysis`、离线导入和向 MindStudio CLI 委派。Skill 已规定离线不查日志、先核对可用 rank/时钟/基线及专项报告覆盖。现有摘要主要是固定 Step 汇总及首个通信样本，不能证明整步通信；现有委派实测有报告只覆盖一侧的例子。 — [Skill](../../../../../modules/step_trace/skills/training-slow-step/SKILL.md) · [导入](../../../../../modules/profiling/src/import_training_profile.py) · [异步分析](../../../../../modules/profiling/src/profile_analysis.py) · [回放报告](../../../../../.sre-demo/msinsight-skill-report.md) · [委派报告](../../../../../.sre-demo/msagent-bridge-report.md)

### Inferences
- 夜莺 Skill 写调查决策、何时需要 Profile、输入覆盖检查、各分支最低证据和报告判定；工具写预置查询、schema/version/单位校验、覆盖、制品管理和审计。优先扩 `get_training_profile` / 独立固定查询工具获得完整 Step 的按组 aggregate、可比算子计数/耗时与 timeline 锚点。专项 Agent 负责探索，运行时确认要求的 rank 确实都有明细，缺时返回 partial。
- 线上采集如需自动化，独立经授权的采集任务只接受已登记作业和预置短窗口/采集配置，返回任务 ID、等待状态、开销、制品与失败信息。先上线离线诊断与采集建议，后续在双卡 910C 试点明确定量采集开销再启用生产采集。CLI 兼容、权限、超时由服务实现。
- 先做四个验收样本：双 rank 官方局部数据（数值正确、等待方向未知）、同组真实单 rank 前置晚到、同组真实传输退化、缺 rank/时钟/基线的降级。专项委派报告漏掉一侧时，SREAgent 仍可引用先前两侧摘要，把专项报告标为单侧。跨故障 Skill 反复用到该能力时再抽取独立 Ascend 性能 Profile 子 Skill。

### Gaps
- 本轮是资料和仓库审查，未新增 Skill、工具或采集能力，未重跑实验。现场依赖 910C 采样、基线和客户操作权限。
