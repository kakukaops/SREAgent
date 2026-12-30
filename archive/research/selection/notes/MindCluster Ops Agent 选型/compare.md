# 夜莺与 ClusterOps Agent 的能力与选型边界

## 两者分别覆盖哪些需求

### Takeaway

当前夜莺实现已经证明从自然语言现象出发编排多源调查。MindCluster ClusterOps Agent 26.2.0 已提供按故障作业获取集群节点日志、清洗、执行 FaultDiag 与生成报告的专用流程，并维护历史 Pod 关系的基础数据。

### Cited Findings

- 26.2.0 发布说明将 ClusterOps Agent 列为故障诊断新增能力，面向失败的昇腾训练或推理任务，支持模型增强报告。 [官方版本说明](https://gitcode.com/Ascend/mind-cluster/blob/master/docs/zh/release_notes.md)
- 官方镜像说明按任务名触发，Agent Core 根据作业做分布式取证、聚合清洗结果并执行 `ascend-fd diag`，Node Collector 执行 `ascend-fd parse`，LLM 可选且用于已有诊断摘要。公开链路可通过 kubectl 插件触发，并支持完整 JSON 返回。 [官方 AscendHub](https://www.hiascend.com/developer/ascendhub/detail/ascend-clusterops-agent) · [插件安装检查与选项](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/03_installation_guide/03_confirming_status.md)
- Agent Core 维护作业、Pod、节点、Pod UID、Rank 关系，快照按 Pod UID 写分片 ConfigMap，超限先淘汰最早记录。pathmap 保存 hostPath 挂载对、字面 env 和 Pod IP。诊断重复调用可读缓存，`--refresh` 强制刷新。 [官方组件说明](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/01_introduction/01_component_description.md)
- 安装指南样例日志列出 `mindxdl.gitee.com/v1/AscendJob` 和 `mindcluster.huawei.com/v1/InferServiceSet`。这两个种类是文档示例的已声明支持清单，Volcano Job、原生 batch Job 或新增形态需按锁定版本和客户清单验证。 [状态确认](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/03_installation_guide/03_confirming_status.md)
- 夜莺项目已在 CPU kind 中实现 `get_training_context`、`query_k8s`、`start_faultdiag`、`get_faultdiag_result` 的进程间 HTTP 工具桥。当前只读 Kubernetes 功能是原生 Jobs、Pods、Events，FaultDiag 回执为 synthetic。平台可继续复用夜莺 Prometheus/ES 数据源与告警入口。此前真实模型的简短问题用例已有 Markdown 回执。 [本地 README](../../../../../README.md) · [夜莺工具源](../../../../../modules/assistant/src/nightingale/sre_tool_source.go) · [本地工具服务](../../../../../modules/assistant/src/tools.py) · [真实模型短问样例](../../../../../.sre-demo/real-model-short-prompt-result.md)
- 客户项目包含自然语言描述、失败与运行中作业、慢 Step、Loss、恢复、告警联动和持续巡检。告警与巡检是后续开发事项，MindCluster 适配、现网权限与真实诊断尚未验收。 [需求文档](../../../../2026-12-26/system/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E9%9C%80%E6%B1%82%E6%96%87%E6%A1%A3.md) · [技术方案](../../../../2026-12-26/system/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E6%8A%80%E6%9C%AF%E6%96%B9%E6%A1%88.md)

### Inferences

- 夜莺与 ClusterOps Agent 适合分工。夜莺保留对话、跨源事实归并、告警入口和日常巡检产品层。ClusterOps Agent 作为首选的故障作业诊断执行端，替代计划中自研的节点日志采集、分发、清洗、汇总和 FaultDiag 执行。
- 若项目范围收缩为「给定命名空间和失败作业名，运行一次昇腾日志诊断并取报告」，官方 CLI 单独使用即可作为候选。即使已有夜莺成功 Demo，也应按剩余工程量、权限、实测覆盖决策，避免沉没成本主导选型。
- FaultDiag 引擎能处理部分性能劣化线索，是否通过 26.2.0 ClusterOps 入口支持运行中作业、慢 Step 和时间窗仍需要验证。全生命周期诊断、训练语义分析、告警及巡检仍需夜莺层或等量替代能力。

### Gaps

- 公开文档未证实 ClusterOps Agent 原生查询 Prometheus、ES，消费夜莺事件，提供通用自然语言 Agent/MCP、按计划巡检、稳定对外 HTTP 集成契约，或自动修复能力。API 路径存在也不能等同于正式支持的唯一对接方式。
- 未用客户 910C 实跑，未核验实际 Job CRD、支持运行中作业的触发条件、真实可采集日志种类和历史字段覆盖。

## 怎样复用并控制权限与演进风险

### Takeaway

首选在现有夜莺工具服务后封装官方只诊断入口，优先验收 JSON 与作业轮次语义。Agent Core 的历史缓存值得复用，但要验证保留、旧 Pod 删除以及设备/rank 字段。

### Cited Findings

- `kubectl ascend_diag --job <name> -n <namespace> --json` 是官方用户入口，插件复用 kubeconfig，使用 port-forward 连到 Agent Core。公开示例参数以作业名与命名空间为入口，包含 `--refresh` 和独立修改采集契约的 `--collect-manifest`，没有说明 Pod UID、故障时间窗或运行轮次可用作请求过滤参数。 [插件状态确认](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/03_installation_guide/03_confirming_status.md) · [组件说明](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/01_introduction/01_component_description.md)
- Agent Core 部署管理节点（Deployment），Node Collector 在计算节点（DaemonSet），文档建议前者非 root、后者 root 与特权容器。后者读宿主日志和共享盘，并产生清洗结果。厂商镜像组件页面列 K8s 1.17.x–1.34.x，和产品总 release notes 的 1.36 调度/节点支持口径不同。 [准备安装](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/05_developer_guide/00_installation_deployment/00_manual_installation/01_preparing_for_installation.md) · [官方镜像说明](https://www.hiascend.com/developer/ascendhub/detail/ascend-clusterops-agent) · [总体发布说明](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/release_notes.md)
- 官方获取说明区分源码 Apache-2.0 和二进制下载受《软件许可协议 2.0》约束，且列出 Agent Core、Node Collector、Kubectl Plugin 源码路径。镜像可能包含第三方许可不同的系统包、Python 依赖与 FaultDiag 软件包。 [软件包与源码清单](https://gitcode.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/05_developer_guide/00_installation_deployment/00_manual_installation/00_obtaining_software_packages.md) · [官方镜像说明](https://www.hiascend.com/developer/ascendhub/detail/ascend-clusterops-agent)

### Inferences

- 夜莺服务使用参数化后端工具，入参按集群、namespace、Job 名/UID、故障时间窗与 Pod UID 校验授权。执行器只运行固定诊断动作，可在内部维护提交与查询状态、超时、并发、幂等键、报告存储和审计。不要让模型控制采集契约、LLM Secret 或任意 kubectl。port-forward 所需权限与当前只读账户分离。若内部 HTTP 接入能获正式契约与最小权限边界，可替代 CLI 包装进行长期集成。
- 下游能否诊断到正确轮次不能仅凭 Job 名称确认。先验证结果中的身份、时间与涉及节点，再写入夜莺证据；无法限定旧轮次时将结果标注为作业级线索。实际测试同名重建、删 Pod 后查询、旧 RankTable、缓存淘汰和节点部分采集失败。历史数据有缺口时继续保留 Project RankTable/快照适配，已证明同等覆盖时可减少重复建设。
- PoC 出口建议：客户实际作业类型支持；隔离权限通过集群实际角色；JSON 可稳定消费并区分部分成功、失败与缓存；涉及故障轮次和设备可回查；关闭官方附加 LLM 仍有可解析的诊断报告；数据与许可约束可接受。失败时回退至现有日志管道或归档 + 直接调用 `ascend-fd`。
- CPU 本地优先用锁定版本 CLI/响应样本和作业 CRD 场景验证适配器。若要部署官方二进制，用组件说明级别受支持 K8s 或获得厂商确认；真实 CANN/NPU 数据、特权挂载审批和采集性能仍应在客户隔离环境通过。

### Gaps

- Client 侧最小 RBAC、外部触发跨租户身份、是否可安全按 Namespace 限制、真实 JSON schema、缓存 key 与 TTL、重新诊断资源开销、deadline 和部分缺失字段仍需源码与现场联动确认。
- 不能以项目根 Apache-2.0 推导镜像或 FaultDiag wheel 的商用分发权限；需按客户交付物分别做许可证/SBOM 核验。
