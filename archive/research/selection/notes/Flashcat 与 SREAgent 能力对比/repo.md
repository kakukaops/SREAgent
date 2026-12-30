# SREAgent 仓库实证

## 已有能力与演示边界

### Takeaway
已具备夜莺 Agent 闭环中的昇腾训练领域扩展，覆盖中断和慢 Step 的演示以及两类诊断证据入口。生产环境能否复用商业底座需要独立验证，领域取证仍须完成。

### Cited Findings

- 现有交付修改夜莺 v9.3.0 源码，通过 Go Hook 注册工具，内置 training-interruption 和 training-slow-step。Go 侧五个工具涵盖 K8s Job/Pod、Events、FaultDiag 提交/查询、已有 Profile。服务端提供 Python HTTP 端点。 [安装入口](../../../../../modules/assistant/src/nightingale/install_overlay.py#L12) · [工具声明](../../../../../modules/assistant/src/nightingale/sre_tool_source.go#L47)
- 使用真实 Kubernetes、Prometheus、Elasticsearch 的 CPU Demo。慢 Step 通过真实 CPU barrier 验证慢 rank 与等待 rank 的区别，拓扑合成，默认 FaultDiag 合成。慢 Step 提示、告警轮询、恢复关联、本地原子写调查记录、独立报告文件均已实现。 [慢 Step 演练](../../../../../demos/README.md#慢-step-实时采集与调查-demo) · [告警流程](../../../../../demos/slow_demo.py#L113)
- Python 查询固定一个命名空间和作业类型，支持 batch Job、AscendJob、Volcano Job。Pod 按直接 owner UID 找，RankTable 来源为当前 rings-config；运行时 host 匹配只能得到 HCCL rank/NPU 候选，历史映射显式不可用。 [适配说明](../../../../../modules/cluster_inspection/docs/README.md) · [查询实现](../../../../../modules/assistant/src/tools.py#L60)
- ClusterOps 接口确实实现了异步提交、SQLite 持久化、单实例串行、部分报告和重启 interrupted；提交前核验失败 Pod，实际 /diag 以 Job 名和 namespace 提交，不能证明指定 Pod UID/历史轮次被采集。 [故障诊断](../../../../../modules/assistant/src/tools.py#L164) · [ClusterOps](../../../../../modules/cluster_inspection/src/clusterops.py#L30)
- Profile 工具按五维键读预登记 JSON 文件，检查路径边界及文件大小。返回可用、缺失、不可用状态；仅验证基本摘要结构，时钟对齐/覆盖/归因由 Skill 解释，未内置采集、自动解析和索引。 [Profile 读取](../../../../../modules/profiling/src/training_profile.py#L11) · [慢 Step Skill](../../../../../modules/step_trace/skills/training-slow-step/SKILL.md#L6)
- 需求中已提出并行调查、恢复、巡检、可回查报告、历史案例验收。建议 12 个复盘事件、6 个巡检样本；首次有效证据中位耗时相对人工降 50%、已知根因前三覆盖 80%、证据回查率 95% 都是建议验收目标。 [需求和验收](../../../../2026-12-26/system/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E9%9C%80%E6%B1%82%E6%96%87%E6%A1%A3.md#L28) · [验收目标](../../../../2026-12-26/system/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E9%9C%80%E6%B1%82%E6%96%87%E6%A1%A3.md#L53)

### Inferences

- 最优先补正式客户连接/权限预检及稳定关联键。把 cluster/namespace/run/attempt/step/rank、对象 UID、发生时间及采集来源落入证据对象。真实 NPU 的 Step/阶段/吞吐指标、CANN/HCCL/RankTable、历史设备拓扑和跨源时间对齐缺口比聊天 UI 或更多 Skill 更容易阻断根因定位。
- 证据质量可量化。先回放两类慢 Step、训练中断且重试、证据缺失/串租户负例，固定上游样本，分别评分证据命中、因果区分、拒绝错误归因、结果可回查。CPU 功能演示与实际客户性能诊断分开验收。

### Gaps

- 未重新启动/回放现场 NPU 环境。公开仓库交付的本地 Demo、HTTP 集成测试及数据协议不是 MindCluster 客户版实测证明。
- K8s 现场版本、Pod 间接 owner 链、RankTable 文件放置、轮次可关联性、真实异步任务恢复和吞吐需 PoC。当前 MindCluster 模式启动硬依赖 ClusterOps URL，联调只读模式需先解耦。 [启动约束](../../../../../modules/assistant/src/tools.py#L251)

## 企业能力缺口与建议边界

### Takeaway
先把现场连接、多源证据、可靠告警调查和权限审计做到可交付，再增加知识检索、巡检平台与人工审批的处置闭环。

### Cited Findings

- 夜莺扩展以用户名白名单控制暴露，调用下游使用共享工具令牌和服务端固定只读 K8s 身份。不同客户业务边界按仓库说明需独立实例与身份。 [权限与调用](../../../../../modules/assistant/src/nightingale/sre_tool_source.go#L24) · [现场接入](../../../../../deploy/docs)
- 慢 Step 使用 Demo 固定数据源与字段，告警由专用脚本轮询并新建 chat_id，本地文件记录生命周期。README/接入规范明确生产告警详情页及跨进程去重尚待实现。 [Skill 样例假设](../../../../../modules/step_trace/skills/training-slow-step/SKILL.md#L12) · [告警启动](../../../../../demos/slow_demo.py#L79) · [接入规范](../../../../../modules/observability/docs/训练指标与日志接入规范.md)
- 仓库可见的持久化范围为 Demo 调查状态和诊断任务。工具目录无客户 Runbook/事故检索、审批写操作或周期巡检。已有设计明确生产变更由客户授权流程执行。 [工具列表](../../../../../modules/assistant/src/nightingale/sre_tool_source.go#L47) · [需求边界](../../../../2026-12-26/system/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E9%9C%80%E6%B1%82%E6%96%87%E6%A1%A3.md#L35)

### Inferences

- P0 企业可交付：只读部署清单/离线构建及配置矩阵；最小权限、按客户业务组和数据范围隔离、工具执行审计；兼容已有监控/日志/告警；按告警指纹和触发轮次做幂等，任务入队、重启可恢复、超时/回查和告警恢复回填。评估能否复用企业平台的通用编排，但不预设自定义工具连接和运行时部署支持。
- P1 领域深度：历史拓扑持久化和 RankTable 版本适配，标准化 Profile/collective 对比、缺失/时钟可比性检查，扩展卡住、亚健康与巡检。在客户有知识库时，增加权限化检索 Runbook/历史事故，只用复核过的历史结论，并保留来源/适用版本。
- P2 有实际场景才做配置门户、多租户动态连接、联动变更（审批、执行、回滚、恢复验证）。已有夜莺 Agent 能跑多轮工具的情况下，无需另造执行循环或向量库才能交付第一个诊断场景。

### Gaps

- 未检出客户商业版本能力。能否对接原生外部工具、Skill、告警触发和结果回写，需拿真实客户版本与授权做接入实验。开源 /mcp 工具暴露不能充当这一证据。
