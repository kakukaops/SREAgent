# 昇腾集群 SRE 智能体技术方案

| 项目 | 内容 |
| --- | --- |
| 版本 | v0.1，评审稿 |
| MindCluster 适配基线 | 26.2.0，客户 910C 的型号、组件版本和实际作业样本待联调核对 |
| 实现底座 | 夜莺开源版 v9.4.0，待源码构建与现场版本验证 |
| 关联文档 | [需求文档](%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E9%9C%80%E6%B1%82%E6%96%87%E6%A1%A3.md) · [选型报告](../../research/selection/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E9%80%89%E5%9E%8B.md) |

## 1. 选型与总体设计

以**夜莺现有助手和对话运行时**承载 SRE 调查，复用模型管理、会话、Skills、告警以及 Prometheus 和 ES 内置查询。新增 Kubernetes 取证与 FaultDiag 工具，在夜莺已有的 Go 扩展点注入。诊断执行和需要持久化的调查任务独立部署，减少对夜莺告警进程的运行影响。HolmesGPT 只作为同批案例的效果对照。 [夜莺工具定义](https://github.com/ccfos/nightingale/blob/v9.4.0/aiagent/tools/defs/defs.go) · [HolmesGPT Kubernetes 工具](https://holmesgpt.dev/0.46.0/data-sources/builtin-toolsets/kubernetes/)

```mermaid
flowchart LR
  User[值班人员] --> Chat[夜莺助手]
  Alert[夜莺事件订阅] --> Queue[调查任务服务]
  Timer[周期巡检] --> Queue
  Queue --> Chat
  Chat --> Metrics[Prometheus]
  Chat --> Logs[Elasticsearch]
  Chat --> Tools[只读取证与诊断服务]
  Tools --> K8s[Kubernetes 与 MindCluster]
  Tools --> Runtime[FaultDiag 执行环境]
  Chat --> Report[调查报告与证据引用]
```

## 2. 夜莺扩展方式

v9.4.0 源码声明 `AgentToolSourcesHook(agent, user)`，用于向对话提供外部工具源。优先实现精简的 Go 接入层，将固定工具定义及调用处理接入夜莺对话，并随自建夜莺镜像发布。夜莺对外的 `/mcp` 可供其他客户端读取夜莺数据，助手侧的工具注入通过 Hook 完成。独立诊断服务可先用内部 HTTP；只有需要被其他智能体复用时，再提供 MCP 接口。 [v9.4.0 Router 源码](https://github.com/ccfos/nightingale/blob/v9.4.0/center/router/router.go) · [夜莺 MCP 工具](https://n9e.io/zh/docs/reference/mcp-tools)

PoC 首先验证自定义工具在现有助手会话中的注册、模型选择、参数路由、授权和结果回传，并检查同一扩展在后台调查入口是否生效。后台入口优先复用可授权的官方接口，验证 A2A 的调用身份、工具注入与结果读取。若后台入口无法覆盖上述能力，在薄扩展中新增内部任务入口，复用夜莺会话运行时。交互确认型诊断可评估 ibex，常规只读调查用参数化查询工具。 [夜莺 A2A](https://n9e.io/zh/docs/ai/a2a) · [ibex 执行定义](https://github.com/ccfos/nightingale/blob/v9.4.0/aiagent/tools/defs/defs.go)

## 3. 工具与数据设计

| 建议工具 | 输入 | 处理和输出 |
| --- | --- | --- |
| `get_training_context` | 集群、作业名或 Run ID、时间窗，可选命名空间 | 匹配作业及执行轮次，返回 Job UID、Pod UID、节点、设备物理 ID、rank 类型和 ID、映射有效时间及证据来源。多候选、历史缺失和实时快照分别标记。 |
| `query_k8s` | 集群、命名空间、资源类型与对象或选择器 | 用只读 Kubernetes API 查询作业 CRD、Pod、Events、Node 或允许读取的配置对象。必须实际执行命令时，可用同样参数映射到固定的 `kubectl` 查询。输出资源标识、容器退出状态和事件时间。 |
| 夜莺内置指标与日志工具 | 已授权的数据源、作业或 Pod 条件、时间窗 | 原生查询 PromQL 和 ES 原始日志。按现场索引和标签配置作业关联字段，限制查询时间窗、返回量与并发。 |
| `start_faultdiag` | 已解析的作业上下文引用、允许的诊断模式和请求标识 | 校验输入完整性，准备日志或关联现场日志包，将任务放入队列。返回任务 ID、输入覆盖与当前状态。重复请求返回既有任务。 |
| `get_faultdiag_result` | 诊断任务 ID | 返回执行状态、摘要、报告链接、日志覆盖及失败原因。区分真实运行、回放与合成结果。 |

### MindCluster 26.2.0 适配基线

本地用现有 kind 集群、CPU 作业和 26.2.0 接口样本验证。优先按客户实际作业类型读取 AscendJob 或 Volcano Job，结合 Pod 归属、设备分配字段和 RankTable 实现 `get_training_context`。记录官方资源定义与样本的版本和来源。首个回归用例复现 rank 在重调度后换节点或设备，按故障时间返回旧映射。缺少历史记录时返回缺口。ClusterD 订阅按现场保留窗口和设备映射覆盖决定是否接入。文档中较早版本的接口引用用于理解机制，字段和权限以 26.2.0 的源码、部署包和现场样本校验。

26.2.0 发布说明新增了 FaultDiag 的 K8s 集群运维 Agent，可收集失败作业日志并执行诊断。保留夜莺的对话和跨源调查入口，验证新版组件的调用接口、所需权限及结果格式后，再决定诊断服务复用其中的采集与诊断能力，或直接调用 `ascend-fd`。现场联调按客户机型核对 HDK、CANN 和各 MindCluster 组件配套。 [官方版本说明](https://gitcode.com/Ascend/mind-cluster/blob/master/docs/zh/release_notes.md)

### 作业关联与历史留存

Kubernetes 作业对象、Pod 标签和注解提供作业归属及节点。Ascend Operator 的 RankTable 提供设备与通信 rank 对应关系。接入实际客户版本、作业类型及 RankTable 存放模式。实时读数用于当前调查，历史调查使用故障时间窗的快照。按现场能力选择订阅 ClusterD 或监听作业、Pod 与可用 RankTable，最少保留集群、Job UID、Pod UID、分配生效时间和来源。进程级重启若复用同一个 Pod UID，用训练日志中的启动标识、容器重启信息或现场可用的重试记录区分，证据不足时保留不确定状态。 [RankTable 格式](https://www.hiascend.com/document/detail/en/mindcluster/2610/clustersched/schedulingug/docs/en/scheduling/06_api/14_hccl.json_file_description.md) · [ClusterD 作业订阅](https://www.hiascend.com/document/detail/en/mindcluster/2610/clustersched/schedulingug/docs/en/scheduling/06_api/04_clusterd/07_job_information_apis.md)

按同一时间基准对齐采集和事件时间。训练 Step、数据批次、Loss、分阶段耗时和进程 rank 来自现有训练遥测，字段覆盖按作业模板登记。报告中的证据至少保留时间窗、数据源、对象或查询引用以及采集状态。

### FaultDiag 执行

将日志准备、清洗、汇总、执行和报告解析封装在诊断服务。按诊断模式验证训练日志、CANN 日志和必要的主机、设备或网络输入。先验证客户现有采集与导出是否保留所需原始信息，再选择从 ES、日志归档或客户既有采集链路准备文件。以作业轮次和时间窗隔离输入；同一任务记录输入清单、工具版本、执行结果和报告校验信息。诊断运行采用独立执行身份与受限工作目录，按模式设置并发、超时和失败重试。 [FaultDiag 输入与流程](https://www.hiascend.com/document/detail/en/mindcluster/2610/faultdiag/faultdiagug/docs/en/faultdiag/ascend-faultdiag/01_introduction/01_overview.md)

## 4. 调查与巡检流程

| 场景 | 调查步骤与判定 |
| --- | --- |
| SC-01 启动超时 | 作业调度与 Pod 状态 → 初始化日志 → checkpoint 加载、数据预热及 HCCL 建链。记录最晚完成阶段。 |
| SC-02 卡住、SC-04 中断 | 解析故障轮次后并行读取 Step 进度、容器状态和各 rank 日志。找首个异常及后续传播，具备输入且符合模式时启动 FaultDiag。 |
| SC-03 慢 Step | 在同阶段与同角色 rank 内对比数据、计算、通信及保存耗时。按历史基线识别持续拖尾，关联设备、链路和存储证据。报告区分先慢与被动等待。 |
| SC-05 重试与续训异常 | 对齐失败阶段、重调度轨迹和 checkpoint 产出及恢复；从跨轮次复现模式判断后续验证方向。 |
| SC-06 Loss 与数值异常 | 对齐批次、训练配置、学习率、梯度与重启事件。应用或数据证据缺失时给训练团队补查项。 |
| FR-07 巡检 | 调度固定查询并按规则判定状态，异常时复用调查工具，保留周期结果与采集覆盖。 |

Skills 负责场景调查顺序、继续取证条件和报告结构。任务服务负责触发、超时、去重与持续状态。告警触发和周期巡检使用同一提交入口，基于集群、事件标识或巡检计划实例去重。同一任务在解析身份后可并行取证，慢诊断支持异步执行与查询进度。收到告警恢复事件时更新调查上下文，保留已经采集的证据。后台重启后继续查询既有诊断任务或明确标记中断状态。

节点处置采用证据分级。持续亚健康可建议阻止新调度，强证据可建议隔离或重调度。报告列出候选节点、证据、影响作业、checkpoint 和恢复检查。生产处置由客户既有授权及调度策略执行。 [MindCluster 故障分级](https://www.hiascend.com/doc_center/source/en/mindcluster/730/clustersched/schedulingug/dlug_api_036.html)

## 5. 权限与交付

- 夜莺对话用户与后台任务身份分别授权。诊断服务校验业务组、集群和命名空间映射，记录发起人和执行身份。取证账号只读访问指定 Kubernetes 资源、ES 索引和 Prometheus 数据范围。
- 模型只提交结构化参数。执行端校验资源类别、诊断模式、目标和时间窗。工具输出以证据数据进入对话，日志正文不具备授权效力。执行与查询日志按客户数据策略留存和脱敏。
- 固定夜莺源码标签、镜像摘要和依赖，保留 Apache-2.0 软件的许可证及声明。模型、Elasticsearch、MindCluster/FaultDiag 与依赖按实际交付物料核查。上线先用独立环境验证客户夜莺版本升级、数据库迁移、Redis 和告警路由，再安排灰度。 [夜莺版本许可证](https://github.com/ccfos/nightingale/blob/v9.4.0/LICENSE) · [升级说明](https://n9e.io/zh/docs/help/release-notes)

## 6. 实施与验收

| 阶段 | 实施内容 | 退出条件 |
| --- | --- | --- |
| 技术验证 | 在客户目标标签构建夜莺镜像，注入一个只读工具，验证用户权限、模型调用、对话回传和后台入口。 | 用现有助手查询指定 Pod 并返回证据，越权请求可见地拒绝。 |
| 本地 Demo | 8 卡服务器可先用 CPU 模拟训练 Job，运行真实 K8s、Prometheus 和 ES，制造一次容器退出与重试。夜莺触发调查并调用回放诊断服务。 | 在同一份报告中引用三路真实查询与明确标注的诊断回放，关联到故障轮次。 |
| 客户 PoC | 接真实 MindCluster CRD、RankTable、训练日志与 FaultDiag；补齐慢 Step、卡住、断流和重调度案例。 | 验证历史映射、厂商工具实际输入与报告回传，按需求文档量化验收。 |
| 生产试运行 | 灰度开通告警触发和巡检，验证并发、去重、限流、授权和升级回退。 | 告警正常分发，调查独立限流，报告和指标可审计。 |

需求与实现对应关系如下。FR-01 至 FR-04 由工具与数据设计覆盖，FR-05 和 FR-06 由调查及处置流程覆盖，FR-07 和 FR-08 由任务服务和巡检覆盖，FR-09 由各场景报告及证据引用覆盖。当前扩展点和厂商接口来自公开版本资料。本地构建、现场版本兼容性、历史映射覆盖和真实 FaultDiag 执行尚待验证。
