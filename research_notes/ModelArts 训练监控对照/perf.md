# ModelArts 在线 Step 监控与慢节点诊断

## 常驻 Step 性能监控怎么做

### Takeaway
公开的 ModelArts 训练性能流程建立作业内早期 Step 基线，以配置化的波动阈值和连续次数检测持续退化。Step 曲线和波动系数用于发现异常，短窗 Profiling 用于进一步分析。

### Cited Findings
- 作业创建时用有相关依赖的镜像，启用性能监控与诊断。曲线公开展示 Step 耗时及 Step 耗时波动系数。文档称 Step 耗时检测周期 60 秒，运行后的数据刷新约有 1 分钟延时。 [ModelArts 训练性能分析，第 240 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=244) · [控制台监控，第 244 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=248)
- 初始跳过默认 20 步（`PERF_BASELINE_SKIP_STEPS`），接着用默认 20 步（`PERF_BASELINE_STEPS`）建耗时均值和标准差基线。波动系数达到 `PERF_KSIGMA=5` 默认阈值记一次超限，连续达到 `PERF_MIN_SPIKE_CONSEC=4` 才判异常。运行中可动态改阈值，修改后连续计数重置。 [监控与基线，第 240 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=244) · [环境变量与动态阈值，第 241 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=245)
- AOM 另支持用户自定义 loss、step 耗时、GPU throughput 等。内置性能视图和训练代码自报指标应分别对标。 [查看训练作业监控指标](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/develop-modelarts-1424.html)

### Inferences
- 初始跳过与连续判定思路可借用。默认前 40 步用于跳过/建基线，过早异常、短任务、偶发尖峰、后续工作量/阶段迁移都应单独验收。阈值优化最值得从可比较的 workload/阶段（有效 token、累积次数、并行配置、预热、评估、checkpoint、恢复）入手；短窗口中断或采集缺失要独立发信号。
- 60 秒检测与控制台刷新存在延时，但文档没有给出从单个异常 Step 到采集开始的最坏时延；连续 4 次无需假定等于 4×60 秒。阈值 5 也不宜解释成 5% 或直接宣称精确公式。

### Gaps
- 公开章节未给出波动系数完整计算式、极低标准差处理、每分钟的窗口统计口径、rank 聚合规则、随恢复/配置/阶段变化重建基线策略，以及“无后续 Step”如何在此监测模块告警。不能据此断言产品对相应事件完全没有处理。当前中国站《智能运维》入口确认趋势和报告，但算法参数来自单独版本的 PDF 第16章，地区/资源池应复验。

## 异常后的 Profiling 与诊断怎样做

### Takeaway
ModelArts 同时有训练作业内自动/手动取样和独立 OBS 慢节点诊断。在线功能的联动值得借鉴，采样的侵扰、容量、兼容及错过异常窗口是具体代价。

### Cited Findings
- 连续超限达到设定值后自动触发轻量 Profiling，文档默认示例限两小时冷却和最多三次；报告从智能运维入口打开 MindStudio Insight，选 SFS 挂载目录下对应 JobID 的数据。 [自动触发与制品路径，第 245 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=249)
- 监测到迭代耗时后可人工下发采样。手动任务支持 1–3 步，Level0 上层应用、底层 NPU 与部分算子，Level1 增加 AscendCL 和 AI Core 性能指标，Level2 增加 CANN Runtime 与 AI CPU。可另选算子内存、Python 调用栈、MSTX、AI Core 指标，后者如计算/搬运占比、UB、L2 Cache，结果进 Kernel View。手动制品在 JobID 下相应时间戳目录，打开 Timeline。 [触发方式，第 241 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=245) · [采集参数，第 247 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=251) · [AI Core 指标，第 248 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=252) · [制品查看，第 249 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=253)
- 这版在线功能限专属 NPU 资源池、自定义镜像、PyTorch 训练；依赖 CANN ≥8.1.RC1、msmonitor ≥8.3.0、FrameworkPTAdapter ≥7.3.0，列出的 PyTorch 为 2.6.0、2.7.1、2.8.0、2.9.0。指南要求启用前 /cache 可用 >100G、SFS Turbo 可用 >100T，耗尽会使训练失败。厂商文档列轻量采样劣化不超 5%；A3 单机 16 卡的 llama3.2-3B，在 Level2、算子内存、Python 栈一起开启的例中，性能劣化可达 38%。这是该示例与该文档约束，不能泛化至所有训练、所有地区/版本/机型。 [性能、兼容及存储约束，第 239 页](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=243)
- 另有运维管理的慢节点诊断。用户把 Ascend PyTorch Profiler/msprof 或 MindSpore Profiler 的制品按路径规范上传 OBS，再独立创建诊断作业。官方描述运行约 10 分钟（排队额外），报告包括计算/通信/空闲的慢卡梗概、慢卡 rank 集合和建议，以及 RDMA/SDMA 带宽的慢链路分析。此项公开说明覆盖专属资源池和轻量算力，结果最长保留 6 个月，排队数超过 20 会拒绝新创建。 [慢节点诊断与限制](https://support.huaweicloud.com/helppanel-modelarts/ma_help_033.html) · [诊断流程和字段](https://support.huaweicloud.com/helppanel-modelarts/ma_help_034.html)
- ModelArts 另有 JupyterLab MA-Advisor 整合 msprof-analyze，用云端挂载减少 GB/TB 级 Profile 拷贝，也明确提供基于通信域的耗时和通信矩阵分析。智能运维另有标准诊断，会查环境、作业事件、作业及设备日志。 [MA-Advisor 与集群分析](https://support.huaweicloud.com/bestpractice-modelarts/modelarts_10_2526.html) · [智能运维](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0018.html)

### Inferences
- 自动采样是 ModelArts 的优势，不能笼统说其只有大盘。当前 SREAgent 的自动现场抓取尚未验收；对已有制品的读取、确切身份校验和异步分析可先作为共同底座。
- 触发后再采有可能只捕捉异常的后续而不是首个慢步，短周期异常或间歇抖动可能错过。冷却和限次保护训练，但第二种异常落在冷却期时，无法依赖同一个自动路径来捕获新制品。保留环形/按窗口的低成本结构化逐 rank 阶段证据有价值。
- 慢卡列表、等待时间和端点间 RDMA/SDMA 带宽可以缩小范围，仍应在同一 attempt、step、collective、实际通信组与时钟质量基础上，交叉验证晚到传播和传输退化。带宽结果也需要有事故时端口路径和遥测才能归因到交换机端口。SREAgent 的区别应以从告警重放事故时拓扑和报告证据的可验证结果来衡量。
- 针对公开工作流的缺点，可以实测首报延迟、Profile 覆盖/缺失率、超限停止采样而不拖垮作业、重新调度后的历史关联，以及首发 rank/阶段的报告准确度。

### Gaps
- 公开流程没有证明告警与同一确切 Step 全链路 trace 恒能对上。也未核实能否直接按事故时刻查询 rank→Pod UID→物理 NPU→通信组→端口的生效历史、是否有可供二次编排的统一证据 API、报告能否完整表达覆盖率及候选根因置信度。公开接口和控制台流程是两项不同证据，保持待验证。
