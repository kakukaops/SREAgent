# 昇腾集群 SRE 智能体

本项目在夜莺 v9.3.0 助手中接入 Kubernetes 只读取证和诊断工具。CPU Demo 使用真实 Kubernetes、Prometheus、Elasticsearch，诊断服务返回标注为 synthetic 的结果。

[需求文档](./reports/昇腾集群%20SRE%20智能体需求文档.md) · [技术方案](./reports/昇腾集群%20SRE%20智能体技术方案.md) · [开发计划](./reports/昇腾集群%20SRE%20智能体开发计划.md)

## 运行 CPU Demo

需要 Linux、Docker Compose、kind、kubectl、Python 3.9+、夜莺 v9.3.0 源码，以及一个支持工具调用的模型服务。以下命令在仓库根目录执行。示例端口都绑定到本机，测试 ES 关闭了鉴权。使用独立 Demo 集群和专用配置。

### 1. 构建夜莺并启动依赖

将 `N9E_SOURCE` 设置为独立的夜莺 v9.3.0 源码目录。安装脚本将工具接入、中断调查 Skill 和慢 Step 调查 Skill 复制到源码目录，并修改路由初始化。

```bash
export N9E_SOURCE=/absolute/path/to/nightingale-v9.3.0
export SRE_DEMO_STATE="$PWD/.sre-demo"
mkdir -p "$SRE_DEMO_STATE/metrics"
touch "$SRE_DEMO_STATE/metrics/metrics"
python nightingale/install_overlay.py "$N9E_SOURCE"
python demo/prepare_config.py "$N9E_SOURCE" "$SRE_DEMO_STATE/nightingale-etc"
curl -fL https://github.com/n9e/fe/releases/download/v9.3.0/n9e-fe-v9.3.0.tar.gz \
  -o "$SRE_DEMO_STATE/n9e-fe-v9.3.0.tar.gz"
# 发布源码中的嵌入资源可能较旧，构建时使用同版本官方前端。
docker run --rm --network host -e HTTPS_PROXY -e HTTP_PROXY -e NO_PROXY \
  --mount "type=bind,src=$N9E_SOURCE,dst=/src" -w /src \
  -v sreagent-build-mod:/go/pkg/mod -v sreagent-build-cache:/root/.cache/go-build \
  --mount "type=bind,src=$PWD,dst=/overlay,readonly" \
  golang:1.25-bookworm bash -ec 'bash /overlay/nightingale/install_frontend.sh /src /overlay/.sre-demo/n9e-fe-v9.3.0.tar.gz
    go build -ldflags "-X github.com/ccfos/nightingale/v6/pkg/version.Version=v9.3.0-sre-demo" -o /src/sreagent-n9e ./cmd/center'
install -m 755 "$N9E_SOURCE/sreagent-n9e" "$SRE_DEMO_STATE/n9e"
docker compose -p sreagent-demo -f demo/compose.yaml up -d
```

### 2. 建立 CPU 故障现场和取证身份

示例用支持 Indexed Job 与 per-index backoff 的 Kubernetes v1.33 或更新版本。分别使用管理员 kubeconfig 创建样本和只读 kubeconfig 启动工具服务。令牌过期后重新签发并更新只读配置。本次在 cgroup v1 主机上验证了单个 Demo 集群，同机并行启动第二个 kind 集群时 kubelet 出现 cgroup 路径错误。

```bash
export SRE_ADMIN_CONFIG="$SRE_DEMO_STATE/admin.kubeconfig"
export SRE_READER_CONFIG="$SRE_DEMO_STATE/reader.kubeconfig"
bash demo/setup_cluster.sh
KUBECONFIG="$SRE_ADMIN_CONFIG" python demo/scenario.py --workdir "$SRE_DEMO_STATE"
```

正常对照样本可加 `--healthy` 重跑。指标端点展示最近一次执行，Prometheus 保留此前抓取的时序历史。等待 Prometheus 第一次抓取后查询 `sre_demo_worker_failed`。ES 索引为 `sre-demo-training`，时间字段是 `@timestamp`。

### 3. 在夜莺助手里调查

在同一个 shell 生成本地工具令牌，启动工具服务和夜莺。工具只向 `SRE_TOOLS_USERS` 中配置的夜莺用户暴露，每套 Demo 使用一个固定的 Kubernetes 命名空间及专用只读身份。

