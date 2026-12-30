# 昇腾集群 SRE 智能体选型

**完整的 910C 训练故障调查仍推荐 HolmesGPT OSS 0.46.0。新增夜莺 v9.3.0 为正式候选，它可原生查指标和日志，并通过 ibex 扩展经人工确认的 Kubernetes 查询和 FaultDiag 执行。若三项都需在同一次调查中自动调用，推荐夜莺作为入口，由 HolmesGPT 和受控诊断服务执行。** 该版本采用 Apache-2.0，内置 Kubernetes、Prometheus 和 Elasticsearch 查询工具，能复用客户现有的指标与日志。保留夜莺作为告警入口，通过轻量 Webhook 服务触发调查。现场开发重点是作业与设备关联、MindCluster 诊断证据接入，以及三类训练症状的调查流程。选型基于公开文档，版本兼容性、遥测覆盖和诊断表现以客户环境 PoC 为准。[版本许可证](https://github.com/HolmesGPT/holmesgpt/blob/0.46.0/LICENSE) · [发布记录](https://github.com/HolmesGPT/holmesgpt/releases/tag/0.46.0) · [内置工具](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/)

## HolmesGPT 覆盖三项现有数据源

一期优先衡量三个条件。第一，许可证覆盖实际交付版本。第二，能围绕同一训练作业查集群对象、历史指标和日志。第三，允许客户扩展昇腾诊断流程，支持自托管和只读权限。按这三个条件，HolmesGPT 的现场适配量最小。它提供 Helm 部署、调查 HTTP API、可配置 Skills 和定时巡检。交互入口可先用 CLI 或 HTTP API，再接入客户现有工作台。若模型服务部署在内网，应验证 OpenAI-compatible 接口的工具调用能力、中文调查质量和数据留存策略。[HolmesGPT 项目](https://github.com/HolmesGPT/holmesgpt) · [HTTP API](https://github.com/HolmesGPT/holmesgpt/blob/0.46.0/docs/reference/http-api.md) · [Skills](https://holmesgpt.dev/latest/reference/skills/) · [内网模型接入](https://holmesgpt.dev/0.46.0/ai-providers/openai-compatible/)

| 候选 | 许可证与定位 | 对本项目的判断 |
| --- | --- | --- |
| **HolmesGPT 0.46.0** | Apache-2.0，面向事件调查和巡检 | 一期主选。现有三项数据源可复用，补夜莺、作业关联和昇腾诊断。[许可证](https://github.com/HolmesGPT/holmesgpt/blob/0.46.0/LICENSE) · [内置工具](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/) |
| 夜莺 v9.3.0 | Apache-2.0，告警引擎、内置 AI 助手和 MCP 服务 | 适合复用现有入口做巡检和初筛。完整调查需验证 Kubernetes 与 MindCluster 的实时证据接入。[版本许可证](https://github.com/ccfos/nightingale/blob/v9.3.0/LICENSE) · [AI 与 MCP](https://n9e.io/zh/docs/ai/overview) |
| kagent v1.0.1 | Apache-2.0，基于 K8s CRD 和 MCP 的智能体平台 | 平台型备选。已提供 K8s 和 Prometheus 工具，ES、夜莺和调查流程需组装。适合项目后续需要统一承载多个智能体时复评。[发布记录](https://github.com/kagent-dev/kagent/releases/tag/v1.0.1) · [工具目录](https://kagent.dev/tools) |
| K8sGPT v0.4.41 | Apache-2.0，基于分析器识别 Kubernetes 对象异常 | 可选巡检工具，覆盖 Pod、Node、PVC 等基础状态。跨指标、日志和训练业务的调查仍需要主引擎。[发布记录](https://github.com/k8sgpt-ai/k8sgpt/releases/tag/v0.4.41) · [Operator](https://github.com/k8sgpt-ai/k8sgpt-operator) |
| LangGraph | MIT，支持持久化、并行和人工介入的工作流编排库 | 当 PoC 发现调查路径必须严格编排，且现有 Skills 与接口无法满足时复评。数据接入、巡检、告警和报告均需工程开发。LangSmith Agent Server 有独立授权条件。[开源仓库](https://github.com/langchain-ai/langgraph) · [编排能力](https://docs.langchain.com/oss/python/langgraph/workflows-agents) · [Agent Server 授权](https://docs.langchain.com/langsmith/data-plane) |
| IncidentFox | 核心 Apache-2.0，生产隔离与凭证代理组件采用 BSL 1.1 | 也覆盖 K8s、Prometheus、ES，适合功能对照。若交付范围包含上述组件，需按客户接受的许可证范围逐项核查。[功能说明](https://github.com/incidentfox/incidentfox) · [许可证明细](https://github.com/incidentfox/incidentfox/blob/main/LICENSING.md) |

交付时固定 Helm Chart 版本和镜像摘要，按软件物料清单复核随附组件的 LICENSE、NOTICE 和模型许可。Elasticsearch 作为客户现有服务，通过受限账号访问其 HTTP API。其服务端发行许可与 HolmesGPT 连接器分别核查。[Elastic 许可说明](https://www.elastic.co/pricing/faq/licensing)

## 夜莺 v9 也可作为一期主选

夜莺 **v9.0.0 起**在开源版内发布 Nightingale AI、Skills 和内置 `/mcp`。本次对照版本为 **v9.3.0**，其发布标签采用 Apache-2.0。客户当前版本未知。若仍在 v8 或更早，需先用独立实例验证升级，包括 Redis、数据库迁移、边缘组件和现有告警路由。自托管模型、第三方 Skills 和额外组件按实际交付范围单独核对许可与出网行为。[发布说明](https://n9e.io/zh/docs/help/release-notes) · [v9.3.0 发布](https://github.com/ccfos/nightingale/releases/tag/v9.3.0) · [版本许可证](https://github.com/ccfos/nightingale/blob/v9.3.0/LICENSE) · [AI 概览](https://n9e.github.io/zh/docs/ai/nightingale-ai)

| 夜莺能力 | 910C 集群的用法与验证点 |
| --- | --- |
| 内置 AI 助手与自定义 Skills | 值班人员可在现有页面发起问答，把告警核查、训练日志定位和 NPU 指标查询写成 Skills。官方文档说明开源版 Agent 是内部绑定，支持编写 Skills。PoC 需验证内置助手实际可调用的工具、中文调查质量和证据引用。[AI 与 MCP](https://n9e.io/zh/docs/ai/overview) |
| 数据源和查询 | 直接接入客户的 Prometheus、Elasticsearch，无需搬运数据。夜莺还可接 VictoriaMetrics、OpenSearch、Loki 和 SQL 类数据源。按工具清单，MCP 指标查询针对 Prometheus 兼容数据源，日志查询覆盖 Elasticsearch、OpenSearch 和 Loki。ES 查询需要数据源 ID 和引擎特定请求，工具拒绝超过七天的单次查询。用客户实际索引、字段和时间窗测通。[接入数据](https://n9e.github.io/zh/docs/agent/) · [MCP 工具](https://n9e.io/zh/docs/reference/mcp-tools) |
| MCP 与 A2A | `/mcp` 向外部客户端提供工具，适合让 HolmesGPT 获取夜莺事件上下文。文档列出 13 个工具集、74 个工具，写工具默认关闭。独立 MCP Server 已弃用。外部智能体也可通过 `/a2a` 调用夜莺助手。MCP 工具调用与 A2A 助手调用可分别验收。[MCP 端点](https://n9e.io/zh/docs/ai/mcp-endpoint) · [MCP 工具](https://n9e.io/zh/docs/reference/mcp-tools) · [A2A](https://n9e.io/zh/docs/ai/a2a) |
| 告警与报告 | 规则、订阅和事件 Pipeline 可承担固定巡检条件、触发及通知。Pipeline 可附加 AI 摘要。涉及正常项、采集缺失和汇总报表的周期巡检，单独验证调度和报告留存，可复用固定查询与 CronJob。[产品说明](https://n9e.io/zh/) |

**决定夜莺能否单用的是取证范围。** 官方 MCP 工具目录覆盖告警、指标和日志，其中未列出实时 Kubernetes API、MindCluster 作业 CRD 或 FaultDiag 专用工具。若 kube-state-metrics、Kubernetes Events、MindCluster 诊断结果及训练日志已汇入 Prometheus 和 ES，夜莺可利用这些证据完成覆盖范围内的诊断。若必须实时查看 Pod 退出原因、调度事件、作业 CRD、Pod 与设备或 rank 的映射，则应验证补充只读取证接口的成本。HolmesGPT 有 Kubernetes 工具，仍需现场确认 MindCluster CRD 访问和昇腾语义映射。[夜莺 MCP 工具目录](https://n9e.io/zh/docs/reference/mcp-tools) · [HolmesGPT Kubernetes 工具](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/kubernetes/)

### 三项硬需求的验收判断

| 硬需求 | 夜莺 v9.3.0 |
| --- | --- |
| 查询时序库与 Elasticsearch | 内置助手的 `query_prometheus` 支持 PromQL 即时与范围查询，`query_log` 支持按索引、过滤条件和时间窗读取 ES 原始日志。外部客户端也可走夜莺 MCP。 |
| 执行 Kubernetes 查询 | 未发现内置 Kubernetes 查询工具。v9.2 起内置助手可经 ibex 下发脚本并读取结果。可在受控执行机上用只读身份查询 Pod、Events 和作业 CRD。内置脚本下发流程需要用户确认。 |
| 执行 FaultDiag | 同样可经 ibex 扩展。执行环境需安装现场版本的 FaultDiag，具备必要的日志、作业和设备上下文。可用封装程序传入限定参数，输出任务状态与报告链接。内置助手下发同样需要确认。 |

若允许交互确认，夜莺加 ibex 可以作为三项能力的交付候选。若要求无人值守地联动三项能力，优先选夜莺入口、HolmesGPT 调查与独立 FaultDiag 执行服务。Kubernetes 查询通过限定资源和命名空间的只读身份，FaultDiag 通过参数化接口控制目标、模式、并发及权限。现场需验证 ibex 的授权、脚本确认、结果回传，以及具体 FaultDiag 模式与 910C 作业形态的适配。[夜莺 v9.3.0 内置工具定义](https://github.com/ccfos/nightingale/blob/v9.3.0/aiagent/tools/defs/defs.go) · [ibex 发布说明](https://github.com/ccfos/nightingale/releases/tag/v9.2.0) · [FaultDiag 使用条件](https://www.hiascend.com/document/detail/zh/mindcluster/2600/faultdiag/faultdiagug/docs/zh/faultdiag/user_guide/00_instruction.md)

### 两条路线用同一批历史故障验证

- **夜莺单用。** 用现有页面、固定查询和 Skills 做告警初筛及巡检。若同一数据条件下能达到项目验收门槛，且关键证据可回查，优先选夜莺，减少需要单独运维的服务。
- **夜莺与 HolmesGPT 联用。** 夜莺保留告警入口，Webhook 触发 HolmesGPT 调查。HolmesGPT 通过只读 Kubernetes 工具获取工作负载证据，通过夜莺 MCP 读取相关告警，再结合 Prometheus、ES 和 MindCluster 证据。指标和日志选定一条主查询路径，按权限隔离、跨索引能力和查询成功率决定是否经夜莺代理。HolmesGPT 0.46.0 文档支持 Streamable HTTP 和自定义请求头，需现场验证与夜莺 `X-User-Token`、反向代理及实际返回格式的互通。[HolmesGPT MCP 配置](https://holmesgpt.dev/0.46.0/data-sources/remote-mcp-servers/) · [夜莺客户端接入](https://n9e.io/zh/docs/ai/mcp-clients)
- **重点验收能拉开差距的事件。** 两边使用相同模型、同一故障时间窗和权限范围，至少覆盖一次容器退出或调度失败、一次 HCCL 或慢 rank、一次 Loss 异常及一次采集断流。分别记录关键证据获取率、首条证据耗时、误归因和人工补查次数。核对夜莺专用账号对 NPU 数据源与业务组的实际访问边界，MCP 按需启用 `alerts`、`metrics` 和 `logs`，保持写工具关闭。并发与查询负载也纳入告警链路验收。

## 作业与设备关联决定调查深度

**优先建立训练 Run ID 或 Job UID、重试轮次、Pod UID、节点、NPU 设备与 rank 的映射。** 人工提问和夜莺事件统一传入症状、作业与时间窗。只知道业务名时先匹配该时间窗的训练作业，存在多个候选时保留候选并补齐关键字段。Prometheus 用于趋势和基线，ES 用于训练、CANN/HCCL 与 MindCluster 日志，Kubernetes 用于作业和 Pod 状态、退出原因、调度与重启事件。夜莺按业务组和规则订阅，Webhook 接收方鉴权、去重并异步入队，保留事件标识、标签、告警时间和恢复状态，再通过 `POST /api/chat` 提交带上下文的调查请求。[夜莺订阅](https://n9e.github.io/zh/docs/events/subscriptions) · [Prometheus 查询 API](https://prometheus.io/docs/prometheus/latest/querying/api/) · [HolmesGPT Elasticsearch 工具](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/elasticsearch/)

MindCluster NPU Exporter 和 FaultDiag 提供昇腾专用证据。优先接入已有指标和诊断报告，按现场硬件和组件版本验证可用指标、HCCL 诊断和慢节点分析范围。华为文档显示，Exporter 指标受产品形态和 HDK 采集状态影响，FaultDiag 也有适用条件。巡检应能区分设备异常、正常和采集缺失。[NPU Exporter 指标](https://www.hiascend.com/document/detail/en/mindcluster/2600/clustersched/schedulingug/docs/en/scheduling/api/npu_exporter/01_prometheus_metrics_api.md) · [FaultDiag 能力](https://www.hiascend.com/document/detail/zh/mindcluster/2610/faultdiag/faultdiagug/docs/zh/faultdiag/ascend-faultdiag/01_introduction/01_overview.md) · [FaultDiag 使用条件](https://www.hiascend.com/document/detail/zh/mindcluster/2600/faultdiag/faultdiagug/docs/zh/faultdiag/user_guide/00_instruction.md)

| 用户现象 | 一期调查路径 | 首轮交付结果 |
| --- | --- | --- |
| 训练 Step 变慢 | 对比同配置、同训练阶段的 Step 基线，排查慢 rank、HCCL 和链路、NPU 利用率与 HBM、CPU 和数据 I/O；基线中单独处理预热、评估和 checkpoint | 退化起点、受影响 rank 或节点、相关证据和待验证原因 |
| 训练中断 | 对齐最早异常 rank、容器退出、设备故障、CANN/HCCL 报错和最近 checkpoint，梳理首发故障到后续超时的时间线 | 首发异常、影响范围、候选根因和可回查日志 |
| Loss 异常 | 按 Step 对齐 loss、学习率、梯度或溢出、训练配置与数据版本，结合重启或资源事件检查关联 | 训练异常证据、归因边界和待训练团队确认的数据 |
| 日常巡检 | 用固定查询检查采集完整性、节点及调度组件、设备健康、作业排队与重启、有数据时检查 checkpoint 新鲜度 | 固定规则判定状态，智能体补充异常证据与调查摘要 |

工程上可在明确作业和时间窗后并行查询多个数据源，并用队列和限流控制多事件并发。PoC 同时验证单事件的并行取证和多事件排队。采用独立的调查身份，Kubernetes 按资源与命名空间授予只读权限，ES 限定日志索引，Prometheus 限定查询时间窗与返回量。巡检可先用 CronJob 调用固定检查和调查接口。若采用 HolmesGPT Operator 的 ScheduledHealthCheck，则将管理巡检 CRD 的身份与生产资源调查身份分开。调查报告保留作业、时间窗、查询或回看链接、候选原因和证据缺口。[Kubernetes 工具](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/kubernetes/) · [CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/) · [HolmesGPT 定时巡检](https://holmesgpt.dev/latest/operator/scheduled-health-checks/)

## 用历史事件回放作上线判断

PoC 首先核对实际 910C 服务器型号、MindCluster/CANN/HDK 版本、组件部署、训练框架与 CRD、日志索引和夜莺 Webhook 样本。最关键的现场未知项是 Step、loss 与 rank 遥测是否已采集，以及作业重试后能否关联到当时的 Pod 和设备。对数据断流、字段缺失和证据冲突分别验证报告行为。

建议用 **12 个有人工复盘的历史事件和 6 个巡检样本**做首轮验证，覆盖三类训练症状、正常状态、已知异常及采集断流。给智能体的数据限定到故障当时的可见时间窗，按相同数据条件记录人工调查基线。对可归因样本，建议以 **首次有效证据中位耗时较人工下降至少 50%、已知根因 Top-3 命中至少 80%、报告证据可回查率至少 95%**作为 PoC 目标，同时报告样本分母、巡检误报与漏报，以及并发下的队列等待和查询失败情况。对关键遥测缺失的样本，验收能否准确指出缺失信号。上述数值是建议验收门槛，待客户样本和人工基线确定后校准。

## 选型落点

一期可以先交付中断调查和日常巡检，再依据训练遥测覆盖深度确定慢 Step 与 Loss 的归因范围。若主要瓶颈是作业关联或数据采集，先补齐这些证据会直接改善候选产品的共同能力。先按同一批故障回放验证夜莺单用与联合方案。允许人工确认时，验证夜莺与 ibex 能否覆盖三项硬需求。要求自动联动时，采用夜莺入口、HolmesGPT 调查和独立 FaultDiag 执行服务。
