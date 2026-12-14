# 用昇腾 Profiling 定位训练性能故障

**建议继续把 Profiling 调查方法纳入现有 `training-slow-step` Skill，并将采集、解析和统计交给工具服务。** 线上先用低开销指标确定哪个作业、哪个轮次、哪些 Step 出现异常，再用短窗 Profile 验证具体假设。PyTorch 训练优先用 Ascend PyTorch Profiler，离线先用 `msprof-analyze` 得到固定统计，再用 MindStudio Insight 或 `msprof-mcp` 追到算子、通信域和时间线。已有官方双 rank 文件可以回归离线链路，客户 910C 的在线采集、实际开销和真实异常归因仍需现场验证。 [Ascend PyTorch Profiler 26.2 指南](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/ascend_pytorch_profiler/docs/en/developer_notes/ascend_pytorch_profiler_user_guide.md) · [SREAgent 慢 Step Skill](../../assistant/src/skills/training-slow-step/SKILL.md)

## 先定位异常窗口，再决定是否抓 Profile

从吞吐、Step 时长和各阶段时长开始，按作业、attempt、Step 与 rank 对齐日志和指标。记录 batch、序列长度、数据与并行配置，以及 checkpoint、评估和编译等阶段。优先找到同一作业的正常窗口，或匹配配置和角色的可比 rank。已有 Profile 就先检查覆盖范围。监控已能确定问题并验证恢复时，抓取完整时间线的价值有限。需要区分取数、Host 下发、Device 计算、collective 等待和传输时，再采短窗。 [MindStudio 集群快慢卡案例](https://mindstudio-docs-master.readthedocs.io/zh-cn/latest/msinsight/docs/zh/best_practices/Cluster_Slow_Rank_Analysis/)

故障已过去且当时没有采集时，保留现场日志、指标和轮次映射，等到复现再触发。持续异常优先同作业稳定窗口。周期故障提前把采集窗口对齐到可能发生的 Step，同时留一段正常对照。初试可用 CPU＋NPU 活动、Level0、一次 warmup 和少量 active Step，以中间 Step 为主要分析对象。怀疑 HCCL 时，优先覆盖同一通信组和相同 Step，按版本验证 Level1、通信时长和矩阵是否生成。Runtime、AI CPU、调用栈、shape、内存或 AI Core 计数按假设单项加开。用同配置无采集窗口测量训练扰动、落盘大小及解析开销，采集与解析尽量分开。 [Ascend PyTorch Profiler 采集参数与约束](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/ascend_pytorch_profiler/docs/en/developer_notes/ascend_pytorch_profiler_user_guide.md) · [集群分析采集要求](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/user_guide/cluster_analyse_instruct.md)

## 不开全量 Profiling 的逐 rank 采集

生产上先复用已有训练标记和轻量活动采集，确认原始记录的粒度后再补打点。逐 rank 拖尾筛查需要同一轮次、同一 Step、同一可比组和固定计时边界。主机提交时间、NPU 输入就绪、通信算子开始和实际传输是不同边界，接入时分别标记。

| 工具 | 能采什么 | 接入时核对 |
| --- | --- | --- |
| MindCluster / TaskD 动态轻量打点 | 在配套版本中，MindFormers 提供 Step 标记，MindSpore 提供 Communication、DataLoader、SaveCheckpoint 等标记。通信可单独启停。 | 客户已部署时先请求现有原始样本，核对逐 rank、逐 Step 留存及关键归约身份。轻量打点与全量打点按工具约束分时使用。 [官方采集说明](https://www.hiascend.com/document/detail/zh/mindcluster/72rc1/clustersched/dlug/dl_resume_112.html) |
| msMonitor 的 `npu-monitor` | 基于 dynolog 在线启停，可选 `Marker`、`Communication` 活动，支持按 rank 导出 DB 或 JSONL。 | 官方示例在训练进程启动前配置采集环境及 msPTI 加载。先用同一通信组的一小段 Step 验证输出。文档列出的活动类型与支持落盘的类型有区别，通信落盘先核查 `Communication`。 [npu-monitor 指南](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/user_guide/npumonitor_instruct.md) |
| msPTI | 类似 CUPTI 的昇腾活动和回调接口。Atlas A3 支持的 `HcclMonitor` 可给出通信算子的 NPU 执行起止、设备、流及通信域。 | 出现零时间戳时判为时间缺失。算子开始可能晚于输入就绪，算子执行区间也可能包含等待。按现场版本核对通信活动字段、关联 ID 和丢样。 [A3 支持与接口](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msPTI/docs/en/api_reference/python_api/context/HcclMonitor-start.md) · [HCCL 数据结构](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msPTI/docs/en/api_reference/python_api/context/HcclData.md) |
| msTX 与框架设备事件 | msTX 标识 Step 或自定义阶段。MindSpore Ascend 设备流事件可记录设备侧计时点。 | 复用现有标记。只有归约身份或输入就绪边界缺失时，才在 Trainer／HyperParallel 的正确执行流补点。观察事件自然完成后再读，验证现场版本的读取语义，避免引入每 Step 设备同步。 [MindStudio 工具目录](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/msIT_msTT_user_guide/MindStudio/26.2.0/en/user_guide/mstt_msit_user_guide.md) · [MindSpore 设备事件](https://www.mindspore.cn/docs/en/r2.5.0/api_python/runtime/mindspore.runtime.Event.html) |

验收取同一个通信组、少量相同 Step 的各 rank 原始样本。检查 `attempt_id`、Step、全局 rank、组及世代、归约序号和时钟误差能否对齐。区分输入就绪、提交、开始、完成与已有等待边界。只拿到主机提交时，结论限定为主机侧晚提交候选。对比采集启停前后的吞吐、Step P99、落盘量和事件缺失率。现场实际镜像版本、覆盖与常态开销仍需验证。

需要算子、运行时和跨流时间线时，再选择 `nputrace`、框架 Profiler 或 `msprof` 做短窗口专项采集，使用 `msprof-analyze` 或 MindStudio Insight 分析。完整采集仅作补证。

## 根据作业入口和版本选择采集方式

| 情况 | 工具与操作 | 上线前检查 |
|---|---|---|
| 可以重跑或改 PyTorch 训练代码 | 用 `torch_npu.profiler.profile`，在正确训练边界调用一次 `prof.step()`，使用 `schedule(wait, warmup, active, repeat)` 限定窗口 | 核实采集的 Step 对应框架和业务 Step。梯度累积或自定义训练循环时尤其要检查边界。 [TorchNPU Profiling 指南](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/ascend_pytorch_profiler/docs/en/developer_notes/ascend_pytorch_profiler_user_guide.md) |
| 作业长跑且已经预置动态入口 | 原生优化器场景可在启动前配置 `PROF_CONFIG_PATH`，运行中更新 `profiler_config.json`，选择将来的短窗。自定义优化器或其他循环边界使用预埋的 `dp.init()` 和 `dp.step()` | 同一进程按文档选一种动态机制，留触发余量。指定 rank 的方式与自动解析约束需核实，部分模式需离线解析。 [动态采集指南](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/ascend_pytorch_profiler/docs/en/developer_notes/ascend_pytorch_profiler_user_guide.md) · [PROF_CONFIG_PATH](https://www.hiascend.com/document/detail/en/Pytorch/2610/apiref/ENV/docs/en/environment_variable_reference/PROF_CONFIG_PATH.md) |
| 已部署 msMonitor 动态采集能力 | 通过 dynolog 和 dyno `nputrace` 请求短窗，可按实际版本选择 rank、活动和采集等级 | 核实作业启动前置条件，检查与常驻 `npu-monitor` 是否争用底层资源。 [nputrace 指南](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/user_guide/nputrace_instruct.md) · [msMonitor FAQ](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/support/faq.md) |
| 有独立 CANN 执行入口，或要确认特定算子 | 使用适用版本的 CANN `msprof`，单算子复现可用 `msprof op`。CANN 动态 attach 要求业务启动前满足配置和场景条件 | 容器作业内验证可见性和配置。训练默认走框架采集，CANN attach 的适用范围按目标版本核实。 [CANN 动态采集](https://www.hiascend.com/document/detail/en/CANNCommunityEdition/910/devaids/Profiling/atlasprofiling_16_0016.html) · [单算子采集](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/900/programug/Ascendcopdevg/atlas_ascendc_best_practices_10_0008.html) |

客户 910C 现场用实际 Atlas 产品和 SoC 标识核对 HDK、驱动、固件、CANN/HCCL、PyTorch/TorchNPU、MindStudio 和解析工具的配套。记录采集参数、可读制品、rank 与 Step 覆盖，以及写盘和解析开销。保留 `PROF_*`、框架目录、`profiler_info_*.json` 和解析输出的原结构。登记 run/attempt、全局 Step 与 Profile Step 的映射、Pod UID、rank/device/node、通信组、时间基和时钟校验结果。一条采集记录也要能报告缺 rank、首尾不完整、未知版本和解析失败。 [昇腾产品形态](https://www.hiascend.com/en-sg/document/detail/en/AscendFAQ/ProduTech/productform/hardwaredesc_0001.html) · [版本配套助手](https://www.hiascend.com/en-sg/developer/download/compatibility)

## 用聚合缩小范围，用时间线检验原因

完整采集目录可以先跑官方基线命令，再按症状选择细分分析。运行前用现场版本的帮助确认支持的模式、输入和参数。不同 recipe 对 `--rank_list`、`--step_id` 的支持不同，部分输入格式需要额外解析。保留结果目录及源数据引用。 [官方集群分析](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/user_guide/cluster_analyse_instruct.md) · [Advisor 指南](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/user_guide/advisor_instruct.md) · [高级分析及输出](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/advanced_features/README.md)

```bash
msprof-analyze cluster -m all -d ./cluster_data -o ./cluster_output
msprof-analyze advisor all -d ./cluster_data -o ./advisor_output
```

有同口径正常 Profile 时，符合版本要求的 Advisor 可附加 `-bp BASELINE_DIR`。按 rank/Step 的 `cluster_time_summary` 适合快速定位计算、未重叠通信及空闲差异。进一步查看 Insight 的 Summary、Communication 和 Timeline。专项使用 `msprof-mcp` 时限定制品、表、rank 和窗口，返回数值、单位和源表，减少把整个 trace 或数据库交给模型。 [汇总字段及单位](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/advanced_features/recipe_output_format_introduct.md) · [Insight 系统调优入门](https://www.hiascend.com/document/detail/en/mindstudio/2610/visualization_tool/MindStudioInsight/docs/en/quick_start/system_tuning_quick_start.md) · [msAgent MCP 接入指南](https://gitcode.com/Ascend/msagent/blob/master/docs/en/user_guide/integration-guide.md)

| 症状 | 用 Profile 验什么 | 还需要什么证据 |
|---|---|---|
| 慢 rank，其他 rank 通信耗时上升 | 同一 Step、同一 collective、同一组比较通信前计算和下发，区分先晚到的一侧、等待的一侧，以及失去重叠的通信 | rank 与节点映射、组成员、时钟对齐。不同 PP stage 等角色应分别找基线。 [官方快慢卡案例](https://mindstudio-docs-master.readthedocs.io/zh-cn/latest/msinsight/docs/zh/best_practices/Cluster_Slow_Rank_Analysis/) |
| 疑似通信传输退化 | 用通信时间、矩阵或对应版本的 `communication_bottleneck` 查同类链路、同规模消息的传输时间、有效带宽，以及等待和实际完成时间 | 对齐网络拥塞、错误、重传和设备日志，再定位链路。单个算子的耗时和全组统计分别解读。 [通信分析字段](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/user_guide/cluster_analyse_instruct.md) |
| NPU 有长空泡、疑似下发或供数慢 | 用 Timeline 的 Host API、CANN 调用和 NPU task 找到空泡边界。确有必要再查 ftrace、Host CPU 调度和同期 cgroup 限流 | 取数队列、I/O 和批次信息，以及同步 API 上游设备活动，用于确认长 API 调用在等什么。 [HostBound 排查](https://www.hiascend.com/document/detail/en/mindstudio/2610/practicalcases/GeneralPerformanceIssue/MindStudio/26.1.0/en/cases/general_performance_issue_troubleshooting_guide/solution_to_top3.md) |
| 计算或算子热点 | 查 `compute_op_sum`、`advisor computation`、算子时间线。匹配 shape、dtype 和调用次数，再看单次耗时是否劣化 | 业务工作量和热点算子复现。确认热点后可下钻单算子计数器。 [高级分析](https://github.com/Ascend/msprof-analyze/blob/master/docs/en/advanced_features/README.md) |
| 显存增长、碎片或 OOM | 先看内存曲线和阶段。分配生命周期、框架外分配和泄漏可补 msMemScope，内存池布局和碎片可补 PyTorch Snapshot | 同步结合分配失败、作业状态、实际工作量和多 Step 趋势。 [MindStudio 内存调优](https://www.hiascend.com/document/detail/en/mindstudio/2610/visualization_tool/MindStudioInsight/docs/en/user_guide/memory_tuning.md) |

判因时先问**差异是否落在影响 Step 完成的路径上**。计算和通信有重叠，汇总总时长不能简单相加。Free 表示观察到的设备空闲，需回到时间区间和外部指标确定为何空闲。只有验证时钟、完整覆盖相关组并能匹配通信操作时，才有条件给出跨 rank 等待方向。首个算子的等待时间接近、计算和空闲的差值相近，都只能作为调查线索。相同配置下复跑，检查所提出的原因消失时 Step 异常是否同步恢复。 [Insight 调优指南](https://mindstudio-docs-master.readthedocs.io/zh-cn/latest/msinsight/docs/en/user_guide/system_tuning/) · [项目双 rank 回放](../../../.sre-demo/msinsight-skill-report.md)

## 夜莺 Skill 编排判断，工具交付可复查证据

沿用 `training-slow-step` 的告警和离线入口。Skill 负责决定何时需要补 Profile，确认窗口、覆盖和基线，按症状选择取证工具，并用**观测事实、候选原因、验证缺口**来组织报告。跨多个调查场景反复复用该流程时，再提取独立的昇腾 Profile 子 Skill。MindStudio 提供快慢 rank、通信、计算和数据库探索等专项 Skill，可由现有 Profiler Agent 执行。正式迁移前需验证夜莺宿主的工具、权限及文件访问契约。 [现有 Skill](../../assistant/src/skills/training-slow-step/SKILL.md) · [官方 Profiler Skill](https://gitcode.com/Ascend/msagent/tree/master/skills/profiler) · [官方集成指南](https://gitcode.com/Ascend/msagent/blob/master/docs/en/user_guide/integration-guide.md)

工具服务优先交付固定、可测试的查询。当前 `get_training_profile` 能读 SQLite 导入摘要，通信抽样只覆盖首个操作。应增强为按 Step 和通信组聚合，校验表结构、单位、身份、消息大小和可比性，返回预期与实际覆盖 rank、原始行或时间窗、截断和时钟状态。示例数据的逐 rank 库使用 `STEP_TIME.id`，聚合库使用 `StepTraceTime.step`，需要按源表转换 NS 与 µs。既有 `analyze_training_profile` / `get_profile_analysis` 继续作为深度分析路径，放在固定查询无法解答且制品足够时。任务报告只覆盖一侧时，应保留已有逐 rank 摘要并标记专项结果为部分完成。 [SQLite 导入器](../src/import_training_profile.py) · [异步分析](../src/profile_analysis.py) · [已有专项报告](../../../.sre-demo/msagent-bridge-report.md)

线上采集如果要自动化，先给工具提供只读能力检查和制品查询。后续使用受控采集任务，参数限定已登记作业及轮次、目标 rank、窗口、等级、容量、超时和并发，校验现场授权并记录实际采集结果和开销。专家 Agent 使用独立运行身份和获准的制品目录，输出原始证据引用及任务状态。

离线验收先跑官方双 rank 数据，要求读数和单位正确、两侧覆盖明确、未知等待方向。再用已复盘的整组样本分别验证一侧晚到、传输退化、Host 下发断档和内存压力，对每类保留正常基线。缺 rank、缺时钟、缺基线、文件异常和查询超时都要返回可用的部分发现。现场验收用目标 910C 的实际环境测一次短窗、对照一次无采集 Step，确认采集没改变待诊断现象，再开放生产按需采集。当前工作完成调研与 Skill/工具设计，尚未修改现有 Skill，也未连接客户 910C。

## 结论

先把“同 Step、同组、同口径”的证据提取做成固定工具，并以官方样例回归。之后拿到第一组已复盘的 910C 样本，通过同一查询契约评估基线、时间线和网络证据能否解释作业级退化。这样 Skill 的定位能力可以先在线下量化，线上采集的可行性则由目标环境验收。