```bash
export SRE_TOOLS_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export SRE_TOOLS_USERS=root
KUBECONFIG="$SRE_READER_CONFIG" SRE_TOOLS_DATABASE="$SRE_DEMO_STATE/tasks.sqlite3" python demo/tools.py &
docker compose -p sreagent-demo -f demo/compose.yaml --profile assistant up -d nightingale
```

登录后点击左侧 **Nightingale AI**，或直接打开 `http://127.0.0.1:17086/nightingale-ai`。配置支持工具调用的模型。可运行 `python demo/provision_datasources.py` 自动注册两项数据源，也可将 `http://127.0.0.1:19090` 和 `http://127.0.0.1:19200` 分别添加为 Prometheus 和 Elasticsearch 数据源。[中断调查 Skill](demo/SKILL.md) 已随改造版内置。

使用 `demo/scenario.py` 输出的任务名提问，要求区分重试 Pod，查指标和日志后触发诊断。查看工具轨迹和报告，确认引用真实数据源结果，诊断结果带 synthetic 标记。

## 验证与停止

`python -m unittest demo.test_tools -v` 验证 Pod 归属、事件查询范围、诊断幂等与拒绝非法输入。叠加源码后，在夜莺源码目录运行 `go test -run ^TestSREToolSources$ ./center/router` 验证用户白名单与工具 HTTP 回调。执行服务与模型配置按本地 Demo 隔离。真实 910C、MindCluster 历史映射和 FaultDiag 实际运行按客户 PoC 验收。

停止工具服务和可选的测试模型进程，再使用 `docker compose -p sreagent-demo -f demo/compose.yaml --profile assistant down` 和 `kind delete cluster --name sreagent-demo` 关闭该 Demo。Compose 数据卷保留供下次复用。

### 无模型服务时的联调方式

`demo/test_model.py` 是确定性工具调用模型，仅用于校验助手 API 和工具结果回传。以故障样本运行，设置 `SRE_DEMO_JOB` 为样本作业名，`SRE_PROM_ID`、`SRE_ES_ID` 为夜莺数据源 ID，然后启动 `python demo/test_model.py`。在夜莺中添加 OpenAI 兼容配置，地址为 `http://127.0.0.1:18089/v1`，模型为 `sre-fixture`，密钥填任意测试值。它按固定顺序执行取证和诊断，并返回带「测试模型回执」的结果。真实模型的判断质量需另行验收。

## 连接 MindCluster 26.2.0 与 ClusterOps Agent

夜莺继续调用 `get_training_context`、`query_k8s`、`start_faultdiag` 和 `get_faultdiag_result`。工具服务按实例配置一个命名空间和一种作业类型，夜莺按 `SRE_TOOLS_USERS` 授权；不同业务边界使用独立身份和工具实例。

```bash
export KUBECONFIG=/path/to/namespace-readonly.kubeconfig
export SRE_TOOLS_NAMESPACE=training
export SRE_TOOLS_JOB_KIND=ascendjob  # 或 volcanojob
export SRE_CLUSTEROPS_URL=http://clusterops-service.example:9700
export SRE_TOOLS_DATABASE=/path/to/durable/clusterops-tools.sqlite3
# 使用现有 SRE_TOOLS_TOKEN 启动工具服务。
python demo/tools.py
```

- 只读 Kubernetes 身份需要所选作业类型的 `get`（`mindxdl.gitee.com/ascendjobs` 或 `batch.volcano.sh/jobs`），以及目标命名空间的 Pod、Event `list` 和 ConfigMap `get`。当前按直接 owner UID 关联 Pod，通过 `rings-config-<job>` 的 `hccl.json` 按宿主 IP 返回在线设备和 HCCL rank 候选。共享存储 RankTable、间接 owner 链及历史快照需现场样本验证和补充。当前映射缺失时会显式返回，报告区分 Pod rank 与 HCCL rank。
- 将 `SRE_CLUSTEROPS_URL` 指向官方 Agent Core 的内部服务地址或受控代理。服务异步请求 `POST /diag`，单实例同一时间只运行一个上游诊断；任务状态和原始响应写入 SQLite。使用专用实例和持久化目录，每个 Core 的生产并发和租户权限按现场部署验证。工具服务重启后未完成任务标记 `interrupted`。
- 上游请求以 namespace 和 job name 为单位，服务端固定刷新。报告标明 `source=clusterops`、`scope=job` 和 `requested_pod_attribution=unverified`。Pod UID 用于提交前校验，报告仍须独立证明旧轮次的证据覆盖。
- 本地可用 `python -m unittest demo.test_tools demo.test_clusterops -v` 验证旧 Demo 和 ClusterOps HTTP 契约。默认部署继续使用 CPU Demo 的 synthetic 诊断。真实收集和诊断需要客户的 Agent Core、Node Collector 与 910C 作业。

