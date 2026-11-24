# 开源 SRE 产品、许可证和活跃度

## 哪款可作为 910C 调查智能体？

### Takeaway
选 HolmesGPT OSS 作为唯一一期主引擎。按客户环境接入原生 K8s、Prometheus、Elasticsearch 工具，另补夜莺入站桥接及训练作业、NPU 诊断知识和工具。

### Cited Findings
- 0.46.0 标签许可证为 Apache-2.0。GitHub 发布页标记 Latest，日期 11 月 4 日。CNCF 确认 2025-10-08 接收为 Sandbox。较旧第三方文章或会议资料写 MIT，引用交付标签许可证。 [0.46.0 LICENSE](https://github.com/HolmesGPT/holmesgpt/blob/0.46.0/LICENSE) [发布页](https://github.com/HolmesGPT/holmesgpt/releases/tag/0.46.0) [CNCF](https://www.cncf.io/projects/holmesgpt/)
- 自托管 Helm/Docker，CLI 互动模式，HTTP API /api/chat 和 /api/investigate，提供工具调用及结构化输出。大模型接入可用内网 OpenAI-compatible API，模型及服务需支持工具调用。项目将 Web UI 标为第三方，客户前端入口依需实现或评估第三方。 [安装与 API](https://holmesgpt.dev/latest/reference/http-api/) [模型服务](https://holmesgpt.dev/0.41.0/ai-providers/openai-compatible/) [项目](https://github.com/HolmesGPT/holmesgpt)
- 内建 Kubernetes、Prometheus、Elasticsearch/OpenSearch toolset，K8s 内建默认以 Pod ServiceAccount 或 CLI kubeconfig 调只读 kubectl，另有 OAuth/OIDC 的 Kubernetes MCP 及独立写入 remediation MCP。ES 有专门工具配置页。 [工具列表](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/) [K8s](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/kubernetes/) [ES](https://holmesgpt.dev/latest/data-sources/builtin-toolsets/elasticsearch/)
- 0.26.0+ 当前官方术语为 Skills，早期版本用 legacy runbooks。支持以本地文件/Helm 配置等加载，按用户问题或告警匹配后执行调查步骤。支持 HTTP connector 并提供限定 host、method、path 的白名单。 [Skills](https://holmesgpt.dev/latest/reference/skills/) [HTTP Connectors](https://holmesgpt.dev/latest/data-sources/api-toolsets/)
- Operator 通过 ScheduledHealthCheck CRD 实现 cron 巡检（UTC），有执行结果记录与按需通知模式。其 ServiceAccount 对自身 CRD 有写权限，可与调查 Agent 对训练资源的只读身份隔离。 [Scheduled Health Checks](https://holmesgpt.dev/latest/operator/scheduled-health-checks/) [Operator RBAC](https://holmesgpt.dev/latest/operator/configuration/)

### Inferences
- 夜莺 webhook → 自建轻量转换与队列层 → Holmes /api/investigate，鉴权、去重、限流并传 source/title/description/subject/context。主动提问通过 /api/chat 或前端 API。
- 固定巡检项由确定性查询/阈值给出状态，Holmes 对异常补证和摘要。证据层保留指标/日志查询条件、时间窗、对象及证据链接。
- 并发调查是运行时及模型的实测指标。若要稳定实现单事件内 K8s/Prometheus/ES 并发取证，可封装明确范围的并发聚合接口，然后由 Holmes 做后续验证。
- 限制工具网络与租户范围。工具只读需由凭据/RBAC/索引访问控制落实，并将日志当作不受信文本。内部数据边界应包括模型输入、日志和调用追踪。

### Gaps
- 官方内置清单未见夜莺、Ascend 910C、MindCluster 专用诊断。尚无客户集群接通、具体版本兼容及诊断准确率的验证。业务指标和 rank/Pod/node/NPU 关联需先盘点。

## 有哪些商业友好备选，应如何定位？

### Takeaway
kagent 是平台型备选，Aurora 是带完整事件界面的替代对照，K8sGPT 是基础巡检工具。OpenSRE upstream 已转为 CI/CD，排出主选。

### Cited Findings
- kagent Apache-2.0、CNCF 项目，发布页当前 Latest v1.0.1（11 月 12 日）。K8s-native agent 框架，可通过 CRD 与 MCP 组装，官方工具列表列 K8s、Prometheus、Grafana 等，未列 Elasticsearch、夜莺。 [许可证和定位](https://github.com/kagent-dev/kagent) [工具](https://kagent.dev/tools) [发布](https://github.com/kagent-dev/kagent/releases/tag/v1.0.1)
- K8sGPT Apache-2.0，CNCF Sandbox，当前 Latest v0.4.41（10 月 21 日）。通过 analyzer 查集群对象，LLM 可选做解释，可在 CLI、gRPC/HTTP 或 operator 运行，Prometheus 为可选集成。 [项目](https://github.com/k8sgpt-ai/k8sgpt) [架构](https://github.com/k8sgpt-ai/k8sgpt/blob/main/SECURITY_SELF_ASSESSMENT.md) [发布](https://github.com/k8sgpt-ai/k8sgpt/releases/tag/v0.4.41)
- Aurora Apache-2.0，Latest v1.5.24（11 月 12 日）。有内部部署、事件面板、Kubernetes、Grafana、并行诊断、事后分析，并依赖 Memgraph、Vault、PostgreSQL、Redis、S3 兼容存储等组件。官方连接器未见 Elasticsearch 或夜莺直连。部分连接器功能另有产品授权限制，例如文档所列 CloudBees Webhook 为 Gold+；默认依赖 Memgraph Community 为 BSL（仅以最终镜像、版本与交付形态核查）。 [Aurora](https://github.com/Arvo-AI/aurora) [发布](https://github.com/Arvo-AI/aurora/releases/tag/v1.5.24) [连接器](https://github.com/Arvo-AI/aurora/blob/main/website/docs/integrations/connectors.md) [Memgraph BSL](https://github.com/memgraph/memgraph/blob/master/licenses/BSL.txt)
- OpenSRE 当前 Tracer-Cloud/opensre upstream 为 Apache-2.0、Public Alpha，自述面向 CI/CD 故障。cognis-ai/cognis-ops 保留了较早的 incident investigation 方向，Apache-2.0/公开 Alpha，连接器列出 K8s 和 Elastic，Prometheus 未见直接集成。 [OpenSRE upstream](https://github.com/Tracer-Cloud/OpenSRE) [旧方向 fork](https://github.com/cognis-ai/cognis-ops)

### Inferences
- 如目标演变为统一承载多套 agent 或 MCP 工具治理，可回看 kagent。它的自定义接入与事件流程搭建成本在本场景高于 Holmes。
- K8sGPT 适合作为基础 K8s 扫描的可选工具，但核心调查需要把训练症状、历史指标、日志和调度事件关联，一期无需叠加。
- 若事故看板与知识库成为主优先级可评估 Aurora，但部署依赖、许可证审查和本地数据集成成本上升。

### Gaps
- 研究为公开证据纸面评估。所有候选需实测客户内网、ES 版本与认证、K8s/MindCluster API 版本及并发限额。发布活跃度只作维护信号，CNCF Sandbox 表示治理成熟度阶段。
