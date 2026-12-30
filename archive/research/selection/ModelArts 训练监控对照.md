# 对照 ModelArts 的昇腾训练监控与慢 Step 诊断

ModelArts 和 SREAgent 可以采用相同的指标语义和排查顺序。训练框架提供 Step 和吞吐，主机、存储及 NPU 提供资源时序，异常时获取短窗口 Profile。通用监控可以用 AOM 和 ModelArts 控制台，也可以用 Prometheus、Elasticsearch 和夜莺。**超出监控系统选择的差别在于作业生命周期和采样控制**。ModelArts 训练平台能在受支持的作业中感知慢化并触发 Profiling。我们需要从客户训练栈接入运行身份、历史分配和 Profile，才能交付等价的调查能力。对 ModelArts，最具体的不足是资源提醒粒度粗、在线诊断有接入门槛，以及公开流程缺少统一的事故证据查询契约。以下按中国站公开资料核查，涉及国际站 Standard、控制台版本和运维管理的材料按各自范围引用。本轮未登录真实作业，也未测量误报率、采样开销或界面操作耗时。 [ModelArts 智能运维](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0018.html) · [ModelArts 训练性能指南](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=243)

## AOM 的资源信号丰富，作业页的提醒粒度较粗

| 层级 | ModelArts 提供的信号 | SREAgent 对应接法 |
| --- | --- | --- |
| 作业和容器 | 作业页可看整体或单任务／节点的 CPU、内存、NPU、网络和磁盘吞吐。AOM 可按训练作业 ID 即 `service_id` 过滤，兼有 Pod 名、容器 ID、节点、资源池等标签。 | 从客户已有 Prometheus、kubelet 和主机采集器读取资源信号。让作业事件关联 Pod UID 与实际节点。 |
| 卡和互连 | AOM 目录有 AI Core、Vector Core、HBM、温度、频率、功耗及设备错误。专属池的设备和网络目录还列出 RoCE 重传、PFC、CNP、CRC、部分光模块信号和 HCCS 吞吐。部分字段依赖芯片型号、驱动及 HDK。 | 复用 MindCluster NPU Exporter 和现场 NIC／交换机遥测。按版本核对指标和设备标识，再沿事故时的绑定定位。 |
| 主机和存储 | 专属池节点侧有 iowait、块设备 I/O 耗时和队列、NFS backlog wait 与 RTT 等指标。 | 接现场节点、文件系统和存储侧指标，将存储异常与数据等待、checkpoint 和同一挂载点关联。 |
| 训练自定义信号 | 可通过 HTTP 抓取、命令读文件或 AOM SDK 接 Loss、Step 耗时和吞吐。前两种路径有超量丢点风险，文档标明 10 秒内超过 32 KB 时可能丢数据。 | 框架或 launcher 输出作业级聚合到 Prometheus，逐 Step 和逐 rank 明细进结构化日志。记录预期和实报 rank 以及入库延迟。 |

