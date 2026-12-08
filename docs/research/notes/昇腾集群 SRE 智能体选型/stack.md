# 910C 训练场景与现有数据源

## 专用诊断能力如何复用

### Takeaway

MindCluster 自有组件应作为 NPU 专用证据来源。智能体的价值在于按训练作业把组件报告、日志、指标、事件放在同一条时间线上。

### Cited Findings

- NPU Exporter 支持 Prometheus，指标表按具体产品形态标注支持情况。Atlas A3 样例中可查整体利用率及 HBM 使用量。HDK 调用失败或硬件形态不支持时，指标不会上报。主机进程或未用 NPU 的 Pod 相关容器字段可为空。[华为指标表](https://www.hiascend.com/document/detail/en/mindcluster/2600/clustersched/schedulingug/docs/en/scheduling/api/npu_exporter/01_prometheus_metrics_api.md)
- FaultDiag 对异常退出与性能劣化提供多类诊断，含基于 HCCL 报错定位根因节点、设备资源和网络拥塞分析。适用范围需要按版本和部署检查，26.0.0 文档明确提醒非整机满卡场景可能导致定位错误或失败。[FaultDiag 概述](https://www.hiascend.com/document/detail/zh/mindcluster/2610/faultdiag/faultdiagug/docs/zh/faultdiag/ascend-faultdiag/01_introduction/01_overview.md) [26.0.0 使用说明](https://www.hiascend.com/document/detail/zh/mindcluster/2600/faultdiag/faultdiagug/docs/zh/faultdiag/user_guide/00_instruction.md)
- 华为 7.3 慢节点诊断文档注明在线运行依赖 ClusterD 和 NodeD，PyTorch-MindSpeed 示例需从训练迭代采集并行域信息。MindCluster 26.1.0 版本说明也有资源请求名变化，此前版本硬编码可能错误。[7.3 慢节点](https://www.hiascend.com/document/detail/zh/mindcluster/730/clustersched/dlug/dl_resume_020.html) [26.1.0 发行说明](https://www.hiascend.com/document/detail/en/mindcluster/2610/releasenote/docs/en/release_notes.md)

### Inferences

- 初期只读复用已生成的 FaultDiag 报告或报告的内部 API。没有数据时标明缺口。避免把硬件压测或设备操作纳入自动巡检。
- 关联规则优先稳定键，训练 run_id / job UID + attempt → Pod UID → node → device / rank。根据实际采用的训练 CRD、rank 映射和采集字段实施，辅以统一时间戳。
- Step 变慢先与同 job 同配置基线按阶段比较（过滤 warmup、checkpoint、评估），再并行看 rank 分位差异、NPU 利用率/HBM/降频、HCCL/链路、CPU/数据 I/O。训练中断按时间归并最早异常 rank、容器退出/重调度、设备告警、CANN/HCCL、最近 checkpoint，区分上游首因与二次超时。Loss 用 step 对齐 loss、LR、梯度/溢出、数据与配置版本，缺少训练信号时仅报告缺失数据并联合训练团队确认。
- 巡检以确定性 PromQL、K8s 和报告检查判定健康、异常、证据缺失；智能体汇总异常和关联证据。范围可含采集完整性、节点与调度组件状态、设备故障、NPU 拓扑链路、作业排队/重启及 checkpoint 新鲜度（有信号才检查）。

### Gaps

- 现场 910C 服务器型号、MindCluster/CANN/HDK/组件版本、拓扑、训练框架、调度 CRD、告警与日志标签均未给出。文档能力可作为现场 PoC 核对清单，尚无法确认实际可用性。
- 尚不能确认 step/loss/训练 rank 是否已经采集，不能以硬件监控推断训练数值异常。

## 如何接入 Prometheus、Elasticsearch、夜莺

### Takeaway

HolmesGPT 能直接复用查询工具。夜莺接入和定时巡检都可用窄接口层，不必另造智能体框架。

### Cited Findings

- HolmesGPT 官方工具列表含 Prometheus、Kubernetes、Elasticsearch/OpenSearch。ES data 工具支持 Query DSL、mappings、list indices，并支持 API Key、Basic 和 mTLS。独立的 ES cluster 工具可按需选择。ES Search API 对目标索引/别名要求 read 权限。[内置工具](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/) [ES 工具](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/elasticsearch/) [Elastic Search API](https://www.elastic.co/docs/api/doc/elasticsearch/operation/operation-search)
- Prometheus HTTP API 的 query_range 支持 start/end/step 与 timeout，适合围绕异常窗口查趋势。[Prometheus HTTP API](https://prometheus.io/docs/prometheus/latest/querying/api/)
- 夜莺订阅规则支持按事件过滤并回调 Webhook。回调与事件更新有不同语义，前者只通知外部系统。[夜莺订阅规则](https://n9e.github.io/zh/docs/events/subscriptions) [夜莺回调语义](https://n9e.github.io/zh/docs/events/relabel-enrich)
- HolmesGPT 当前仓库文档提供 POST /api/chat、结构化 response_format、SSE 及可配置 API Key。旧版文档曾有 /api/investigate，不应作为当前未锁版本的接口承诺。可连接支持工具调用的 OpenAI-compatible 本地端点。[API 源文档](https://github.com/HolmesGPT/holmesgpt/blob/master/docs/reference/http-api.md) [模型接入](https://holmesgpt.dev/0.46.0/ai-providers/openai-compatible/)
- K8s CronJob 定时调度，并提供 concurrencyPolicy 与 deadline。[CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)
- Elastic 自述 Elasticsearch 新版默认发行采用 ELv2，部分源码还允许 AGPLv3 / SSPL，官方客户端库为 Apache 2.0。[Elastic 许可证 FAQ](https://www.elastic.co/pricing/faq/licensing)

### Inferences

- 夜莺只订阅一期涉及的业务组、标签或告警级别。接收端校验来源，保留事件标识、规则、时间、级别、标签、恢复状态，幂等入队后调 /api/chat，防止告警风暴与恢复事件重复调查。人工入口使用同一个服务，填作业或业务、时间窗口、症状。若多个作业匹配，列候选或补问关键字段。
- K8s 使用独立 ServiceAccount 按 namespace/资源授权 Pod、Events、训练 CRD 及组件读取，节点信息按需授予集群级只读；ES 使用训练及 MindCluster 日志索引范围凭据；Prometheus 限定查询端点、时间窗口和返回量。记录查询、时间范围、证据链接、候选原因及证据缺口。日志作数据输入，应用脱敏以及模型和工具的网络权限边界。
- K8s CronJob + 固定巡检检查 + 结果留存即可验证一期；告警和人工提问使用相同的诊断 Runbook。尽量用客户既有 Elasticsearch 的 HTTP 服务，不打包分发 ES 服务端。实际交付锁定镜像 digest/Chart，复核 LICENSE、NOTICE、直接与传递依赖和模型许可证。
- 建议回放有人工结论的 step 变慢、训练中断和 loss 异常，另加入健康巡检和采集断流。量化首次有效证据时间、Top-3 原因命中率、证据可回查率和误报率。回放必须锁定异常当时可用时间窗口，避免使用事后信息。各阈值是 PoC 提案。

### Gaps

- 夜莺现场版本的 Webhook 格式、认证、重试、恢复语义以及历史事件接口需要样本确认。
- 独立 Helm 部署所用版本的接口、工具启用范围、ES 可授权索引、训练指标完备性和内网模型 tool-calling 质量需要 PoC 联调。
