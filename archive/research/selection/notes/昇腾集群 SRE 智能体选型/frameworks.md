# 开源编排框架、巡检组件和其他候选

## 哪些许可证合规的项目适合作为底座或巡检辅助

### Takeaway
LangGraph 可作可控流程的备选编排库。K8sGPT 适合原生 K8s 对象巡检，作为选定调查引擎的可选证据源。

### Cited Findings
- LangGraph 核心仓库 MIT，支持持久化、流式进度、人工介入、并行化和有状态图，流程可混合确定性步骤与模型决策。官方发布页可见 11 月 14 日发布 1.2.22。 [开源仓库](https://github.com/langchain-ai/langgraph) [框架概述](https://docs.langchain.com/oss/python/langgraph/overview) [流程与智能体](https://docs.langchain.com/oss/python/langgraph/workflows-agents) [发布](https://github.com/langchain-ai/langgraph/releases)
- LangSmith Agent Server 的自托管模式有单独的许可证校验，官方文档列出隔离环境许可证或通过 LangSmith SaaS 校验的平台许可证，与 MIT 编排库是不同交付物。 [Agent Server 数据平面](https://docs.langchain.com/langsmith/data-plane)
- K8sGPT 和 Operator 均 Apache-2.0，组织仓库页面分别显示 2026-11-11、11-10 更新。CNCF 于 2023-12-19 以 Sandbox 级别接收 K8sGPT。Operator 的定期分析支持 Pod、Deployment、PVC、Job、CronJob、Node 等规则，可配置检查间隔和资源类型。项目技术审查文档另列出可选定制 analyzer（gRPC）和 MCP 服务。 [代码仓库](https://github.com/k8sgpt-ai/k8sgpt) [Operator](https://github.com/k8sgpt-ai/k8sgpt-operator) [维护状态](https://github.com/orgs/k8sgpt-ai/repositories) [CNCF](https://www.cncf.io/projects/k8sgpt/) [项目技术审查](https://github.com/k8sgpt-ai/k8sgpt/blob/main/GENERAL_TECHNICAL_REVIEW.md)
- Kubernetes CronJob 可触发定时巡检，支持 Forbid 避免同一 CronJob 并发，但 Job 仍需幂等。 [Kubernetes CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)

### Inferences
- LangGraph 可用于约束症状分诊路径、并行采证及持久化，但仍要开发工具封装、运行手册、入口、调度安全和报告；只在成品 SRE 智能体的 API 与扩展机制证明不足后引入。
- K8sGPT 擅长常规 K8s 工作负载异常，不能据文档推断它可完成训练 step 慢、HCCL 或 loss 的跨源归因。把其巡检结果加入统一证据链比另部署对话入口更合适。建议保持自动修复关闭，并核对 chart RBAC。

### Gaps
- 未在客户集群验证对应版本、巡检 API 压力、报告质量和自定义查询。

## 其他候选的功能和版本授权边界

### Takeaway
至少应展示一款多源成熟度候选和一款许可证边界反例。Robusta Classic 和 Keep 更贴近告警处理层，OpenRCA 是评测参考。

### Cited Findings
- IncidentFox 列出 Kubernetes、Prometheus、Elasticsearch 集成和专业 agent 路由。Apache-2.0 覆盖核心、编排器和 Helm chart。生产隔离与凭证代理为 BSL 1.1，RBAC 与 SSO 列于 Enterprise 列。Apache 转换日 2030-02-18。 [项目功能及版本说明](https://github.com/incidentfox/incidentfox#open-source-vs-paid) [许可证明细](https://github.com/incidentfox/incidentfox/blob/main/LICENSING.md)
- Keep 上游是分目录授权，ee/ 以外 MIT，ee/ 要求有效 Enterprise 订阅。它提供告警/事件/定时/手动触发的 YAML 工作流，面向告警聚合、补充和路由。勿写成 AGPL。 [Keep 功能](https://github.com/keephq/keep) [根许可证](https://github.com/keephq/keep/blob/main/LICENSE) [EE 许可证](https://github.com/keephq/keep/blob/main/ee/LICENSE)
- Robusta Classic MIT，使用规则和 Playbook 补充 Prometheus 告警、K8s 事件和日志；其 README 将 AI 根因分析指向 HolmesGPT，并将免费 UI 描述为 Robusta SaaS。 [Robusta Classic](https://github.com/robusta-dev/robusta) [Playbook 定义](https://github.com/robusta-dev/robusta/blob/master/docs/playbook-reference/index.rst)
- Tracer-Cloud/OpenSRE Apache-2.0，官方当前主线已定位为 CI/CD reliability CLI，Public Alpha；发布页可见 2026-11-11 0.1.2026.11.11。早期或镜像仍将其描述成通用 AI SRE 框架。与 praveenrejeti/opensre 是不同项目。 [Tracer 官方主库](https://github.com/Tracer-Cloud/opensre) [发布记录](https://github.com/Tracer-Cloud/opensre/releases) [同名项目](https://github.com/praveenrejeti/opensre)
- Microsoft OpenRCA 是含基线 agent 的 RCA benchmark，代码仓库标 MIT，资料以指标、日志、依赖图的离线样本为主。 [OpenRCA](https://github.com/microsoft/OpenRCA)
- Akmatori Apache-2.0，自部署，文档具备 Web 界面、Webhook、定时任务、K8s、VictoriaMetrics/Grafana 及本地 OpenAI-compatible 模型，涉及 SSH 和修复工具可在候选评估时检查默认工具及权限；README 未提供本场景两项关键原生集成（Elasticsearch、夜莺）的证据。 [Akmatori](https://github.com/akmatori/akmatori)

### Inferences
- IncidentFox 只在已经具备自管隔离和凭证方案，且客户接受仅交付 Apache 核心时进入备选。外层治理属于落地成本。
- Preserve 夜莺并用薄事件适配层时，不需要为使用 agent 引入额外的一整套告警管理系统。OpenRCA 的评估结构可借鉴，但应使用客户自己的已结案时间窗和证据标注来检验昇腾场景。
- 版本锁定时核查安装产物、第三方依赖、模型许可、镜像依赖、许可证内容和 NOTICE；Elastic 是现有独立服务，连接器和客户 Elasticsearch 实际发行版应各自核查。

### Gaps
- 未运行候选工具，未验证与客户 Elasticsearch 版本、夜莺事件结构和 MindCluster 版本兼容。候选项目 README 未提供原生 910C/HCCL 排查闭环的现场证据。
