# MindCluster 26.2.0 Ops Agent 源码与接口

## 官方组件能做什么，如何接入

### Takeaway
Ascend ClusterOps Agent 是能按具体昇腾训练或推理任务自动收集、清洗、诊断分布式日志的专用后端。它提供正式文档化的 HTTP 与 CLI 接口，模型主要总结确定性故障诊断结果。

### Cited Findings
- 核对官方 GitHub 标签 v26.2.0，提交为 6cb6683c8b73d1c26341bb81a2c1cefe12a855ca，提交时间 2026-10-14 UTC。仓库顶层及 Agent Core 源文件头为 Apache-2.0。发行镜像的 Python、系统组件和 FaultDiag 软件包仍应按实际软件物料复核。 [标签](https://github.com/Ascend/mind-cluster/tree/v26.2.0) · [许可证](https://github.com/Ascend/mind-cluster/blob/v26.2.0/LICENSE) · [镜像发布页](https://www.hiascend.com/developer/ascendhub/detail/ascend-clusterops-agent)
- Agent Core 为管理节点 Deployment，Node Collector 为计算节点 DaemonSet，两者同镜像。CLI 为 kubectl 插件。Agent Core 查询任务关联、并发派发各节点日志采集。Collector 依据采集契约从宿主机或共享盘取日志，执行 ascend-fd parse，gRPC 上报压缩产物，Core 聚合后执行 ascend-fd diag。 [源码 README](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/README.md) · [官方使用指南](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/04_usage/14_clusterops_agent/00_before_you_start.md) · [采集配置](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/04_usage/14_clusterops_agent/02_configuring_log_collection.md)
- 采集契约支持从任务 Pod 的环境变量和挂载反查、固定路径、固定采集命令、共享存储关键字搜索。目标目录必须在部署允许路径内且按现场任务日志布局校准。样本如训练业务、CANN plog、设备和宿主机日志。 [默认采集契约](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/build/collect_manifest.yaml) · [采集配置](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/04_usage/14_clusterops_agent/02_configuring_log_collection.md)
- 正式 API 指南公开记录集群内 HTTP POST /diag，端口 9700，请求 job、namespace、refresh，响应包含 pods、collected、diag_report、diag_report_text、incomplete_nodes、empty_nodes、final_text、error、cached、cached_note、llm_error 等。CLI `kubectl ascend_diag --job JOB -n NS --json` 经 kubeconfig port-forward 调用，`--refresh` 强制刷新。官方说明 9700、9710/9720 不对外暴露；后两者是组件内部采集/上报 gRPC。CLI 同步等待 HTTP 回传，读超时 1200 秒，采集调度代码等待默认 600 秒。检查业务 error 与 partial 字段，HTTP 200 本身不能当成功。 [正式 API 指南](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/06_api/20_clusterops_agent.md) · [CLI 源码](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/kubectl-plugin/kubectl-ascend_diag) · [后端主流程](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/main.py) · [工具实现](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/tools.py)
- 源码存在可构建的 LangGraph ReAct 逻辑，只注册 diagnose 工具。上线 FastAPI /diag 不使用这个 ReAct 路径，直接调用确定性采集诊断并以可选 LLM 对 diag_report JSON 做中文总结；无模型或模型失败保留确定性报告，部分节点缺失会附于输出。模型走 ChatOpenAI 兼容接口，凭据配置可经 kubectl clusterops 管理 llm-secret。现行服务的源码和文档均未见 Prometheus、ES、通用 Kubernetes 查询、MCP、面向用户的持续巡检或告警触发接口。版本的其它 MindCluster 组件（如 Exporter、链路诊断 Toolkit）应予区分。 [主流程代码](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/main.py) · [模型包装](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/agent.py) · [LLM 配置](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/04_usage/14_clusterops_agent/04_configuring_llm.md)
- 默认任务列表 AscendJob、InferServiceSet，Volcano Job 可通过增配 ConfigMap 后重启 Agent Core。当前实现拿 controller ownerReference 的 kind 过滤，不真正验证 apiVersion；若添加 Volcano 的 kind Job，同名普通 Job 或非直接 ownerRef 链需要实测隔离。 [任务类型](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/04_usage/14_clusterops_agent/01_configuring_task_crds.md) · [关系缓存源码](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/relcache.py)

### Inferences
- 用夜莺现有助手复用跨源、告警与巡检编排，优先将官方 /diag 接为故障诊断后端，可减少对 plog、驱动、日志收集/归并和诊断流水线的重复开发。长任务包装为现有 start/get 异步合同，使用结构化诊断、节点采集覆盖和缓存状态作为证据。夜莺模型负责合并证据，避免再用一轮模型摘要。
- CLI 限于人手排障，集群内调用更适合平台。既有 20 秒夜莺工具超时和诊断长等待不同，异步包装、并发限流、回读和持久化应由接入服务承担。保留可回查的原始诊断 JSON 和适配过程字段。

### Gaps
- 尚未在真实 910C 或本机使用发布镜像进行安装、性能、兼容、权限和故障诊断实测。源码证明能力与边界，不能保证客户的日志挂载布局或目标模式与官方采集契约兼容。

## 历史故障、权限与部署边界

### Takeaway
能复用作业 Pod/rank 与挂载缓存来收集已删除任务 Pod 的日志，但不能替代用 Job UID、故障时间和 NPU 设备曾经分配情况构造的故障上下文。部署所需采集权限明显高于原有夜莺助手的只读账号。

### Cited Findings
- relcache 包含 Job owner UID、Pod UID、节点、host IP、phase 和由 ascend/job-rank 或 rank 注解读取的 rank，lookup 输出不带 owner UID 或物理 NPU ID；pathmap 另记录挂载和 env。已删除 Pod 默认保留 7 天；100 个约 1MB 的 ConfigMap 分片上限，超容量先淘汰历史，且仍依赖原日志保留。发生同名新任务替换时使用 owner UID 校验及清理。 [正式 API 指南](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/06_api/20_clusterops_agent.md) · [relcache](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/relcache.py) · [pathmap](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/pathmap.py)
- /diag 不支持指定故障时间、Pod UID、Job UID 或重试轮次。任务缓存按 namespace/name，采集分发默认把同节点的同名 Pod 合并到最新实例，旧 UID 可能没被采集，即使结果里的 pods 还列出旧条目。重复任务有进程内互斥，命中缓存可返回旧报告，refresh 仅重跑当前可解析的任务。Agent Core 若跨节点重调度后仍需保留诊断产物，应为工作目录配 PVC。 [diag 缓存](https://github.com/Ascend/mind-cluster/blob/v26.2.0/docs/zh/scheduling/06_api/20_clusterops_agent.md) · [分发去重源码](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/tools.py)
- Agent Core 非特权，默认单副本，集群范围读/watch Pod 和读节点，指定命名空间读写 ConfigMap、get llm-secret 及 list/watch 名字空间 Secret。默认 Node Collector root、privileged、只读根文件系统、多项宿主路径挂载，依赖 NPU 驱动与 msnpureport、dmesg，工作路径可写。Collector gRPC 使用 insecure 监听；/diag handler 无调用方身份或命名空间权限逻辑。官方 CLI 依赖 kubectl port-forward 的访问边界，管理命令用于修改采集契约或 LLM Secret。 [Core 部署清单](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/build/agent-core.yaml) · [Collector 部署清单](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/build/node-collector.yaml) · [Collector 源码](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/node-collector/collector.py) · [Core 路由](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/main.py)
- 同名任务并发的隔离点值得单测。现行诊断互斥使用 (namespace, job)，节点采集注册和 JobTracker 的结果索引只用 job 名称。由源码推断，跨命名空间同名任务并发可能造成采集结果串扰，尚未实测。上线前在适配层按 Agent Core 实例和任务名串行化，或等待上游明确提供每次诊断唯一标识。 [分发代码](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/tools.py) · [JobTracker](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/agent-core/jobs.py)
- Python 业务 wheel 为架构无关，镜像需同架构的 ascend_faultdiag wheel，依赖 LangGraph、langchain-openai、Kubernetes、gRPC、FastAPI 等。CPU 可测模拟对象、HTTP 合同、离线日志与结果解析，官方 Collector 当前清单需宿主机 Ascend 依赖。 [构建 README](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/README.md) · [Dockerfile](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/build/Dockerfile) · [运行依赖](https://github.com/Ascend/mind-cluster/blob/v26.2.0/component/ascend-clusterops-agent/requirements.txt)

### Inferences
- 保留夜莺独立的时点化上下文，能在厂商接口不能定向诊断旧轮次时限制结论范围。接入服务需以集群、命名空间、Job UID、故障时间作为自己的关联标识，返回报告后核验匹配到的 Pod UID、采集覆盖、缓存来源；不匹配时将厂商报告标注为任务级线索而非旧故障证据。必要时使用预先归档日志离线跑 ascend-fd。
- 只允许诊断接入服务访问 /diag，对 Job 和 namespace 做租户授权和审计，阻断模型提交任意 shell、采集契约变更、自选 node 和常态刷 cache。独立评估生产是否能接受特权 Collector。若不可接受，可走既有日志归档 + 离线 FaultDiag，仍保留夜莺主入口。

### Gaps
- 需要在客户现场核验该 CR 的 ownerReference、任务重命名及重用、日志留存时长、采集数据的完整性、保留成本、厂商采集与已有日志归集的重叠程度。需验证厂商单个队列的吞吐、超时和同作业不同轮次的报告混淆可能。没有源码运行验证或客户数据。
