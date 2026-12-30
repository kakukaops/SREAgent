# MindCluster Ops Agent 选型

**建议保留现有夜莺助手作为交互和跨源调查入口，将 MindCluster v26.2.0 的 Ascend ClusterOps Agent 作为故障作业的专用诊断后端。** 官方组件可以接管按作业定位节点、分发日志采集、清洗、归并和执行 FaultDiag 的工作，减少节点采集链路的重复开发。现有夜莺 Demo 已验证自然语言入口及工具调用，FaultDiag 回执是模拟数据。告警触发、定时巡检、真实训练 CRD 和 910C 诊断仍需落地。若交付范围只要求 SRE 输入失败作业名并取得诊断报告，官方插件可以单独作为交付候选。[官方版本说明](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/release_notes.md) · [官方组件源码与说明](https://github.com/Ascend/mind-cluster/tree/v26.2.0/component/ascend-clusterops-agent) · [本地 Demo](../../../README.md)

## 两者解决的运维问题

ClusterOps Agent 的 Agent Core 运行于管理节点，Node Collector 作为 DaemonSet 运行于计算节点。Core 按作业关系并发派发采集任务，Collector 按采集契约访问宿主或共享盘日志，执行 `ascend-fd parse` 并汇报，Core 归并后执行 `ascend-fd diag`。默认采集模板覆盖 CANN、MindCluster 组件、主机和设备日志，训练业务日志需按现场布局验证。上线诊断 HTTP 路径直接执行上述流程，LLM 可选，用于对确定性结果生成摘要。源码中的 ReAct 路径只注册诊断工具，公开诊断接口直接调用诊断流程。[组件说明](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/README.md) · [采集契约](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/04_usage/14_clusterops_agent/02_configuring_log_collection.md) · [Core 路由](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/main.py)

| 场景 | ClusterOps Agent 单独使用 | 现有夜莺助手 | 联合方案 |
| --- | --- | --- | --- |
| 用户只描述现象 | 从具体作业名和命名空间启动。可选模型生成诊断摘要 | 自然语言和工具桥已有本地验证 | 夜莺识别候选作业、时间窗，按证据触发诊断 |
| 训练中断 | 官方提供任务级日志收集和 FaultDiag。现场验证作业类型和日志覆盖 | 原生 Jobs、Pods、Events 查询与模拟 FaultDiag | 用 K8s、Prometheus 和 ES 建时间线，用 FaultDiag 补昇腾节点证据 |
| 运行中慢 Step | 运行中任务、按时间窗及性能诊断覆盖待实测 | 可扩展跨源调查，实际训练遥测尚待验证 | 先比较同配置同阶段的 Step 基线，再查慢 rank、HCCL、NPU 和 I/O，按可用诊断模式补证 |
| Loss 异常 | 可提供同期基础设施及运行时线索 | 需接入 Step、Loss、学习率、梯度或溢出以及训练配置等信号 | 夜莺汇总训练与基础设施证据，标明可归因范围和数据缺口 |
| 夜莺告警与定时巡检 | v26.2.0 公开接口的覆盖范围为作业诊断 | 产品已有告警入口，项目联动和巡检仍待开发 | 复用夜莺告警及调度链路，确定性检查先判状态，再对异常作业触发调查 |
| 已删除 Pod 与历史轮次 | 缓存 Pod 关系与日志路径，旧作业诊断取决于关系及日志保留 | 当前工具桥可保留调查上下文，历史映射待开发 | 夜莺保留故障时点作业、Pod、节点、rank 和 NPU 映射，校验厂商报告覆盖 |

矩阵中的产品能力来自锁定版本文档及本地代码，联合列是设计方案。相较此前评估的 HolmesGPT，现有夜莺已具备交互和工具适配基础，客户也已有夜莺告警系统，本轮建议基于实际剩余工作量沿用夜莺。若现有助手在现场验证中无法稳定完成跨源调查与可回查报告，再以同一批用例复评 HolmesGPT。ClusterOps Agent 可以充当通用调查引擎之后的昇腾诊断工具。[诊断 API](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/06_api/20_clusterops_agent.md) · [既有夜莺工具桥](../../../modules/assistant/src/nightingale/sre_tool_source.go) · [本地工具实现](../../../modules/assistant/src/tools.py) · [此前开源选型](%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E9%80%89%E5%9E%8B.md)

## 工具桥复用官方诊断入口

保留现有 `start_faultdiag` 和 `get_faultdiag_result` 工具合同，由接入服务异步受理长任务。现场联调可用官方 `kubectl ascend_diag --job JOB -n NS --json` 建立对照。正式部署优先评估受控的集群内 `POST /diag`，端口 9700，入参为 `job`、`namespace`、`refresh`。CLI 经 kubeconfig 和 port-forward 接入。客户端应同时读取 HTTP 状态、业务 `error`、`incomplete_nodes`、`empty_nodes` 和缓存字段，保存原始 JSON 并标明采集覆盖。夜莺模型直接消费确定性报告，首轮联调可关闭厂商附加摘要模型。诊断耗时由异步队列隔离，按现场负载配置超时、限流、去重和审计。[正式 API](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/06_api/20_clusterops_agent.md) · [插件实现](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/kubectl-plugin/kubectl-ascend_diag) · [模型配置](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/04_usage/14_clusterops_agent/04_configuring_llm.md)

接入层用集群、命名空间、Job UID、故障时间与重试轮次关联请求。官方接口按作业名和命名空间取证，无法指定 Job UID、Pod UID、时间窗或轮次。`refresh` 会重跑当前可定位作业的诊断，旧 Pod 仍受关系缓存、日志留存及分发去重影响。夜莺收到报告后应校验报文中的 Pods、采集覆盖、证据时间和缓存状态。只能关联到作业时，把报告标成作业级线索。历史轮次可回退到现有 ES 或归档日志，按当时的 rank 与设备映射筛选，必要时离线运行 `ascend-fd`。默认任务类型为 AscendJob 和 InferServiceSet，Volcano Job 可配置。客户实际 GVK、ownerReference 链及不同 API Group 的同 Kind 隔离须通过实测。[任务 CRD](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/04_usage/14_clusterops_agent/01_configuring_task_crds.md) · [关系缓存](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/relcache.py) · [取证与缓存实现](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/tools.py)

源码审查还发现，HTTP 诊断互斥区分命名空间与作业名，下游 JobTracker 和 gRPC 采集关联使用裸作业名。同一 Core 同时处理不同命名空间的同名作业，存在结果归属需要验证的风险，尚未复现。联调应专门测试同名并发，待隔离得到验证前，可由接入层按每个 Core 的裸作业名串行提交，并在报告入库时校验归属。[Core 诊断流程](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/tools.py) · [Core 组件源码](https://github.com/Ascend/mind-cluster/tree/v26.2.0/component/ascend-clusterops-agent/agent-core)

## 部署权限和许可证按实际产物核查

厂商默认 Collector 以 root、privileged 运行，并挂载宿主日志与昇腾工具目录。Agent Core 默认拥有集群范围 Pod 读取和监听、节点读取、指定命名空间快照配置管理权限，清单也为可选模型配置授予 Secret 访问。夜莺查询身份、诊断提交身份和部署管理身份应分别授权。诊断 API 只允许受控接入服务访问，由该服务校验租户、命名空间和作业，限制日志暴露范围。若现场不允许特权 Collector，可沿现有日志归档走离线 FaultDiag。交付前按节点 CPU 架构、K8s、MindCluster、CANN/HDK、共享盘以及节点安全策略核对实际镜像兼容性。[Core 清单](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/build/agent-core.yaml) · [Collector 清单](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/build/node-collector.yaml) · [AscendHub 镜像说明](https://www.hiascend.com/developer/ascendhub/detail/ascend-clusterops-agent)

| 交付产物 | 已核实范围 | 商用交付核查 |
| --- | --- | --- |
| v26.2.0 源码 | 锁定标签提交为 `6cb6683c8b73d1c26341bb81a2c1cefe12a855ca`，仓库许可证为 Apache-2.0 | 源码构建保留许可证及适用声明，逐项核对依赖。[标签](https://github.com/Ascend/mind-cluster/tree/v26.2.0) · [LICENSE](https://github.com/Ascend/mind-cluster/blob/v26.2.0/LICENSE) |
| 厂商镜像和二进制插件 | 官方获取说明区分源码和受《软件许可协议 2.0》约束的二进制下载 | 明确由客户自行获取，或由项目代交付与再分发，并按实际产物协议审查。固定镜像摘要并记录版本和来源。[软件获取说明](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/05_developer_guide/00_installation_deployment/00_manual_installation/00_obtaining_software_packages.md) |
| FaultDiag wheel、镜像系统包及 Python 依赖 | 构建文件引入同架构 FaultDiag 和独立依赖 | 按实际版本和交付形态核实许可、NOTICE 和物料清单。自构建镜像也应核查这些组件。[Dockerfile](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/build/Dockerfile) · [依赖清单](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/requirements.txt) |

## 本地验协议，910C 验取证

| 阶段 | 通过条件 |
| --- | --- |
| CPU kind 或本地回放 | 用锁定版本的请求、响应样本和实际 CRD 样本跑通工具桥。验证正常、超时、缓存、无数据、部分节点失败、LLM 关闭和跨租户拒绝。验证报告回查和旧轮次错配时的降级。这个阶段给出接口与编排证据。 |
| 客户隔离 910C | 跑通实际 Job CRD、节点采集、日志解析和真实 FaultDiag 报告。覆盖在跑与失败任务、Pod 删除、同名重建、不同命名空间同名并发、旧 rank 映射、部分节点不可达及共享日志过期。验证诊断结果与故障时点匹配、日志权限、实际吞吐、排队耗时和磁盘压力。 |
| 历史作业对照 | 从已复盘事件回放训练中断、慢 Step 和 Loss 异常，加入健康、断流与权限拒绝样本。在相同可见数据条件下比较人工、夜莺以及联合方案的首次有效证据耗时，记录根因候选命中率、证据可回查率、设备/轮次错配数和部分采集占比。 |

本次是公开源码和本地已有产物的选型评估。现场通过权限和产物授权审查，且联合方案能稳定给出与故障时点匹配的诊断证据后，再切换真实后端。若厂商组件只能覆盖当前失败作业，可先将它用于该场景，历史、慢 Step、Loss 与日常巡检继续使用各自的数据路径和验收样本。这样可以按实际覆盖减少工程量，并把诊断准确性落在可复核的报告上。
