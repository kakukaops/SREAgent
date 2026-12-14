# 昇腾训练慢 Step 现场对接与验收指南

适用对象为客户训练框架、集群运维、监控、网络和存储负责人，以及 SREAgent 联调人员。本文用于会前资料收集、现场接入和结果签收。

首轮建议选一个授权的真实多节点昇腾训练作业。验收目标是从一条慢 Step 告警定位到具体执行轮次和 Step，识别最早出现差异的 rank 与阶段，查到事故时的 Pod、节点、NPU 和通信组，并给出可复查证据。实际版本、指标名、阈值和保留期由双方根据现场样本确认。

## 1. 接入方式与范围

- 现场基础验收使用 Python 只读检查脚本和确定性诊断工具。夜莺接告警；具备授权模型时可启用智能体辅助解释。两条验收结果分别记录。
- 客户已有夜莺时，可配置告警订阅和 Webhook，经接收服务调用我方夜莺的调查接口。客户侧保留原夜莺部署。告警接收、跨进程去重和自动发起调查需现场联调。若接入桥尚未就绪，首轮可用脱敏真实告警样例手工发起调查，并将自动触发单独验收。
- 客户侧 MCP 按需启用，用于回查客户夜莺告警或规则。指标、日志、K8s 和 Profile 各自配置访问路径。客户使用其他告警系统时，按其实际回调样本适配。
- 首轮以既有采集、只读查询和授权样本回放为主。新增框架埋点、在线 Profiling、故障注入或生产配置修改，由对应负责人在约定窗口执行。支持训练中断的 FaultDiag 属于可选旁路，慢 Step 优先使用阶段数据和性能 Profile。

## 2. 指标与证据清单

P0 为首轮归因必需，P1 按要验收的原因分支开通，P2 按需采样。字段为统一语义，现场需登记真实名称、单位、采样周期、保留期和查询方式。

| 等级与分类 | 需接入的信号 | 来源与关联维度 | 诊断用途 |
| --- | --- | --- | --- |
| P0 作业进度 | Step 耗时或分布、最后成功 Step 时间和计数、作业状态、预期与实报 rank 数 | Trainer 或 launcher，按集群、命名空间、run、attempt | 区分慢步、停步、退出和采集中断 |
| P0 工作量与基线 | 有效 tokens/s 或 samples/s、每步 token 或样本数、序列长度、batch、梯度累积、模型与并行配置、预热／稳态／评估／checkpoint／恢复标记 | 训练框架、作业配置，按 run、attempt、Step 窗口 | 区分负载变化与同等工作量下的性能回归 |
| P0 逐 rank 阶段 | Step 起止、数据等待、forward、backward、optimizer、通信等待，以及适用的 checkpoint、评估阶段 | 框架结构化日志或已上线采集器，按 attempt、Step、rank、角色和阶段 | 找最早出现差异的阶段，区分首发 rank 与受影响 rank |
| P0 运行与设备映射 | Workload UID、Pod UID、容器身份、重启记录、节点、实际分配设备、训练 rank、HCCL rank、通信组成员与世代 | K8s、launcher、设备插件、RankTable、框架进程组记录 | 查询故障时的节点、卡和同组对照，支持重调度回放 |
| P0 数据质量 | 抓取状态、最后上报时间、事件到入库延迟、预期与实际覆盖、跨节点时间偏移或误差 | 监控、日志管道、拓扑采集、时钟同步状态 | 识别缺失和迟到，限定跨 rank 时间线结论 |
| P1 输入管道与存储 | batch ready、队列空等、worker 耗时、读取／解码、重试、挂载或 endpoint 级读写延迟和吞吐 | DataLoader、文件系统／对象存储客户端及监控 | 检验数据等待或 checkpoint I/O |
| P1 主机与容器 | CPU 使用率及 throttling、运行队列或 PSI、内存压力、缺页、OOM、节点和 Pod 事件 | 主机 Exporter、kubelet／cAdvisor、K8s | 检验 CPU 供给、容器配额、内存压力和调度异常 |
| P1 NPU 健康与负载 | AI Core／Vector Core 利用率、显存、温度、功耗、频率、降频及设备错误，按版本取可用项 | MindCluster NPU Exporter、驱动或现场设备平台，按节点和物理设备标识 | 核对慢 rank 所在卡的健康与负载 |
| P1 通信与网络 | HCCL 异常、通信类型和消息量，NIC／HCCS／RoCE 端口流量、链路状态、错误、重传及适用的 PFC、ECN、CNP | HCCL／CANN、设备和网络监控，按通信组、设备端点、端口 | 核查同窗通信退化。端口归因需有可核验的路径证据 |
| P2 短窗口 Profile | 同组异常／正常 Step 的算子、空档、通信序列、消息大小、实际可获取的 ready／submit／start／complete 边界 | 已有 Ascend Profile、Insight 或现场认可工具，记录制品引用和覆盖 | 区分前置晚到与通信执行变慢，检查计算通信重叠 |

Step 默认按框架一次 optimizer step 定义，现场记录梯度累积、microbatch、同步和 checkpoint 口径。明确耗时是主机墙钟、设备耗时还是代理值。Prometheus 保存聚合和精选维度，逐 Step、Pod UID、通信序列及历史设备绑定放结构化日志、拓扑索引或 Profile 制品。

## 3. 关联规则和拓扑

| 从哪里查到哪里 | 关联键和核验规则 |
| --- | --- |
| 告警 → 作业与调查窗口 | 用 `cluster_id + namespace + run_id + 时间窗`。保留事件 ID 或指纹、规则、触发与恢复时间、阈值和观测值。用训练平台运行 ID 映射到 workload UID。 |
| 作业 → 执行轮次与 Step | 用 `run_id + attempt_id + step_id`，保留集群和命名空间作用域。重试或续训后的相同步号按轮次区分。同 Pod 内进程重启也要更新 attempt。 |
| Step → rank 和阶段 | 加 `global_rank + phase`，重复阶段增加实例序号。同角色、同并行配置和相近工作量才作为基线。 |
| rank → 物理设备 | 用事故时刻的 rank／进程绑定、Pod UID、容器和实际节点，连接设备插件分配与物理标识。分列 global rank、HCCL rank、容器设备索引及宿主设备 ID。 |
| Step → 通信操作 | 用 `attempt_id + group_id + group_generation + collective_seq`，核对组成员、操作类型和字节数。跨机比较 ready 或完成时刻前核实时钟口径及误差。 |
| 物理设备 → 基础设施证据 | 按事故时的设备／节点关联 NIC、端口、交换机或实际存储挂载。仅有候选路径时保留候选集合。 |
| Step → Profile | 按集群、命名空间、run、attempt、step 读取。校验采集时间窗、实报 rank、版本与文件引用，再使用摘要或原始时间线。 |