## 慢 Step 实时采集与调查 Demo

先阅读 [训练指标与日志接入规范](./reports/训练指标与日志接入规范.md)。复用前述 kind、Prometheus、ES、夜莺与只读取证服务。开启采集前让 Prometheus 重载新增的 `/slow` 抓取项。夜莺使用支持工具调用的真实模型，`sre-demo-prometheus` 数据源绑定正在运行的告警引擎，默认名称为 `default`。

```bash
docker compose -p sreagent-demo -f demo/compose.yaml restart prometheus
KUBECONFIG="$SRE_ADMIN_CONFIG" python -m demo.slow_demo --state "$SRE_DEMO_STATE"
KUBECONFIG="$SRE_ADMIN_CONFIG" python -m demo.slow_demo --state "$SRE_DEMO_STATE" --healthy
```

故障用例运行两个 CPU 训练进程，每步执行真实进程同步。采集器在作业运行中轮询 Pod 日志，将阶段记录写入 ES，同时生成 Prometheus 可抓取的指标。脚本将慢 Step 规则导入本地夜莺，轮询活跃告警并调用夜莺助手 API，最后按同一个告警指纹核对恢复。无通知的本地规则可以从夜莺规则评估记录读取恢复。实例业务组不为 1 时使用 `--group-id`。健康对照和故障用例按顺序运行，共用一个指标输出文件。

每次生成独立 run_id。状态目录中保存告警、恢复和关联验收结果，有模型调查时另保存调查报告。两个 rank 位于同一 CPU Pod，NPU 拓扑为明确标注的合成快照。

