# 集群取证与诊断

命令在仓库根目录执行。

## 连接 MindCluster 26.2.0 与 ClusterOps Agent

夜莺继续调用 `get_training_context`、`query_k8s`、`start_faultdiag` 和 `get_faultdiag_result`。工具服务按实例配置一个命名空间和一种作业类型，夜莺按 `SRE_TOOLS_USERS` 授权；不同业务边界使用独立身份和工具实例。

```bash
export KUBECONFIG=/path/to/namespace-readonly.kubeconfig
export SRE_TOOLS_NAMESPACE=training
export SRE_TOOLS_JOB_KIND=ascendjob  # 或 volcanojob
export SRE_CLUSTEROPS_URL=http://clusterops-service.example:9700
export SRE_TOOLS_DATABASE=/path/to/durable/clusterops-tools.sqlite3
# 使用现有 SRE_TOOLS_TOKEN 启动工具服务。
python -m modules.assistant.src.tools
```

- 只读 Kubernetes 身份需要所选作业类型的 `get`（`mindxdl.gitee.com/ascendjobs` 或 `batch.volcano.sh/jobs`），以及目标命名空间的 Pod、Event `list` 和 ConfigMap `get`。当前按直接 owner UID 关联 Pod，通过 `rings-config-<job>` 的 `hccl.json` 按宿主 IP 返回在线设备和 HCCL rank 候选。共享存储 RankTable、间接 owner 链及历史快照需现场样本验证和补充。当前映射缺失时会显式返回，报告区分 Pod rank 与 HCCL rank。
- 只读查询可在未配置 ClusterOps 时运行。需要真实 FaultDiag 时，将 `SRE_CLUSTEROPS_URL` 指向官方 Agent Core 的内部服务地址或受控代理。服务异步请求 `POST /diag`，单实例同一时间只运行一个上游诊断；任务状态和原始响应写入 SQLite。使用专用实例和持久化目录，每个 Core 的生产并发和租户权限按现场部署验证。工具服务重启后未完成任务标记 `interrupted`。
- 上游请求以 namespace 和 job name 为单位，服务端固定刷新。报告标明 `source=clusterops`、`scope=job` 和 `requested_pod_attribution=unverified`。Pod UID 用于提交前校验，报告仍须独立证明旧轮次的证据覆盖。
- 本地可用 `python -m unittest modules.assistant.tests.test_tools modules.cluster_diagnostics.tests.test_clusterops -v` 验证旧 Demo 和 ClusterOps HTTP 契约。默认部署继续使用 CPU Demo 的 synthetic 诊断。真实收集和诊断需要客户的 Agent Core、Node Collector 与 910C 作业。