拓扑关系应保存来源、观察时间和有效区间 `valid_from / valid_to`。Pod 重建、卡分配或通信组变化时保留上一版本。事故时刻命中多个绑定、缺少历史快照或时间偏差超限时，报告列明影响和缺失字段。

**现场抽查方法**。取已知慢步，用告警找到 attempt 和 Step，再按阶段日志选出离群 rank。随机抽查该 rank 及一个对照 rank 的 Pod、节点、物理卡和同组成员。重调度后使用原告警重新查询，核对旧绑定与原始记录一致。

## 4. 请客户提前提供的资料

| 系统与负责人 | 需要的文档或配置 | 至少一份脱敏样本 |
| --- | --- | --- |
| 训练平台／Trainer 团队 | 作业提交流程、框架及 launcher 版本、Step 和吞吐定义、rank 与并行策略、checkpoint 与重试规则、字段字典 | 同配置正常和慢步窗口的逐 rank 日志、启动参数摘要、run／attempt 映射 |
| K8s／MindCluster 管理员 | K8s、MindCluster、CANN、驱动、固件、设备型号，作业 CRD 的 GVK、调度器和设备插件版本，RankTable 或 ClusterD 接口说明 | 同一作业的 Workload、Pod、Events、设备分配、RankTable／进程组样例，优先提供重建前后各一份 |
| 时序监控团队 | Prometheus、AOM 或现用平台的数据源及查询接口，指标目录、典型标签、单位、采样间隔、保留期、限流和只读授权 | 同一个作业窗口的 Step、主机和 NPU 样本，附可复现查询及预期标签 |
| 日志平台团队 | Elasticsearch 或现用日志平台的索引／流、mapping、时间字段、时区、过滤语法、留存与脱敏规则 | 结构化阶段日志、K8s 事件、CANN／HCCL 日志，以及落库延迟样例 |
| 夜莺／告警团队 | 版本和版本类型、业务组、规则、通知／订阅配置、Webhook 请求体、鉴权、重试与恢复语义 | 同一事件的触发、重复投递和恢复载荷。若启用客户侧 MCP，再提供接口和只读授权说明 |
| Profiling／制品负责人 | 支持的工具、版本、采集范围、时钟对齐方式、文件结构、读取接口与开销评估 | 同组 rank 的一个正常窗口和一个异常窗口，带 manifest 与采集覆盖说明 |
| 网络／存储团队 | 设备端口和链路映射、RoCE／HCCS 监控字段、共享路径口径、卷或 endpoint 映射 | 同事故窗的端口及存储遥测和拓扑。仅验收阶段与 rank 定位时可后补 |

资料采集表每行登记客户负责人、版本、接入地址或制品引用、认证方式、权限范围、当前状态和缺口。凭据通过客户认可的方式配置，文档及样本中只填写凭据引用。联调前确认我方夜莺和模型服务的部署位置、模型可接收的数据范围、访问方向、TLS、审计、保留期限和清理方式。默认使用测试命名空间及专用只读身份，核验未授权范围访问会被拒绝。

## 5. 现场联调与验收

1. **确认可查。** 从部署侧逐一验证时序查询、日志查询、K8s 读权限和制品读取。核对同一作业真实样本的时间、字段、单位、覆盖率和重试语义。
2. **确认可关联。** 选定正常和慢步窗口，人工建立参考结论。用事故时拓扑核对两个 rank 的物理绑定，再跑规则诊断并与人工参考结果对照。具备夜莺回调时追加自动调查验收。
3. **确认告警闭环。** 用约定测试规则或历史回放记录触发、重复投递、恢复、调查任务与报告。若已接 Webhook，确认同一事件重复投递只创建一次调查，恢复与同一事件关联。
4. **确认性能与回退。** 记录采集前后 Step 耗时、时序基数、日志量、查询与规则诊断时延和 Profile 开销。由双方在执行前约定预算与停止条件。结束后停用临时规则、回调或采样配置，按约定处理样本和临时权限。

| 用例 | 通过判据 |
| --- | --- |
| 同配置稳态和计划内 checkpoint | 稳态有可比基线。计划内阶段可识别，结论能解释耗时来源。 |
| 单 rank 数据或计算晚到 | 定位正确 attempt、Step、首发 rank 与阶段，引用同组对照。若证据支持等待传播，列明时间依据。 |
| 通信完成变晚 | 同一 collective 能对齐组成员、消息量和时序。报告区分晚到、通信耗时增加与证据不足。 |
| 重调度或续训 | 旧告警仍回查到旧 Pod UID、旧设备和对应轮次。新轮次相同步号查询独立。 |
| 部分 rank 缺失、断采或时钟不齐 | 明确缺失范围及结论边界。停步、过期采样和慢 Step 有可区分的状态。 |
| 恢复与重复通知 | 在已接事件桥时重复投递只产生一次调查。恢复指纹可核对，并检查 Step 推进和吞吐是否恢复。 |

每项记录用例、作业与时间窗、预期、实测、证据引用、耗时、结论（通过／未通过／待补证）以及责任人。若首轮只有历史样本，现场自动触发、在线采样以及网络路径归因按其实际完成状态单列。交付物包括实际指标映射表、一个跨源可复查的调查案例、测试结果和待补数据清单。

[训练指标与日志接入规范](../../modules/observability/docs/%E8%AE%AD%E7%BB%83%E6%8C%87%E6%A0%87%E4%B8%8E%E6%97%A5%E5%BF%97%E6%8E%A5%E5%85%A5%E8%A7%84%E8%8C%83.md) · [生产观测与拓扑设计](../../modules/observability/docs/%E5%88%86%E5%B8%83%E5%BC%8F%E8%AE%AD%E7%BB%83%E6%85%A2%E6%AD%A5%E7%94%9F%E4%BA%A7%E8%A7%82%E6%B5%8B%E9%9B%86.md) · [当前 Demo 与 Profile 入口](../../README.md)

