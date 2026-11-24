# MindCluster Ops Agent 部署与集成

## 官方组件怎样部署，现场需要什么

### Takeaway

Ascend ClusterOps Agent 是随 MindCluster 26.2.0 发布的任务级故障取证与诊断组件。Agent Core 跑在管理节点，Node Collector 跑在每个 NPU 节点，kubectl 插件跑在调用方机器。纯 CPU 环境可测试协议、适配和回放，默认 Collector 清单需要昇腾驱动与工具路径。

### Cited Findings

- Agent Core 是轻量 Deployment，官方清单示例单副本，标签 `masterselector=dls-master-node`，默认镜像用户 hwMindX/UID 9000，禁提权、只读根目录，挂载日志及工作目录。Node Collector 是 DaemonSet，标签 `workerselector=dls-worker-node`，与 Core 共用 `ascend-clusterops-agent:v26.2.0`。官方镜像描述列出 Linux aarch64 构建示例，标签文档说明基础镜像 Python 3.13-slim。部署需准备主机目录、权限、命名空间和节点标签。 [镜像与部署](https://www.hiascend.com/developer/ascendhub/detail/ascend-clusterops-agent) · [Agent Core 配置](https://github.com/Ascend/mind-cluster/blob/91c0bb29a98e7d5db6126d669c06672b1ffdcb53/component/ascend-clusterops-agent/build/agent-core.yaml) · [Collector 配置](https://github.com/Ascend/mind-cluster/blob/91c0bb29a98e7d5db6126d669c06672b1ffdcb53/component/ascend-clusterops-agent/build/node-collector.yaml) · [镜像标签](https://github.com/Ascend/mind-cluster/blob/master/docker/ascend-clusterops-agent/supported_tags.md)
- Collector 默认 root/privileged，配置为只读根文件系统和只读挂载宿主 `/var/log`、`/usr/local/Ascend`、`/usr/local/dcmi`、`msnpureport`、`dmesg`。工作和组件日志目录可写，共享存储挂载为选配，按 NFS/CSI 实际布局设置。Collector 的 K8s SA 默认对采集契约 ConfigMap 执行 get/list/watch。Core 的 SA 能集群范围 watch Pods、读取节点，并在 `cluster-system` 管理关联快照 ConfigMaps。清单给 Core 配置了 `mindx-dl` Secret list/watch 以支持可选模型的动态配置。 [Collector YAML](https://github.com/Ascend/mind-cluster/blob/91c0bb29a98e7d5db6126d669c06672b1ffdcb53/component/ascend-clusterops-agent/build/node-collector.yaml) · [Core YAML](https://github.com/Ascend/mind-cluster/blob/91c0bb29a98e7d5db6126d669c06672b1ffdcb53/component/ascend-clusterops-agent/build/agent-core.yaml)
- 官方采集契约的四类默认实体是 CANN plog、MindCluster 组件日志、主机 OS 日志和 Device 侧日志。Pod 字面环境变量和 hostPath 挂载对可用于反查 plog，或在 Collector 静态挂载的共享盘上按任务标识、Pod/IP 定位。命令配置要求精确匹配白名单。Pod 删除后共享盘仍需保留对应文件才可复诊。 [采集配置](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/04_usage/14_clusterops_agent/02_configuring_log_collection.md)
- 默认任务 GVK 是 `mindxdl.gitee.com/v1/AscendJob`、`mindcluster.huawei.com/v1/InferServiceSet`。Volcano `batch.volcano.sh/v1alpha1/Job` 是官方举例可配置类型，通过 `agent-core-task-crds` 加入并重启 Core；需要配套核实实际 GVK 及访问权限。 [任务类型](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/04_usage/14_clusterops_agent/01_configuring_task_crds.md)
- 模型是可选总结层。未配置或模型调用失败时仍返回确定性诊断报告。模型配置通过 `mindx-dl/llm-secret` 动态读取 API key、base URL、model；结果可返回 `llm_error`。 [模型配置](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/04_usage/14_clusterops_agent/04_configuring_llm.md)

### Inferences

- 纯 CPU 开发可以运行固定的请求响应契约测试，使用 kind、官方 CRD 样本、模拟 Collector 或回放脱敏日志，单独验证 Core 兼容性。现场再以完整组件和真实 NPU 日志验证检测能力。
- 现有夜莺只读查询账号与现场诊断服务的身份应独立。夜莺做 LLM 汇总时，首轮验证可以使用官方确定性诊断结果，减少二次摘要的断言差异；审核是否需要移除可选的 Secret 权限应做源码/运行验证。

### Gaps

- 官方镜像页给出 aarch64 构建示例，不能据此确认客户当前 x86/NPU 节点与管理节点的镜像分发覆盖或直接运行。需按客户实际 CPU 架构、容器运行时、驱动、安全策略和发布资产核对。
- 源码 YAML 与 API 日志来自版本说明标注为 26.2.0 的官方 GitHub master 快照，未核验正式交付镜像的 digest 和同一源码 commit，也未运行客户硬件验收。

## 夜莺如何调用，如何防止错误关联

### Takeaway

可将官方 Agent Core 接到夜莺的诊断服务后面，复用任务定位、节点日志收集、parse、diag、结构化输出。夜莺负责业务症状解释、跨源调查、历史作业关联与告警。默认缓存和任务名接口使重调度与同名重建必须加入显式校验。

### Cited Findings

- 官方支持 `kubectl ascend_diag --job NAME -n NAMESPACE --json` 完整输出，可 `--refresh` 跳过缓存。插件使用 kubeconfig 鉴权和 `kubectl port-forward`，官方前置说明另要求 socat。Core 提供集群内部同步 HTTP `POST /diag` 端口 9700，输入仅 `job`、`namespace`、`refresh`。HTTP 返回 `pods`、`collected`、`diag_report`、`diag_report_text`、`incomplete_nodes`、`empty_nodes`、`final_text`、`error`、`cached`、`cached_note`、`llm_error`。 gRPC 9710 回传归档，9720 触发 Collector；官方将两个端口定义为内部。 [API](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/06_api/20_clusterops_agent.md) · [前提条件](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/04_usage/14_clusterops_agent/00_before_you_start.md)
- Core 源码 FastAPI handler 对诊断请求调用同步 `tools.diagnose_cached`，源码 handler 未见应用层认证依赖。错误分支返回带 error 的 JSON，调用方应同时核查 HTTP 状态及业务 error。官方插件 HTTP 读等待可到 1200 秒。插件利用 Kubernetes API 权限建立 port-forward；调用侧仍应验证租户可访问的 namespace、目标作业和产物，诊断与采集契约修改、模型 Secret 管理是不同权限。 [Core 路由](https://github.com/Ascend/mind-cluster/blob/91c0bb29a98e7d5db6126d669c06672b1ffdcb53/component/ascend-clusterops-agent/agent-core/main.py) · [插件源码](https://github.com/Ascend/mind-cluster/blob/91c0bb29a98e7d5db6126d669c06672b1ffdcb53/component/ascend-clusterops-agent/kubectl-plugin/kubectl-ascend_diag) · [API](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/06_api/20_clusterops_agent.md)
- Core 关系快照包含 Pod UID、node、host IP、owner UID、删除时间、phase、Pod rank（`ascend/job-rank` 或 `rank` 注解）；还维护日志路径关系。默认删除后保留 7 天，可配置，受容量驱动淘汰；同名 CR 重建时会清理旧 UID 对应关系。诊断请求没有 Job UID、Pod UID、时间窗、重试次数这几个输入。 [API 与缓存说明](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/06_api/20_clusterops_agent.md)
- 近期缓存默认约 10 秒，另有 namespace/job 维度磁盘缓存，成功时持久化，默认体量配额 10GB 按最老优先淘汰。官方说明诊断产物需使用 PVC 才能在 Agent Core 被调度到其他节点时保留，hostPath 只保留同节点重建。K8s 作业被删后仍可在关联记录与日志都存在时诊断。 [缓存 API](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/06_api/20_clusterops_agent.md) · [使用故障诊断](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/04_usage/14_clusterops_agent/03_using_fault_diagnosis.md)

### Inferences

- 建议把 agent-core 的同步请求隔离在现有 `start_faultdiag/get_faultdiag_result` 后，保留本地异步任务 ID。集群内优先受控调用 9700，集群外沿官方插件。记录原始响应、Pod/节点和工作窗口，对照夜莺历史上下文，以 Pod UID、故障时间与日志戳校验结果。避免将“缓存命中”直接视为“本轮故障已诊断”，按结果报告覆盖状态。
- 入口按同名重建、重调度、Pod 已删、日志缺失、部分节点不可达、模型不可用设计验收案例。把 `incomplete_nodes/empty_nodes` 和缓存时间暴露给用户。若官方响应混入其他轮次，标注任务级结果或回退离线按轮次筛选日志运行 `ascend-fd`。只把故障时刻留存的正确 rank 映射当证据。
- 对本地验证，可先用 JSON 样例/假 HTTP 后端实现协议与失败回归，再使用 910C 环境验收日志采集、FaultDiag 产出及认证边界。官方缓存中已包含部分历史映射，可以供辅助，但不足以替代项目所需的历史 rank 与 NPU 映射。

### Gaps

- 已核查公开 API 与代码，未核验现场峰值吞吐、并发、磁盘压力、真实 910C 各节点可采集日志比例和根因准确率。
- 官方 API 文档未提供显式按时间窗或重试轮次请求的字段，不能承诺准确定位历史轮次或慢 Step 根因。