慢 Step 告警提交的请求携带事件上下文并指定使用 [training-slow-step Skill](demo/skills/training-slow-step/SKILL.md)。
运行中可查看状态目录的 `<run_id>-result.json`，其中记录告警、会话、调查状态和恢复，调查成功后可按其中的报告文件名回查结论。
已有昇腾 Profile 时，可在启动工具服务的环境设置 `SRE_PROFILE_ROOT`。登记格式、归因边界和验收场景见[训练接入规范](./reports/训练指标与日志接入规范.md#慢-step-skill-与-profile-取证)。

## A5 SuperPod 设备故障演练

在独立的 `kind-sreagent-npu-sim` 集群安装 KWOK 和 [MindCluster Simulator](https://gitcode.com/dongpeng18/mindcluster-simulator)。使用上游 `a5x8_superpod` 模板创建一个 SuperPod，试点可设为两个机柜。演练固定使用 `kwok-node-a5x8-superpod-0-0-0` 的 `Ascend910-0`。

在仿真集群应用 `demo/rbac.yaml`，并将 `kube-system` 中该节点对应的 `mindx-dl-deviceinfo-kwok-node-a5x8-superpod-0-0-0` ConfigMap 的 `get` 权限单独授予 `sre-demo:sre-reader`。管理 kubeconfig 用于创建仿真 Job 及注入和恢复。只读 kubeconfig 用于采证。准备现有夜莺、Prometheus、Elasticsearch、指标文件服务及支持工具调用的模型。重载 Prometheus 配置以启用 `/a5` 抓取项。

```bash
python -m demo.a5_demo --state "$SRE_DEMO_STATE" \
  --admin /path/to/simulator-admin.kubeconfig \
  --reader /path/to/simulator-reader.kubeconfig \
  --simulator /path/to/mindcluster-simulator
```

脚本采集健康、故障、恢复快照，向 Prometheus 暴露故障状态，并把设备字段及 Pod 分配注解写入 Elasticsearch。夜莺告警产生后由演练脚本发起一次调查。验收要求恢复的告警指纹一致，模型实际调用工具并引用匹配的设备和故障码。记录和报告保存在状态目录。该流程验证的是仿真设备故障调查，训练 Pod 和设备分配均由模拟环境提供。

## 离线昇腾 Profile 调查

保留官方样例或现场采集包的原始文件。解压后，将包含各 rank 的
`ascend_pytorch_profiler_*.db` 和同目录 `analysis.db` 的根目录登记到 Profile 注册目录。

```bash
python -m demo.import_training_profile \
  --capture /path/to/extracted-capture --registry "$SRE_DEMO_STATE/profiles" \
  --cluster-id public-replay --namespace sre-demo --run-id msinsight-system \
  --attempt-id sample-1 --step-id 2 --trace-ref multi-node-14-15.zip
```

以 `SRE_PROFILE_ROOT="$SRE_DEMO_STATE/profiles"` 启动 SRE 工具服务，
并使用包含当前 Go 工具适配器的夜莺版本。在夜莺中请求调用 `get_training_profile`，
传入与登记一致的五个身份字段。工具直接返回原始 SQLite 表提取的摘要与文件引用。
摘要包含各 rank 的 Step 窗口、设备、阶段汇总、首个通信操作和按 Step 窗口分组的操作数、等待样本数及累计时间。总时长可能包含重叠；传输时长依现场工具的字段口径另行取证。
报告应区分观测到的时间差与因果判断，并说明通信组覆盖和时钟对齐情况。
[慢 Step Skill](demo/skills/training-slow-step/SKILL.md) 也可直接接收离线样例身份，先做逐 rank 摘要对照，再按需进入专项分析。

### MindStudio Profiler Agent 异步分析

可选启用单实例的深度分析工具。为工具服务配置：

- `SRE_MSAGENT_EXECUTABLE` 指向已验证可运行的 `msagent`，并给该服务配置独立的 `MSAGENT_HOME` 和可访问的模型。
- `SRE_MSAGENT_CAPTURE_ROOT` 指向运维登记的只读原始制品目录。布置为 `<cluster_id>/<namespace>/<run_id>/<attempt_id>/`，并用前述导入命令登记对应 Step。
- `SRE_MSAGENT_RESULT_ROOT` 指向工具服务可写的结果目录。以任务 ID 建子目录，存放 `report.md`、`trace.jsonl` 和 `profiler.log`。分析超时默认 240 秒，可用 `SRE_MSAGENT_TIMEOUT` 调整。

`analyze_training_profile` 接收和摘要工具相同的五个身份字段并返回任务 ID。
`get_profile_analysis` 接收任务 ID，返回运行状态或结果。已查询并在返回报告中出现的 rank 计为覆盖，缺少预期 rank 时返回 `partial`，并保留报告和缺失列表。该检查用于筛查漏 rank，仍需复核逐 rank 数值和 Step。每实例同时运行一个任务。
任务查询状态在内存中保存，服务重启后可在结果目录回查已产生的文件。部署时用独立服务身份，
只挂载授权的制品目录、运行配置和可写的任务目录。

## SuperPod 拓扑调度 PoC

在独立 kind 集群 `sreagent-topology-poc` 运行真实 Volcano v1.13.0
scheduler 和 controller manager，启用 `network-topology-aware` 插件。
将这些控制器固定到真实 kubelet 节点。在 KWOK 中用 MindCluster Simulator 的
`a5x8_superpod` 模板各取一个机柜节点
`kwok-node-a5x8-superpod-0-0-0` 和 `kwok-node-a5x8-superpod-0-1-0`。
使用 [Volcano 安装清单](https://raw.githubusercontent.com/volcano-sh/volcano/v1.13.0/installer/volcano-development.yaml)
及 [openFuyao 的 SuperPod/HyperNode 对象约定](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/superpod_user_guide.html)。
PoC 手工配置 HyperNode，使用 Volcano 调度证据。

重载 Prometheus 以抓取 `/topology`。沿用本地夜莺、Elasticsearch 和模型配置。
在尚未建立父 HyperNode 的实验集群上运行：

```bash
python -m demo.topology_demo --state "$SRE_DEMO_STATE" \
  --admin /path/to/topology-poc-admin.kubeconfig
```

两个 Worker 每个请求 6 张虚拟卡。集群中两个机柜各有 8 张，单个机柜无法满足
整个 PodGroup。脚本保存真实 Job、PodGroup、HyperNode、节点分配量和 Events 快照。
夜莺告警触发后，脚本创建调查会话，然后增加覆盖两个机柜的 Tier 2 HyperNode。
验收检查原 Job UID 下的两个 Pod 被绑定到不同节点，同一指纹恢复，且报告引用
调度器的实际证据。快照和报告保存在状态目录，实验保留恢复后的拓扑。
在新的隔离集群可重新运行完整演练。