## 6. 现场记录模板

| 会前确认项 | 客户填写 |
| --- | --- |
| 测试窗口、集群、命名空间与试点作业 | |
| 训练、平台、监控、网络／存储负责人 | |
| 正常与异常样本的 run、attempt 和时间窗 | |
| 接入方式、部署位置、网络方向与权限范围 | |
| 允许的监控开销、停止条件和执行负责人 | |

| 指标或证据语义 | 现场字段／查询 | 单位、周期和留存 | 关联标签／覆盖 | 负责人和待办 |
| --- | --- | --- | --- | --- |
| Step 耗时和进度 | | | | |
| 逐 rank 阶段和工作量 | | | | |
| 事故时 Pod／设备／通信组映射 | | | | |
| Profile 和基础设施证据 | | | | |

| 用例 | 预期结果 | 实测与耗时 | 证据引用 | 结论与责任人 |
| --- | --- | --- | --- | --- |
| | | | | |

## 7. 真实 A3／910C 专项验收

先用本地 [告警与巡检回放](../../modules/fault_isolation/docs/README.md#告警调查与巡检) 验证流程。到现场后，选一个授权的多节点作业，保存一次健康、一次异常、一次异常后重调度或续训的原始证据。每份记录注明指标与索引查询、采集关闭和开启时的训练配置，并保留相同角色和工作量的对照。

| 项目 | 现场操作与留存 | 研发验收目标 |
| --- | --- | --- |
| 识别与定界 | 在确认的异常发生时记录首个慢 Step、确认 Step、报告完成时间，以及由训练人员独立标注的异常资源。用同一冻结用例集计算精确率和召回率。 | 持续异常在 3 个 Step 内确认；确认后 30 秒内定界；已覆盖用例的精确率和召回率均达到 95% |
| 历史和通信 | 交叉引用重调度前后的 Job UID、Pod UID、Attempt、RankTable、HCCL 组成员和世代；比对同一 collective 的时间、消息量、时钟误差与端口路径。保留缺证对照。 | 旧事件可找回旧绑定，取不到粒度足够的证据时报告给出缺口 |
| FaultDiag | 使用已确认失败 Pod 提交真实任务，记录任务 ID、上游报告原文、资源范围、查询时间和事故匹配依据。 | 原始报告可回查；作业级证据的 Pod 归因有独立证据 |
| 常态观测开销 | 在可比的训练窗口交替启用和停用采集，比较同工作量的中位 Step 耗时，并记录 CPU、时序基数与 ES 写入量。 | Step 耗时增幅不超过 0.5% |
| 续训与回退 | 由现场人员在批准窗口执行 checkpoint、隔离、续训及必要回退。记录每步状态、旧新设备、同工作量恢复耗时和操作时间线。 | 额外耗时恢复至少 90%；相对现行处置流程 MTTR 降低至少 50%；正常资源误摘除率不超过 1% |

目标来自研发计划，测量后记录实际值和样本量。定义额外耗时恢复比例为 `(事故 Step 耗时 - 恢复 Step 耗时) / (事故 Step 耗时 - 健康 Step 耗时)`。开销用 `(启用采集的健康中位耗时 / 停用采集的健康中位耗时) - 1` 计算。将慢步持续检测、诊断耗时和现场执行恢复耗时分别记录。

## 8. 计算服务器与网络连线交付

| 关联步骤 | 现场交付字段 | 来源与核对方式 |
| --- | --- | --- |
| 作业 rank → NPU | 集群、命名空间、run、attempt、Pod UID、Node UID、RankTable 的 rank 和物理 Device ID、设备 UUID 或已核实的稳定资产 ID | Kubernetes 和 Device Plugin 的实际分配，事故轮次 RankTable，设备侧 `npu-smi` 和 NPU Exporter |
| NPU 端口 → 交换机接入口 | NPU 稳定设备 ID、物理端口、对端交换机资产 ID／ESN、槽位或 ASIC、面板口及拆分通道 | RoCE 核对端点与交换机双向 LLDP；灵衢使用设备盘点、L1/L2 布线和双端链路报告。记录观察时刻和有效期。RankTable 的通信端口号不能用于匹配面板口 |
| 接入口 → 上联或 L1/L2 | 双端端口、网络平面或子平面、链段、`link_id`、证据地址及换线历史 | 交换机端口盘点、网络管理系统、LLDP、机柜布线记录或已验证的双端报告 |
| 端口 → 指标和日志 | `cluster_id`、`switch_uid`、面板口和拆分通道；光模块还需 lane。保留原始采样、发生和入库时间 | Prometheus 采集与 Elasticsearch 日志解析使用同一资产字典，端口别名先映射到正名。分别保留端点、交换机、收发方向和协议 |

交付一份与模拟 `fabric-inventory/links.ndjson` 同格式的 NDJSON。每行提供 `link_id`、`segment`、`source=customer_observed`、`source_ref` 和 `left/right` 双端。端点提供 `device` 与 `port`，设备侧起点补 `node_uid`，交换机侧补 `device_uid`，与采集标签 `switch_uid` 相同。设备清单使用这份库存里相同的 NPU 稳定 ID，`fabric_link_ids` 依次指向从 NPU 到指标证据端口的链路。链段采用 `roce_access`、`roce_uplink`、`hccs_electrical`、`hccs_optical`。链路 ID 用 `左设备:左端口|右设备:右端口` 生成，端点方向按计算接入到监测点统一。拆分子端口应使用可区分的端口标识。用带时区的 `valid_from`、`valid_to` 标识布线有效期，开区间上界为空。保留原始 LLDP、布线或管理面引用。

把当前库存路径写入历史绑定采集配置的 `fabric_links_file` 或放入离线快照的 `fabric_links`。换卡、换线、端口拆分、LLDP 邻接过期或重调度时保存新的有效期快照，旧告警继续查旧绑定。盘点端口时用两端资产与面板口核对，同名交换机或端口在采集前统一到稳定资产 ID。记录方向无法确认、双端信息冲突和清单缺失的情况。

通信路径验收还需要同轮次、同组、同序列的 collective 记录。为已有实测的路由填 `verified_paths`、`path_evidence_ref` 和 `path_links`。其中 `path_links` 是「路径名 → rank → 按顺序排列的链路 ID」映射，覆盖受影响通信组。证据引用应可回到同窗流遥测、确切路由或可定位的通信追踪。工具逐 rank 和事故有效期内的连线链核对。只有物理邻接、成员、路由候选，或两侧链条对不上时，报告保留通信异常和可核对的邻接，路径归因为未知。

交付前抽查一条 RoCE 和一条灵衢链路的两端，从异常 rank 下钻到证据端口，核对指标、日志、`link_id` 和原始记录。再验一次换线或重调度、交换机同名面板口、缺链和无实际通信路径四类负例。记录实际故障链路和诊断定位是否一致。

## 无设备告警时的全作业拖尾筛查

生产采集与客户签收见[第 11 节](#11-昇腾-a3-逐-rank-计时接入与验收)。

| 关联字段 | 现场来源 | 验收检查 |
| --- | --- | --- |
| `cluster_id`、`namespace`、`run_id`、`attempt_id` | 集群标识、训练作业及运行控制器 | Prometheus 与 ES 使用同一套值。重启换轮次后查询旧 Step 仍只命中旧轮次。 |
| `rank`、`role`、`group_id` | 训练启动时使用的 rank 分配与实际并行策略配置或通信组初始化记录 | 从运行时配置导出每个可比组的成员，核对 `expected_ranks`。同一配置版本内固定同步点、角色和组口径。 |
| 同步前耗时和 Step 时间锚点 | 训练框架计时点与 Step 结束事件 | 固定同步点，单独记录等待。以同一原始毫秒时间戳发布 Step 元数据与 rank 样本，回查抽样 rank。 |
| 事故时设备绑定 | Kubernetes Pod UID 和节点、设备分配、RankTable 与资产盘点 | 用目标 Step 时间查候选所在节点和 NPU。重调度后复查原事故时的映射。 |

先选取同配置、同 tokens 的健康窗口验证覆盖率和耗时波动，再用已知拖尾与纯等待样本校准。记录候选是否落在实际拖尾 rank、只等待的 rank 是否入选、缺样时是否保留未知，以及两端查询耗时。训练侧需要现场确认计时点和并行组的导出方式。A3 设备采集指标用于候选旁证。

字段和查询规则见 [全作业慢 Step 筛查](../../modules/fault_isolation/docs/README.md#无设备告警的全作业慢-step-筛查)。

## 9. 现场开工顺序

现场已知有 Prometheus、Elasticsearch 和映射到本机的 Profiling 共享目录。网络监控平台、技术接口和覆盖范围在首次会上确认。选同一试点集群、命名空间和作业作为联调对象。请训练负责人提前标记一个健康窗口、一个已知慢步窗口和一个重启或重调度后的窗口，每个窗口保存确切的 Step、时区和截止时间。

| 步骤 | 客户侧确认与现场操作 | 完成证据 |
| --- | --- | --- |
| 连通性和授权 | 从实际工具容器核对 DNS、路由、代理、TLS 证书与 CA、认证有效期以及索引／命名空间权限。确认离线机的 Python、镜像架构、时钟同步和磁盘空间。若监控必须用认证，提供经批准的只读查询代理供工具访问。 | 留存脱敏地址、HTTP 状态和查询耗时；分别记录部署机和工具执行环境的结果。 |
| Prometheus | 确认最终查询入口是本地 Prometheus、联邦还是远程 PromQL 服务。核对保留期、抓取周期、重复标签、降采样、时间戳保留和限流。先运行定向查询，再核对整个作业的覆盖。 | 提供同一窗口的原始矩阵样本，标明秒、比例、Hz、摄氏度等单位和 counter/gauge 类型。 |
| Elasticsearch | 核对授权索引／别名、滚动与保留策略、`@timestamp` 日期映射、`.keyword` 精确匹配、数字 `rank`、延迟与明细时效。原始日志保留原文引用，解析失败样本单独统计。 | 针对同一身份和截止时间的结构化命中、原文引用和迟到抽测。 |
| 历史拓扑 | 导出真实 RankTable、实际 Pod 和设备分配。核对同节点多卡、容器索引与物理设备 ID、重复卡号、节点 UID、历史有效期。对更换设备后的旧时间窗复跑检查。 | 所有预期 rank 在目标时刻各命中一份有效绑定。抽查候选和对照 rank 的实体。 |
| 共享 Profiling | 确认宿主挂载点和容器挂载点、文件 UID/GID、执行身份读取权限、软链接策略以及挂载重连行为。核对正常和慢步两个已完整发布的批次。 | 两次只读读取结果一致；覆盖目标 rank；确认本地写入的摘要目录与客户共享目录是独立挂载。 |
| 回调与回归 | 手工用同一输入调用规则诊断工具，然后联调告警触发、重复投递和恢复。复查从告警时间查询原轮次，服务重启后调查可恢复。 | 保存脚本 JSON、调查 ID、人工参考结论和异常差异。没有大模型也能签收这一项。 |

### 9.1 Prometheus 与 Elasticsearch 的对齐

- Step 耗时默认使用 `sre_training_step_duration_seconds`，单位秒。必须能从 Prometheus 查询到原始样本时刻。若客户端只使用抓取时刻、同一抓取周期包含多个 Step 或远端降采样，应补采集适配来保留真实 Step 锚点。脚本使用原始 range vector 校验毫秒级关联。
- 按 `cluster_id + namespace + run_id + attempt_id + source` 查询。现场 `source=customer_observed`。ES 使用这些字段的 `.keyword`，以及 `step_id.keyword`、`kind.keyword`。每个 Step 只能有一条 `kind=step` 主事件，包含 `completed`、`baseline`、`stage`、`config`、`tokens` 和目标 Step 的 `expected_ranks`。`duration_ms` 有值时，与 Prometheus 秒值换算后的差应在 0.001 ms 容差内。
- 所列 Step 和阶段事件使用完成时刻作为关联锚点；原始日志内的事件发生和入库时间另存。跨 rank 的 ready 时间比较需记录同步依据和误差，时间锚点一致只证明能关联。晚到日志先用原截止时间复核是否漏报，再记录补证时刻。
- 步骤号重复时按 attempt 隔离。训练配置、tokens、阶段不一致的 Step 不能混进健康对照。基本规则至少需要五个同口径健康 Step；确认持续异常还要三个连续慢 Step。正常和慢步各跑一份配置。把 `expected_step_status` 分别设为 `normal` 与 `confirmed`。

### 9.2 网络平台暂未确定

先向网络团队确认平台、访问方式、导出周期、保留期、只读权限、RoCE 和灵衢的覆盖程度，并取得同事故窗的端口样本和双端库存。

| 可用输出 | 联调路径 | 可验收范围 |
| --- | --- | --- |
| 已进入 Prometheus | 标准化 `cluster_id`、`switch_uid`、`port`；保留原始计数器、光功率、方向和原始采样时间。脚本用事故时绑定的精确标签查询。 | 端口时序可达及与历史资产连接。 |
| 已进入 Elasticsearch | 解析成 `kind=a3_resource_event`，填 `source`、`cluster_id`、`switch_uid`、`port`、发生时间、原文引用，保留告警代码和级别。用一个已知该端口有事件的窗口验收。 | 端口事件可达及与历史资产连接。 |
| 仅有厂商 API、SNMP、Syslog 或文件导出 | 先取得脱敏样本并核对资产字典、端口拆分、方向、计数器清零和时间，再转换到上述任一标准入口。 | 有库存时可验收物理邻接。指标和日志接入保持待完成，通信路径仍需同次 collective 证据。 |

Prometheus 的网络探针建议使用最终交给诊断引擎的 `sre_a3_switch_interface_rx_discards_total` 或 `sre_a3_switch_optical_rx_power_dbm`。若探针使用客户原始指标名，成功只证明该原始数据源可查。计数器的增量、复位、端口方向和单位还要和设备侧人工对照。网络适配未完成时保留 `network: null`。严格验收会明确返回待补证。

### 9.3 Profiling 共享目录交付

客户先在临时目录完成采集，结束写入并关闭或 checkpoint SQLite，再整体发布批次。共享目录映射为宿主机路径，部署时用该宿主路径配置 `SRE_ADMIN_CAPTURE_DIRECTORY`，管理容器以只读方式挂到 `/captures`。在部署机用 `findmnt -T /实际挂载路径` 核对真实挂载和来源，防止网络文件系统断开后回落到同名空目录。再以实际运行用户验证读权限。摘要写入本地 `input/profiles`。批次目录示例如下。

```text
sample-batch/
  profile-batch.json
  capture/rank-0/ascend_pytorch_profiler_0.db
  capture/rank-1/ascend_pytorch_profiler_1.db
```

`profile-batch.json` 填写与验收配置完全相同的五字段 `identity`，另有 `"capture_dir": "capture"`、`"expected_ranks": [0, 1]` 和客户可回查的 `trace_ref`。目录名仅供组织，真正的 rank 以数据库 `RANK_DEVICE_MAP` 为准。数据库必须能读取 `STEP_TIME`、`RANK_DEVICE_MAP`、`COMMUNICATION_OP` 和 `STRING_IDS`；同目录可提供用于摘要的 `analysis.db`。其他 Profiling 导出格式应先用正常样本适配再验收。检查脚本使用正式导入器的只读准备步骤，拒绝符号链接、不合法路径和未清空的 WAL／回滚日志，不写入注册表。

试点可按明确的对照 rank 或完整通信组收集，脚本核验配置、批次清单、实际数据库的覆盖完全一致，并核验这些 rank 属于目标 Step。覆盖通过后仍需人工核对该集合是否覆盖了要归因的通信组、Profiling 工具版本和跨机时钟依据。原始 Profile 的时间戳可能是进程或设备相对时钟，不能直接和 ES 墙钟做差。

## 10. 无大模型的自动验收

在仓库或离线交付包根目录运行 Python 3.11+。复制并填写 [验收配置示例](../a3-integration.example.json)，使用与部署工具一致的查询入口、索引、资源前缀和命名空间。脚本使用标准库，无需联网安装依赖。部署后如需检查容器内的真实访问，可从 Compose 网络点测相同端点，并在配置中填 `tools_url` 调用真实诊断工具。工具令牌通过 `SRE_TOOLS_TOKEN` 环境变量注入。监控 URL 不填写用户名、密码或签名参数。若客户服务只允许专用认证，在客户批准的入口完成认证转换，并让脚本和工具使用同一路径。

```bash
cp deploy/a3-integration.example.json a3-acceptance.json
python3 -m deploy.check_a3_integration a3-acceptance.json --output a3-acceptance-result.json
```

若工具端口只在 Compose 私网，且验收机无法直接访问，使用已部署的同一 Compose 项目启动一次性检查容器。从解包根目录执行以下命令，将配置中的 `profile.mount_root` 设为 `/profile-share`、`tools_url` 设为 `http://tools:8086`，并把 `实际共享挂载点` 换成宿主机绝对路径。相对的 `topology_root` 和 `profile.registry_root` 以 `/acceptance` 为基准。脚本输出可从标准输出留存。

```bash
docker compose run --rm --no-deps \
  -v "$PWD:/acceptance:ro" -v "/实际共享挂载点:/profile-share:ro" \
  --workdir /acceptance --entrypoint python tools \
  -m deploy.check_a3_integration a3-acceptance.json > a3-acceptance-result.json
```

| 返回码 | 判定 |
| --- | --- |
| 0 | 所有必查项通过。报告列出实际检查的范围。 |
| 1 | 至少一项已配置检查失败。查 JSON 中该项的原因，再用同一冻结窗口复验。 |
| 2 | 已执行的检查通过，仍有必查项待补证。 |

`network` 可配置为 `{"mode":"prometheus","rank":0,"metric":"sre_a3_switch_interface_rx_discards_total","max_age_seconds":15}`，或 `{"mode":"elasticsearch","rank":0,"device_index":"sre-a3-device-evidence-v1"}`。选择的 rank 必须有事故时的已核验设备、端口及物理链路。默认网络和真实工具都是必查项。首轮仅验收训练主链路时，可以显式设 `require_network: false`，并将网络项签为待补证。工具暂未部署时也可临时设 `require_tools: false`。未启用逐 rank 计时的接入可设 `check_rank_progress: false`，报告仍保留该项状态。

如需验收 NPU、主机、存储或原生日志，可在 `resource_probes` 登记多个具名探针。每个已配置探针都会成为必查项。以下示例中的字段来自事故时的历史绑定；同类设备的多种字段可以逐个添加。节点日志探针应使用已知该卡确实有事件的事故窗口。未登记的资源类别不会因其他检查通过而获得验收结论。

```json
{
  "npu_frequency": {
    "rank": 0,
    "metric": "npu_chip_info_aicore_current_freq",
    "binding_labels": {"node_uid": "node_uid", "vdie_id": "exporter_vdie_id"}
  },
  "storage_reads": {
    "rank": 0,
    "metric": "node_disk_reads_completed_total",
    "binding_labels": {"node_uid": "node_uid", "device": "storage_device"}
  },
  "device_event": {"rank": 0, "device_index": "sre-a3-device-evidence-v1"}
}
```

原生指标默认只含资产作用域。如果是带五字段作业标签的归一化指标，可加 `"include_job_scope": true`。对探针可配置采样时效 `max_age_seconds`，设备日志使用引擎固定的 15 秒窗口。探针只验证采样存在和标签确切命中，计数器复位与单位量纲仍按第 2 节核对。

对具体用例可设置 `expected_diagnosis_status`，例如 `candidates` 或 `insufficient_evidence`。需要覆盖阶段或集合通信的用例可设置 `required_step_evidence` 为 `["rank_phases", "collectives"]`。要验收经过核实的通信实际路径，可在相应用例设 `require_verified_collective_path: true`。硬件或网络旁证不足时，用真实工具报告复查相应的归因边界。脚本对给定样本检查结构、关联与覆盖；还需人工确认数据单位定义、源系统时钟偏差、历史链路真实性和抽样范围。告警回调、生产性能开销和连续采集留存须按第 5、7 节实测。

| 常见结果 | 先核查 |
| --- | --- |
| HTTP 401／403 | 查询身份和索引范围、代理身份透传、容器与宿主机是否使用同一入口。 |
| HTTP 404 或空结果 | API 路径、索引别名、`.keyword` 字段、运行轮次和窗口是否已超出保留期。 |
| Prometheus 有值，Step 无法关联 | 是否使用原始完成时间、单位是否正确、时区或毫秒舍入、日志入库延迟。 |
| rank 样本多但覆盖不足 | 组成员和角色标签是否一致、是否有双副本时序、健康样本少于五次、个别 cohort 样本低于 90%。 |
| 拓扑未命中 | 确认查询用事故时间，检查 RankTable、Pod UID、物理设备绑定和有效期重叠。 |
| Profile 读不到或少 rank | 检查挂载是否指向正确存储、权限、是否仍在写入、版本与表结构、Step 和 rank 清单。 |
| 网络尚未核验 | 记录平台负责人和开放接口日期，同时保存一条可实测的双端链路作为首个验收样本。 |

## 11. 昇腾 A3 逐 rank 计时接入与验收

首选客户已运行的低开销计时。Xing4.1 的公开资料证明项目曾分析 MindSpore／HyperParallel 的执行时间线，未公开生产作业逐 rank 的原始就绪事件或启用开关。现场先核对已有事件和字段语义，再决定是否补采。全量 Profiling 留作按需的专项精度对照。 [Xing 4 技术报告 §3](https://arxiv.org/html/2611.22115v2#S3)

| 采集优先级 | 现场确认与用途 |
| --- | --- |
| 1. 现有 Trainer／HyperParallel 结构化计时 | 先找现有逐 rank 的 Step 起点与实际设备输入就绪点。若同一时钟域且计时语义正确，可送入现有固定同步点筛查。优先核对实际执行计划中已有的跨超节点梯度归约；选定事件需在同角色和同通信组内可配对。 |
| 2. 已部署 TaskD 的动态轻量打点 | 先核对版本和训练模式。MindCluster 7.2.RC1 的旧版 TaskD 接入文档列出 MindFormers 提供 Step 打点、MindSpore 提供 Communication、SaveCheckpoint 和 DataLoader 打点。该表的 FP 项仅列 PyTorch 单算子。7.3.0 ClusterD 文档列出动态开关及按任务管理的 data-trace ConfigMap。开关存在不代表作业实际产生每项记录。先取同作业同窗的两份 rank 样本验证输出，再扩展到完整通信组。 |
| 3. msMonitor／msPTI 限时取证 | 官方 msMonitor 格式包含 Host 或 Device Marker 的时间范围、设备流上的 Kernel／Communication 起止、通信域和数据量，以及与 API 关联的 Correlation ID。这些字段可补充设备执行和跨流分析。Correlation ID 先用于进程内 API 与设备事件关联，跨 rank 配对仍需作业上下文、组成员和操作身份。通信算子的执行区间可能包括等待或调度，不能直接作为线路传输时长。 |
| 4. 补少量框架计时点 | 若以上来源只有整步耗时、主机提交或通信完成，先保留这些字段的原意。与训练维护方在既有执行流上增加选定输入就绪点的观测。使用同一计时域的两端打点，有限缓冲，事件完成后再读取，异步写出。验收是否阻塞训练或改变流依赖，避免新增每步全设备同步。 |

[MindCluster 7.2.RC1 旧 TaskD 打点、落盘与限制](https://www.hiascend.com/document/detail/zh/mindcluster/72rc1/clustersched/dlug/dl_resume_112.html) · [MindCluster 7.3.0 ClusterD 轻量采集接口](https://www.hiascend.com/document/detail/zh/mindcluster/730/clustersched/dlug/dlug_api_105.html) · [msMonitor 导出字段](https://github.com/Ascend/msmonitor/blob/master/docs/zh/advanced_features/monitor_feature.md) · [MindSpore Ascend 设备事件](https://www.mindspore.cn/docs/en/r2.5.0/api_python/runtime/mindspore.runtime.Event.html)

### 现场接入步骤

1. 从试点作业容器和任务清单登记 MindSpore、MindFormers、HyperParallel、CANN Toolkit/Kernels、HCCL、MindCluster 与 TaskD 实际版本。记录 PyNative 或 Graph、数据下沉方式、任务 UID、训练轮次和并行策略。向训练维护方确认已有 Step、输入就绪、主机提交、通信完成和消费流等待边界，先索取同一窗口中两个 rank 的健康与异常原始样本。Graph 下沉窗口若只有区间平均，登记为区间。
2. 需要启用 TaskD 时按实际版本的官方文档操作。旧版 7.2.RC1 文档分支示例要求容器预加载对应库、分布式初始化后在训练进程启动 TaskD Worker、配置开关与数据目录挂载。因此只有在作业已正确装载和初始化时才能动态启停，首次接入可能需要安排下一次作业启动。兼容分支先只开启 Step 等联动组，CommunicationOperator 保持关闭。对已批准的短窗口可再开通信，确认数据齐备后关闭。旧版文档提示通信打点可能造成训练性能下降，且动态轻量打点与 MindStudio 全量打点不可同开。以现场版本匹配安装路径、启动签名和开关组合。官方样例按 rank 落盘到容器的 `/user/cluster-info/profiling/<MINDX_TASK_ID>/<rank>`，按时间轮转和老化。跟进实际宿主机或卷挂载和文件老化，采集端只读检查并识别轮转及行追加。 [TaskD 7.2.RC1](https://www.hiascend.com/document/detail/zh/mindcluster/72rc1/clustersched/dlug/dl_resume_112.html) · [ClusterD 7.3.0 gRPC](https://www.hiascend.com/document/detail/zh/mindcluster/730/clustersched/dlug/dlug_api_105.html)
3. 将每条原始记录关联到 cluster、namespace、run、attempt、step、global rank、role、group 和组世代，核对 Pod UID、节点与物理 NPU 的当期绑定。为通信增加操作类型、可跨成员核实的序号、数据量与数据类型。保留源事件文件与偏移或原始记录 ID、事件的起止边界、主机或设备时钟域、单位及对时误差。当前引擎的 Prometheus 时序以秒存储，以统一原始毫秒锚点对齐 Elasticsearch 对应 Step 事件，锚点与事件本身的开始／结束时间分别保留。宽度有限的设备时钟或设备开机相对时间不可当作跨 rank 墙钟。 [SREAgent 筛查数据契约](../../modules/fault_isolation/docs/README.md#无设备告警的全作业慢-step-筛查)
4. 只有同一 Step 起点与固定同步点前的事件满足语义，才填入 `sre_rank_progress_seconds`。TaskD 的 Step、DataLoader 和通信区间分别作为步耗时与阶段旁证。仅有主机提交可保留为主机侧晚提交线索，只支持主机侧分析。设备输入就绪和消费流等待各需独立证据。缺失、部分采样、时钟误差超限及身份冲突显式标记。启用跨 rank 比较前导出 expected_ranks 和 rank_layout，保留精确的同组成员与角色。 [SREAgent 筛查数据契约](../../modules/fault_isolation/docs/README.md#无设备告警的全作业慢-step-筛查)

### 采集字段如何进入诊断

| 源信号 | 写入 SREAgent | 口径 |
| --- | --- | --- |
| Trainer 的作业 Step 完成事件与耗时 | Prometheus 的 `sre_training_step_duration_seconds` 和 ES 的 `kind=step` | 保持同一个 Step 锚点，事件记录训练阶段、工作量、配置、预期 rank 和角色／组成员。TaskD 逐 rank 整步时间可另存旁证。 |
| 已验证的 rank 同步前计时 | `sre_rank_progress_seconds` | 秒值，同一并行角色下固定同步点，使用作业 Step 完成锚点标记每步的原始样本。五个作业作用域标签加 `rank`、`role`、`group_id`。可用批量、保留时间戳的上报方式，确保较快的 Step 都被保留。 |
| 已验证的等待、取数和计算阶段 | 已实际测到的等待可写 `sre_rank_sync_wait_seconds`。阶段明细写 ES 的 `rank_phase_detail` | 字段定义记录主机或设备侧、起止边界和原始引用。主机调用阻塞只按该边界解释。只拿到粗粒度计时则保留粗粒度。 |
| HCCL 算子活动 | 保留原始活动作为旁证。满足同次通信的匹配和校验条件后写 ES 的 `collective` | 至少核验组成员、组世代、操作身份、消息量与时钟。msPTI 本地关联 ID 帮助连接本进程 API 和设备活动。跨 rank 操作匹配依赖训练侧身份或已验明的适配规则。 |
| 事故时 rank 资产绑定 | 历史拓扑注册表 | 优先从进程组、训练 rank 分配、K8s／设备插件查到 Pod UID、节点和物理 NPU。按生效区间保留重启或换卡前后的记录。需要查网络时再连接端口和网络库存。 |

[msPTI Communication 活动字段](https://mindstudio-docs-2610.readthedocs.io/zh-cn/latest/mspti/docs/zh/api_reference/c_api/context/msptiActivityCommunication/) · [msMonitor 在线采集与落盘](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/user_guide/npumonitor_instruct.md)

### 同组、同一步、同一段工作的时间证据清单

逐项查阅 [昇腾 A3 逐 rank 计时指标与采集字典](A3-rank-timing.md)，包含官方字段、补点位置、计算条件及采集命令。

这张表描述完整取证范围。生产常态先保留 Step、工作量、取数和关键阶段边界。对所有适用的并行路径建立可取证能力，再按异常窗口采集关键通信和依赖明细。采集时覆盖目标组的成员和同一批 Step。没有观察到的字段保留为空，同时写明原因。

| 证据 | 最少保留哪些边界 | 昇腾 A3 获取路径与判读 |
| --- | --- | --- |
| Step 与工作量 | 本 rank 的 Step 开始、完成、微批或累积编号，以及 tokens、序列长度、阶段和并行角色。MoE 另留参与对比的专家负载，有条件时记录数据倾斜。 | Trainer 的 Step 事件、任务配置和已有训练日志。TaskD 可复用 MindFormers 的 Step 标记。Graph + Sink 若只记录区间，按区间解释。用于判断各成员是否做了同等工作。 |
| 输入供给与搬运 | 训练线程请求 batch、batch 可用。若怀疑拷贝，再取 H2D 的提交与实际完成。 | 先复用 TaskD 的 DataLoader 或 MindData／Trainer 的取数计时。只有确认起止语义后才判为训练线程阻塞。按需采集 H2D 活动或用已验证的设备标记确认完成。 |
| 主机调度及提交 | 操作变得可提交、主机提交、设备实际开工。无法直接观察的边界分别标记。 | Trainer／HyperParallel 标记与 msMonitor API、设备活动按进程内关联 ID 配对。主机提交到设备开工的间隔可能混有依赖等待，需前序事件才能进一步分解。 |
| 前向、反向、重计算、优化器 | 被比较阶段的设备起止、执行流和依赖输入的完成点。按实际执行计划保留层、微批和参数组等必要标识。 | 先利用已有设备标记，缺关键边界时用框架设备事件。疑难窗口可取 msMonitor Kernel 活动。阶段的墙钟区间可包含前序等待，区分 NPU 实际执行及空档。 |
| 通信输入就绪与执行 | 对每次目标操作保留本 rank 输入就绪、主机提交、设备通信开始与完成、完整参与方。可观测时另留等待、传输或通知事件。 | 输入就绪优先用框架现有设备事件，缺失时在输入生产完成处补点。通信执行区间从 TaskD／msMonitor 或 msPTI 核对。用同组同次操作对比，整段通信时长只按其原语义解释。 |
| 结果消费与被动等待 | 后续工作到达依赖点的时刻、依赖解除或首个消费操作开工的时刻，以及它等的是哪一个结果。记录生产流、消费流和显式依赖。 | 查 HyperParallel 已有事件、wait 或 stream 依赖。仅有 Python wait 调用时长时，保留为主机侧信息。确认哪个依赖阻塞后续执行，才能判断等待是否延伸到 Step 关键路径。 |
| 保存和其他条件分支 | checkpoint、评估、编译、重试、故障恢复和计划内屏障起止。 | Trainer 事件、TaskD SaveCheckpoint、调度及日志。对受这些操作影响的窗口按阶段比较，历史轮次单独保留。 |

通信覆盖按现场实际执行计划列举。Xing4.1 的第一批应核对超节点内参数 AllGather、梯度 ReduceScatter，以及跨超节点梯度 AllReduce。运行配置涉及专家并行、上下文并行、流水线或 Owner-based Muon 时，再分别纳入专家 All-to-All、上下文交换、微批 P2P、优化器参数分片发送与回传等实际存在的操作。带重叠的计算和通信各保留时间区间和依赖，按最长依赖路径判断 Step 影响。 [Xing 4 训练报告 §3.1–3.2](https://arxiv.org/html/2611.22115v2#S3) · [msMonitor 事件字段](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/advanced_features/monitor_feature.md)

最低关联键为 `cluster / namespace / run / attempt / step / global_rank`。另保留角色、通信组及世代、操作类型与序号、消息量与 dtype，以及适用的层、微批或梯度桶。对点对点通信还需记录对端与方向。本地关联 ID 只用于进程内连接主机和设备活动。跨进程的同次操作由稳定的组和操作身份连接。每条记录保留时钟域、对时误差、观测边界和原始引用。时间差只有超出误差范围时才用来判断跨 rank 的先后。

判读时先用可比工作量和本 rank 健康基线找到偏离，再看等待路径。若某 rank 设备就绪晚，应向前查是自己的取数或计算晚，还是上游通信结果到得晚。若本 rank 正常就绪，且依赖证据显示它等的是晚到同伴，可判为被动等待。若成员就绪相近、传输区间仍异常，再沿同次通信查通信执行和网络。只有整步或通信总耗时、组内缺样、错配操作或时钟不可比时，报告保留无法区分。

### 验收签字

| 用例 | 保存的证据与签字条件 |
| --- | --- |
| 同工作量健康窗口 | 至少五个可比健康 Step。校验 Step 编号与锚点、组成员完整性、字段单位、计时边界、Host/Device 标注及无重复冲突。记录当前筛查门槛：每组每步至少八个可比样本且覆盖至少 90%，全作业至少 90% 的 rank 能在两步或以上比较。小组及缺样场景按实际覆盖降级。 |
| 已知单 rank 变慢与纯等待 | 在已经批准的测试作业或已有轨迹中复核同一轮次、同两步以上的事件、候选物理 NPU 和等待对照。单 rank 反复晚到满足阈值时进入候选，纯等待不会因等待时长入选。分别验主机晚提交和设备侧输入晚就绪的证据等级。 |
| 整组变慢、通信变慢与缺样 | 用相同数据量、同操作的组内时间及健康样本对照。整组等量慢或工作量变化保留为共同原因线索。通信判断回查完整成员时序及传输基线。仅有通信调用耗时、端口异常或跨卡时钟误差过大时保留证据不足。 |
| 低开销与回退 | 同训练配置做采集开关 A/B，至少记录吞吐、Step P95/P99、采集事件量、丢样、磁盘与写入负担，以及告警到候选时延。由客户确认现场预算和开关恢复行为。区分常态轻量指标与短窗口通信采样的开销。 |

客户签收记录应写明可用版本和模式、计时边界、覆盖率、数据源、启停条件与已核实的诊断结论。真实 A3 采集结果用于确认生产等级，现有合成盲测用于回归。

仅验收低开销主链路时，在第 10 节的配置中设 `"require_profile": false`，并设 `"profile": null`。只验同步前筛查时可将尚未接入的端口探针列为后续专项，设 `"require_network": false`。保留 `"check_rank_progress": true`。对已有人工参考的窗口设置 `expected_rank_candidates`，值为预期 rank 列表，确认复核过的无候选窗口可填写空数组。脚本输出筛查状态、可比覆盖和候选，名单不符则验收失败。开销和计时语义仍需现场签字确认。

[实时 A3 模拟与回放含义](../../modules/simulation/docs/a3-environment.md#可视化核对拖尾筛查)
