# ModelArts 诊断、拓扑与 SREAgent 对照

## ModelArts 的诊断输出、告警和工作流有哪些可证实的边界

### Takeaway

ModelArts 已有训练实时异常监测、面向失败／终止作业的诊断、以及单独的慢节点诊断入口。后者可输出慢卡和慢链路、可导出 JSON。其工作流和证据输入有明确边界，不能用“没有诊断／没有开放数据”概括。

### Cited Findings

- ModelArts 中国站“智能运维”页（2026-09-30 更新）区分故障、代码异常、性能实时监测。前两项要求创建训练时开自动重启，性能监测要求创建时开性能监控与诊断。失败或终止后可按需诊断。标准诊断以环境、事件、作业和设备日志为输入，覆盖运行环境、代码及硬件，诊断时间与集群和日志大小相关。代码异常报告涉及设备、关键日志、组件、模块和处理建议。 [智能运维](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0018.html)
- 中国站“观测、日志与故障诊断”明确说明，“全量日志”里的自动失败提示仅识别部分常见错误；分布式作业仅显示当前节点的一个分析结果，需综合各节点。这是训练失败日志提示的范围，不能推广为整个 ModelArts 不做跨节点分析。 [训练失败日志分析](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0098.html)
- 运维管理里的独立慢节点诊断要求已有符合目录规范的 Ascend PyTorch Profiler/msprof 或 MindSpore Profiler 数据，上传 OBS 后创建诊断作业。有排队、诊断超时、OBS 未授权、路径不合规、IAM 或镜像故障等状态。它输出计算、通信、空闲异常摘要及最慢卡 rank 集合，慢链路侧输出 RDMA/SDMA 带宽摘要和慢 rank 集合；详情页支持结果 JSON 导出。文档未声明该流程与训练页异常检测自动串联，两个入口应分别描述。 [创建和查看慢节点诊断](https://support.huaweicloud.com/helppanel-modelarts/ma_help_034.html) · [JSON 导出](https://support.huaweicloud.com/helppanel-modelarts/ma_help_035.html)
- 运维管理日志诊断覆盖专属资源池和轻量算力资源场景，输入 CANN 应用、用户训练、Device、Host 等日志，可输出根因节点、事件、修复建议。典型训练卡死案例依赖 CANN 和用户日志定位节点／NPU；任务支持部分成功，缺有效 plog 会明确提示无法定位根因节点。这个文档覆盖卡死等故障，不能用来证明慢 Step 因果链。 [日志诊断](https://support.huaweicloud.com/helppanel-modelarts/ma_help_023.html) · [诊断输入和状态](https://support.huaweicloud.com/helppanel-modelarts/ma_help_026.html)
- 训练标准输出、Ascend 容器日志和持久保留分别有差异。中国站文档说明大日志窗口只加载近期部分，可进入全量日志，Ascend 容器日志在训练进程退出后上传至作业指定 OBS 路径；其手册明确历史训练日志自动保存 30 天、永久日志需要准备 OBS、Ascend 永久日志中的部分内容界面不可见。亦有指定训练任务实时日志 API，不能说无程序化取证。 [训练日志](https://support.huaweicloud.com/intl/zh-cn/develop-modelarts/develop-modelarts-0014.html) · [手册](https://support.huaweicloud.com/develop-modelarts/ModelArts%E6%A8%A1%E5%9E%8B%E8%AE%AD%E7%BB%83-pdf.pdf#page=200) · [任务日志 API](https://support.huaweicloud.com/api-modelarts/ShowTrainingJobLogsFromAom.html)
- ModelArts 自动驾驶训练最佳实践将指标／告警放 AOM，日志放 LTS，可转储 OBS 和对接第三方日志系统。ModelArts 另有训练异常的 SMN 消息通知。这些路径与性能监测页输出不同，不能假定性能波动报警也走同一个 Webhook 或 AOM 事件。 [训练最佳实践](https://support.huaweicloud.com/bestpractice-modelarts/modelarts_auto_train_911001.html) · [训练消息通知](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/develop-modelarts-0144.html)

### Inferences

- 对我们最有价值的产品改进是自动携带单一事故身份，把告警窗口、逐 rank 慢点、故障时绑定、采集覆盖、Profile 和解释放入同一调查记录。ModelArts 文档中不同能力有不同入口、权限和输入制品，重复找输入存在可证实的摩擦。涉及实际人工耗时和故障归因正确率时只作待测假设。
- AOM/LTS/OBS 与客户已有 Prometheus/ES/制品存储可在职责层对照。ModelArts 还掌握训练生命周期和 Profiling 入口，自建侧需要主动补齐采集、ID 关联、制品权限和生命周期，移植后端不足以产生这些数据。

### Gaps

- 公开资料未确认性能监测事件有统一对外订阅接口、独立慢节点诊断有当前可编程提交接口、结果 JSON 是否包含全套参与 rank 及采样缺口，也未确认快捷入口能否贯穿这两条流程。已确认的日志 API 和 JSON 导出应单独肯定。
- 未登录真实 ModelArts 作业，无法评价现场 UI、误报漏报、监控开销、诊断正确率或不同区域／SKU 开通情况。公开资料可区分中国站新训练控制台、旧版控制台功能、国际站 Standard 与通用运维管理各自证据。

## 拓扑能做到哪里，SREAgent 要验证什么

### Takeaway

ModelArts 有启动时的 RankTable 与逐 rank 分析。对慢 Step 更难也更值得验证的是按事故时刻跨重调度保留并查询物理绑定和通信成员，以及从同一 collective 的实际时间线区分晚到和慢传。SREAgent 现有 Demo 也尚未完成生产闭环。

### Cited Findings

- ModelArts Standard 旧版控制台功能的 Ascend 自定义镜像训练文档展示平台生成 HCCL `jobstart_hccl.json`，由 `RANK_TABLE_FILE` 供容器使用。原模板包含 Pod 名、server ID、device id/IP，转换样例包含 rank ID。该证据证明有启动分配和 rank 信息，未证明生产监控提供跨重试、事故时刻历史拓扑或交换机端口数据。 [训练镜像与 HCCL RankTable](https://support.huaweicloud.com/intl/en-us/usermanual-standard-modelarts/develop-modelarts-1416.html)
- ModelArts 作业流程可视化四段是调度、环境准备、运行及结束，应与设备网络拓扑区别；作业资源视图可看整体和单节点，AOM 的维度可根据训练作业 ID 过滤，但文档里的 `service_id` 命中作业不等于命中 Step 和 attempt。 [作业流程](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/develop-modelarts-1431.html) · [AOM 作业查询维度](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/resmgmt-modelarts_0033.html)
- SREAgent 在线演练是同 Pod 两个 CPU rank；`base is None` 时写一次初始映射，硬编码设备 ID 并标记 synthetic。数据、计算、collective 三阶段日志进入 ES，Prometheus 发双 rank 均上报的最近 Step 数据。规则 5 秒评估、0.65 秒固定阈值、样本新鲜度 12 秒、持续 10 秒，属于注入回放阈值。脚本通过轮询活跃事件触发夜莺，核对同一指纹恢复。 [慢 Step 演练](../../../../../demos/README.md#慢-step-实时采集与调查-demo) · [在线采集](../../../../../demos/live_slow_step.py#L126) · [规则](../../../../../demos/slow_alert.yaml#L1)
- SREAgent 当前 K8s 工具支持读取 AscendJob、Volcano Job，按 UID 验证 Pod owner，读取 rings-config 的当前主机设备候选。仅在 Running Pod 使用，接口明确标记 historical_npu_mapping unavailable。解析按 host IP 对齐，返回设备／HCCL rank 候选，不构成进程物理绑定时间线。 [当前工具](../../../../../modules/assistant/src/tools.py#L61) · [RankTable 解析](../../../../../modules/cluster_inspection/src/mindcluster.py#L10)
- 本地已登记的离线 Profile 能读取粒度到 Step 的多 rank 摘要，异步 MindStudio 分析另有覆盖和缺 rank。采集尚依赖已有 profile；A5 设备和拓扑 PoC 使用模拟卡与 Pod，调度器证据真实，不能作为同一次真实训练的通信拓扑。现有 Skill 已要求按组、可比消息、覆盖程度和时间对齐区分等待。 [Profile 调查](../../../../../modules/profiling/docs/README.md) · [慢 Step 演练](../../../../../demos/README.md) · [Skill](../../../../../modules/step_trace/skills/training-slow-step/SKILL.md#L16)

### Inferences

- 对照实现时让 Prometheus 存 Step 新鲜度、作业吞吐和低基数分布，ES/现有日志保留同一身份逐 Step、逐 rank 阶段记录、版本化拓扑和采集质量，Profile 走对象存储。拓扑应为 `run → attempt → rank → Pod UID → host → physical NPU` 加同组通信关系，包含有效区间和来源，必要时再接 NIC／交换机物理路径。
- 里程碑建议选择真实至少双节点的同配置作业，用一个已知晚到和一个通信完成变慢样本，分别比较告警至可归因的耗时、首发 rank 命中、跨重调度定位准确性、证据覆盖、重复告警、采集开销。加正常 checkpoint、回滚重启、部分采集失联和短暂抖动对照。告警应该带窗口和轮次或可回查到轮次；证据不齐则显式返回未知而不是猜测网络或卡故障。已登记 Profile 的自动分析与真实告警触发采集应分别验收。 [项目生产观测设计](../../../../../modules/step_trace/docs/分布式训练慢步生产观测集.md)

### Gaps

- 没有公共证据足以证明 ModelArts 不保留历史绑定，也没有证据证明对外提供单个视图/API 能完成“慢 Step → attempt → rank → 当时物理 NPU、通信组／网络端口 → 原始链路证据”的完整查询。分别列为待现场查证；卡与网络指标的存在不等于路径归因。
- 本轮未使用客户真实配置或跑代码。现场首先需采一份真实 Trainer 阶段日志、同一 attempt RankTable 和 NPU exporter 指标样本以确认定义与映射。