[作业监控和数据保留](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0015.html) · [AOM 指标、标签和硬件要求](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/resmgmt-modelarts_0033.html) · [自定义上报](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-1424.html) · [MindCluster NPU Exporter](https://github.com/Ascend/mind-cluster/blob/master/docker/npu-exporter/OVERVIEW.md)

**作业列表的低利用率提醒按 worker-0 各卡均值低于 50% 判定。** 因此其他 worker 单卡慢化可能完全落在这个提醒的观察范围之外，worker-0 的均值也可能平滑掉单卡异常。训练还可能因为等待其他 rank 而集体低利用率。作业页监控数据保留 30 天，专属池才采集 AOM 指标表所列的节点指标。另一个容易误读的口径是训练大盘的恢复成功率，文档以作业拉起并使用加速卡为准。项目要确认故障是否解除，还需要看 Step 推进和吞吐恢复。 [作业资源监控](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0015.html) · [训练大盘](https://support.huaweicloud.com/develop-modelarts/develop-monitoring-0001.html) · [AOM 节点指标范围](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/resmgmt-modelarts_0033.html)

AOM 提供 PromQL 区间和瞬时查询 API、Grafana 接入及 Remote Read 文档。客户已经使用 AOM 时，可以先验证目标实例的授权、字段和取数路径，再决定是复用已有时序还是部署采集器。接口中的查询步长也应与现场实际采样间隔核对。原始样本没记录的短时尖峰，改图表分辨率也无法恢复。 [AOM Prometheus API](https://support.huaweicloud.com/api-aom/topic_300000002.html) · [Grafana 接入](https://support.huaweicloud.com/usermanual-aom2/mon_01_0077.html) · [Remote Read](https://support.huaweicloud.com/intl/zh-cn/usermanual-aom2/mon_01_0124.html)

## 持续慢化能触发 Profiling，短时问题仍需要常驻证据

ModelArts 训练性能指南描述了**作业内建立基线，再按连续异常触发采样**。该版默认跳过 20 个 Step，再用 20 个 Step 建均值和标准差基线。波动阈值参数 `PERF_KSIGMA` 默认 5，连续超限参数 `PERF_MIN_SPIKE_CONSEC` 默认 4。运行中修改阈值会重置连续计数。指南写明 Step 耗时检测周期为 60 秒，数据刷新约有一分钟延迟。公开材料未描述每次超限计数与检测周期如何对应，也未给从首个异常 Step 到采样开始的最坏时延。作业内基线比我们的 CPU Demo 固定阈值更接近生产需要。可比工作量和阶段切分仍需核验，包括预热、序列长度变化、计划内 checkpoint、断点恢复及采集缺失。 [训练性能检测及参数](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=244) · [动态调整阈值](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=245) · [SREAgent Demo 规则](../../../demos/slow_alert.yaml)

**自动短窗取证是 ModelArts 当前更完整的一环。** 训练作业内可自动触发轻量 Profiling，也可人工发起 1–3 步的采样，选择算子内存、调用栈等项并在 MindStudio Insight 查看。公开指南给出的自动采样默认限制为两小时冷却、最多三次。短暂异常可能在采集开始前结束，新故障若落在冷却期间，也无法依靠同一自动触发路径保证捕获。因此要保存异常前后的低成本阶段时间线，并在报告里核对实际采到的 Step。 [自动触发和制品](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=249) · [手动采集参数](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=251)

接入和采样代价也需要据实评估。该版指南的在线功能绑定专属 NPU 资源池、自定义镜像和指定 PyTorch、CANN 及采集组件版本，给出的容量要求为 `/cache` 大于 100 GB、SFS Turbo 可用空间大于 100 TB，并指出空间耗尽可能导致训练失败。官方称轻量采样性能下降不超过 5%，同时列出一个 A3 单机 16 卡的 Llama 3.2 3B 示例，在 Level 2、算子内存和 Python 调用栈同时开启时下降可达 38%。这些是该版文档的要求和厂商示例，现场要按实际作业复测。对我们而言，Profile 自动采集应单独验收超时、容量和开销，并保留用现有制品回放的路径。 [兼容、开销与容量约束](https://support.huaweicloud.com/develop-modelarts/%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=243) · [SREAgent 离线 Profile 接入](../../../modules/profiling/docs/README.md#离线昇腾-profile-调查)

## 慢节点报告已有 rank 和带宽，事故时拓扑仍需验证

运维管理的独立慢节点诊断有另一条流程。先准备 Ascend PyTorch Profiler、msprof 或 MindSpore Profiler 的兼容制品，依目录规范上传 OBS，再创建诊断作业。报告给出计算、通信、空闲的异常摘要及慢卡 rank 集合，也有 RDMA／SDMA 带宽分析和结果 JSON 导出。文档描述诊断约需十分钟，排队额外计算。权限、目录格式和制品覆盖都会影响任务可用性。MA-Advisor 还提供通信域耗时和通信矩阵分析。标准失败日志的自动提示则是单独的入口，其分布式日志提示按当前节点展示，需要结合其他节点。 [慢节点诊断](https://support.huaweicloud.com/helppanel-modelarts/ma_help_034.html) · [结果导出](https://support.huaweicloud.com/helppanel-modelarts/ma_help_035.html) · [MA-Advisor](https://support.huaweicloud.com/bestpractice-modelarts/modelarts_10_2526.html) · [训练失败日志提示](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0098.html)

ModelArts 旧版 Standard 训练文档也展示了生成并挂载启动 RankTable，含 Pod、server 和设备字段。**仍待实测的是从一次慢 Step 告警直接回查整条证据链**，包括具体 attempt、当时的 Pod UID 与物理 NPU、实际通信组和可核验的端口路径，以及 Profile 的覆盖范围。AOM 指标有作业标签，慢节点结果有 rank，启动 RankTable 有设备信息。公开资料尚未证实这些结果可以通过单一事故身份跨重调度关联，也未证实在线自动采样和独立 OBS 诊断可通过同一对外接口串联。端点带宽异常可缩小调查范围。要归因到交换机端口，仍需核对事故时路径及同窗端口证据。 [ModelArts 启动 RankTable](https://support.huaweicloud.com/intl/en-us/usermanual-standard-modelarts/develop-modelarts-1416.html) · [AOM 维度](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/resmgmt-modelarts_0033.html) · [慢节点诊断结果](https://support.huaweicloud.com/helppanel-modelarts/ma_help_034.html)

## SREAgent 用夜莺把同一事故的证据串起来

**当前实现的边界要先算清楚。** 在线演练在同一个 CPU Pod 运行两个 rank，设备拓扑是合成快照。现有 MindCluster 工具能读取运行中 Pod 的设备候选，接口明确标记历史 NPU 映射不可用。已有离线 Profile 可按 Step 回查和提交专项分析，现场自动采样需要单独接入。以 ModelArts 为参考，现阶段最优先的是稳定采集真实 Step 数据并补历史身份关系，再用现有夜莺 Skill 复查真实事故。 [CPU Demo 与 Profile](../../../demos/README.md#慢-step-实时采集与调查-demo) · [运行中设备候选](../../../modules/assistant/src/tools.py#L95) · [慢 Step Skill](../../../modules/step_trace/skills/training-slow-step/SKILL.md)

**首个现场实现**可以限定一个真实双节点昇腾作业。训练框架上报 optimizer Step 耗时、吞吐、工作量、阶段和 rank 覆盖。Prometheus 按 run 保留低基数聚合，ES 保存逐 Step 阶段数据和按时间生效的拓扑边。告警携带作业身份、时间窗与基线，调查按 `run → attempt → step → rank → Pod UID → node → NPU` 查旧绑定。通信分支加同一次 collective 的组成员、序列、消息大小、就绪和完成边界以及跨机时钟依据。Insight 或已有 Profiler 产物可继续作为证据源。通信覆盖不足时先返回已证实的最早差异和待验证项。 [训练指标与日志接入规范](../../../modules/observability/docs/%E8%AE%AD%E7%BB%83%E6%8C%87%E6%A0%87%E4%B8%8E%E6%97%A5%E5%BF%97%E6%8E%A5%E5%85%A5%E8%A7%84%E8%8C%83.md) · [生产观测与拓扑设计](../../../modules/step_trace/docs/%E5%88%86%E5%B8%83%E5%BC%8F%E8%AE%AD%E7%BB%83%E6%85%A2%E6%AD%A5%E7%94%9F%E4%BA%A7%E8%A7%82%E6%B5%8B%E9%9B%86.md)

**验证差异**可以让两个方案在同范围内回放同一组样本。正常 checkpoint 和轻微抖动检验误报，单 rank 晚到和通信完成变慢检验首发 rank 与阶段的命中，跨重调度检验历史设备绑定，断采检验是否明确报告缺证据。记录从首个慢 Step 到告警、从告警到可复查归因的时间，以及采样覆盖率、重复触发、监控开销和恢复后的吞吐。现场自动抓取与已有 Profile 的自动分析分别计分。 [项目验收设计](../../../modules/step_trace/docs/%E5%88%86%E5%B8%83%E5%BC%8F%E8%AE%AD%E7%BB%83%E6%85%A2%E6%AD%A5%E7%94%9F%E4%BA%A7%E8%A7%82%E6%B5%8B%E9%9B%86.md)

## 结论

可以把 AOM 的资源指标目录和 ModelArts 的短窗采样作为设计参考，同时用客户现场样本判定哪些采集已经可用。项目对外的差异应以一份可重放的真实慢 Step 案件来证明。让值班人员从夜莺告警直接看到同一步的基线、最早出现差异的 rank、事故时设备绑定和原始证据，再用恢复后的吞吐验证处置效果。这样的比较能同时暴露两边的采样盲区，并确定下一轮应优先补哪个指标或拓扑关系。
