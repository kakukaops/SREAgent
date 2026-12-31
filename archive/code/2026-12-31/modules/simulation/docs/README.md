# 数据模拟与回放

[客户演示 · Docker Compose 离线部署](../../../deploy/docs/a3-demo-deploy.html)

[当前千卡环境](../../topology/docs/scale.html) · [原六节点端口级故障验证](inspection-live.html#wiring)

[智能巡检实时模拟操作指南](inspection-live.html) · [管理后台首页](http://127.0.0.1:18090/)

巡检组使用 19090 和 19200 两个已有演示数据源，按 synthetic-a3-1024 隔离。原拓扑 29090 与 29200 保留为历史实验入口，默认暂停。

命令在仓库根目录执行。模拟服务由两条路线共用，运行时依赖与诊断模块分开维护。

| 验证范围 | 入口 |
| --- | --- |
| 设备事件、NPU 和网络信号 | `npu_telemetry.py`、`a3_fabric_telemetry.py`、`a3_fabric_exporter.py`、`observability_events.py` |
| 训练进度和诊断窗口 | `generate_fault_telemetry.py`、`generate_blind_replay.py`、`live_rank_replay.py`、`xing_replay.py` |
| 环境、身份和拓扑 | `environment/`、`generate_training_topology.py`、`topology_backend_replay.py` |
| 灰障研究实验 | [专题索引](../../step_trace/docs/research/index.html) 和 [验收索引](../../step_trace/docs/validation/index.html) |


[A3 模拟环境](a3-environment.md)负责启动 Kubernetes 取证、工具服务、夜莺和观测后端。本页介绍合成数据的生成与回放。

## 生成全指标模拟回放集

[19 个场景的名称、目的与故障注入方法](19%20个%20A3%20诊断模拟场景.md)

```bash
python -m modules.simulation.src.generate_fault_telemetry /tmp/sre-fault-dataset --seed 42
python -m unittest -v modules.simulation.tests.test_generate_fault_telemetry
python -m modules.step_trace.src.isolation.fault_isolation /tmp/sre-fault-dataset/input/fault-windows/synthetic-a3/training/network-slow/attempt-1/8.json
```

输出目录使用新路径。重复传入 `--case` 可生成单个或多个场景。每份输出标记 `synthetic`，包括：

- `manifest.json` 记录 34 个指标、19 个默认场景、目标 Step、事故时间和样本量。时序指标包括作业进度、NPU、Host、存储、网络、HCCL 和采集覆盖。
- 各场景的 `prometheus.prom` 保存带固定时间戳的历史样本，`scrapes/step-*.prom` 为可用来模拟当前抓取的单次 exposition 文件。指标单位体现在名称里。正常计数器按时间单调递增，缺失不补零。 `metric-index.ndjson` 用时间戳和作业身份连接 ES 的 Step，Step ID 不写入 Prometheus 标签。
- 各场景的 `npu-exporter.openmetrics` 和 `npu-exporter-index.ndjson` 模拟 A3 原生芯片频率与温度。使用 NPU Exporter 26.2.0 的字段名和单位，样本比 Step 完成早 250 ms，按 `cluster_id + node_uid + vdie_id` 与事故绑定关联。作业、轮次及 Step 字段留在训练源。
- `native-resource.openmetrics` 包含节点 PSI、cAdvisor、磁盘、NPU 网络和交换机端口样本。交换机的 `switch-telemetry.ndjson` 与 `switch-mapping.json` 可用于重跑现场映射入口。RoCE 与灵衢场景分别模拟端点计数及交换机证据，灵衢光功率包含负 dBm。
- `rank-snapshots/` 保留 Kubernetes、RankTable 和设备清单快照。重调度场景保留换绑前后两个快照，并经同一个历史导入器生成拓扑登记。NPU、RoCE 和灵衢的代表场景还带 CANN、VRP 和 HCCL 原始日志、来源元数据和规范化 Bulk。
- 每个诊断场景的 `fabric-inventory/links.ndjson` 记录从 NPU 端口到交换机接入口及后续链路的双端库存，使用与四超节点全景相同的记录格式。Rank 快照按 `fabric_link_ids` 引用，端口指标和 VRP 日志在诊断结果中可返回同一 `link_id`。未知路径场景保留物理邻接，通信路径仍未核验。
- 各场景的 `elasticsearch.bulk.ndjson` 提供带稳定文档 ID 的 Bulk 测试记录，目标索引为 `sre-synthetic-training`。阶段、通信、checkpoint 和重调度事件均保留原始事件时间。
- `input/topology` 与 `input/fault-windows` 符合项目现有登记格式，支持回查事故时的设备及只读诊断。独立断言见 [跨源回放测试](../tests/test_generate_fault_telemetry.py)。

当前引擎用阶段、通信和已核验拓扑形成候选，再按 NPU、Host、存储和网络指标的旁证排列候选。新版四 rank 模拟窗口内置同工作量历史对比，观测后端入口也可从 Prometheus 计算同一组旁证。导出的样本按现场指标口径适配，脚本不自动向实际监控或日志平台写入。

| 模型环节 | 回放场景与预期 |
| --- | --- |
| 慢步确认 | `healthy` 正常；`transient-slow` 单步异常待确认；`workload-change` 缺少匹配基线；`checkpoint` 排除在训练步基线外 |
| 中断与缺报 | `stalled` 作业停步且采集器在线；`collection-gap` 训练采集器离线；两者均缺目标步耗时 |
| 阶段与通信定界 | `npu-throttle`、`host-contention`、`storage-slow` 对应前置阶段回归；`network-slow` 有核验路径；`unknown-path` 保留通信候选但无法定位路径 |
| 通信证据降级 | `missing-clock` 缺时钟对齐，`missing-rank` 缺成员到达时间，`missing-transfer` 缺可比传输耗时 |
| 关键路径与反事实 | `network-slow` 恢复单条路径预计节省 40 ms；`dual-npu-throttle` 两张卡均恢复时预计节省 40 ms；`graph-bad-fit` 拒绝输出收益估计 |
| 灵衢 | `hccs-crc` 模拟本地链路 CRC 增长和交换机光功率下降，并保留同一通信的模拟路径证据 |
| 重调度与恢复 | `rescheduled` 保留事故前后绑定并计算同工作量下的观察收益；`rescheduled-unverified` 缺操作授权且工作量变化，进入人工复核 |

活动图同时写入诊断窗口和 ES 日志。缺失的 HCCL 时间指标按各自证据省略，例如缺 rank 时保留已知时钟误差，省略组内到达偏差。

需要将完整样本导入隔离的 Prometheus 和 Elasticsearch 时，生成时增加 `--backend-bundle`。用 `promtool tsdb create-blocks-from openmetrics <数据目录>/backend/metrics.openmetrics <测试TSDB路径>` 构建历史块。将 `backend/events.bulk.ndjson` 发送到测试 Elasticsearch 的 `/_bulk?refresh=wait_for`，检查返回的 `errors`。工具的训练索引设置为 `sre-synthetic-training`，设备日志索引设置为 `sre-a3-device-evidence-v1`，拓扑根指向生成目录中的 `input/topology`。这些样本使用固定历史时间，测试 Prometheus 的保留期需覆盖该时间。

## 训练集群全景回放

[需求](../../topology/docs/training_topology_visualization_requirements.html) · [技术方案与选型](../../topology/docs/training_topology_visualization_design.html) · [开发计划](../../topology/docs/training_topology_visualization_plan.html)

```bash
python -m modules.simulation.src.generate_training_topology /tmp/sre-training-topology
python -m unittest -v modules.simulation.tests.test_generate_training_topology
```

用浏览器打开输出目录的 `index.html`，可离线切换五种场景。全景显示 4 个超节点、32 台模拟 RoCE 交换机、16 台模拟灵衢交换机、192 台服务器和 1536 张 NPU。点击服务器或交换机可查看证据。各场景同时输出定界窗口、诊断报告、拓扑状态、设备频率与活跃度、交换机重传样本及 ES Bulk 日志。大规模数据用于全景定位与联动验证，前一节的全指标回放用于覆盖 34 项指标。

## 用实际 Prometheus 和 Elasticsearch 跑全景回放

这个测试使用独立的 Docker 项目和测试索引。先生成固定的模拟样本，再通过两个服务的 API 获取证据并运行定界引擎：

```bash
export SRE_REPLAY_DATA=/tmp/sre-topology-fixtures
python -m modules.simulation.src.generate_training_topology "$SRE_REPLAY_DATA" --include-fixture-replay
docker compose -p sreagent-topology-replay -f modules/simulation/topology-replay.compose.yaml up -d
# 在配置后台 http://127.0.0.1:18090/ 中进入“故障模拟”并打开“A3 模拟数据”，点击“启动模拟”。
# 等待 Elasticsearch 的 /_cluster/health 可用，运行回放。
python -m modules.simulation.src.topology_backend_replay "$SRE_REPLAY_DATA" /tmp/sre-topology-joined
```

已存在的全景数据可以用 `python -m modules.simulation.src.generate_training_topology "$SRE_REPLAY_DATA" --refresh-fabric-bindings` 重生成诊断窗口、报告和回放证据。后端回放读取同目录下的双端库存，按 ES 的 rank 放置记录对链路 ID，缺链或同次通信证据不匹配时保留通信异常和可见邻接。

本机配置后台可启动、停止采集或注入故障。演示部署启动配置后台时，在原 Compose 参数末尾追加 `-f modules/simulation/replay-admin.compose.yaml`，并使用新版工具镜像。覆盖文件共享回放 Docker 卷。默认卷名对应 `sreagent-topology-replay` 项目，其他项目可设置 `SRE_ADMIN_REPLAY_VOLUME`。模拟默认停止。停止后 Prometheus 移除回放采集目标并保留历史。启停和注入状态随 Docker 卷保留。旧数据目录可用 `python -m modules.simulation.src.generate_training_topology "$SRE_REPLAY_DATA" --refresh-observability` 生成新版采集配置和完整端口库存，再更新 exporter 并重启 Prometheus。五个静态场景专用于隔离后端验收，由 `--include-fixture-replay` 显式启用。

打开输出 `/tmp/sre-topology-joined/index.html`。它会显示每个场景实际查到的 ES 文档和 Prometheus 时序数量。点击服务器上的卡或交换机可看到对应 Prometheus 指标。每个场景目录还保存合并后的输入和引擎报告。停止隔离服务时使用同一项目名和 Compose 文件执行 `down`。

ES 提供 Step 元数据、rank 阶段、通信组和设备绑定，Prometheus 提供每个 Step 的耗时及设备／交换机旁证。静态资产快照提供物理层级，并校验 ES 的 rank 绑定。模拟抓取以当前时间保存固定样本，逻辑 Step 用有限的 `step_id` 标签关联，适用于回放。生产应按事故窗、实际采集时间和已登记事件关联，不建议将逐 Step ID 放进常驻指标标签。资源频率、活跃度与网络计数目前作为界面旁证，未加入模型评分。测试代码会写入指定 ES 的 `sre-synthetic-topology` 索引。

## A3 灵衢与 RoCE 端口监控模拟

见 [组网、端口规则与指标模拟](%E6%98%87%E8%85%BE%20A3%20%E4%BA%92%E8%81%94%E6%8B%93%E6%89%91%E4%B8%8E%E7%AB%AF%E5%8F%A3%E6%8C%87%E6%A0%87%E6%A8%A1%E6%8B%9F.md)。可生成四个超节点的端口库存、四种故障回放和夜莺端口大盘。

## 慢 Step 模拟数据与验收

原型有两套互补数据。四个超节点的样本用来验证从异常 Step 到服务器、NPU 和交换机端口的下钻。四 rank 的历史回放用来测试工作量变化、Checkpoint、CPU 争用、存储、通信、缺报、停步和重调度等诊断边界。两套数据都标记为 `source="synthetic"`。

| 数据分类 | 模拟内容 | 回放位置 |
| --- | --- | --- |
| 训练与任务 | Step 耗时、tokens、吞吐、训练阶段、作业活性、上报 rank、采集延迟和重调度 | 四 rank 历史指标与训练日志；大集群 Step、rank 和拓扑样本 |
| NPU 与设备健康 | 45 项单卡指标，包括利用率、频率、温度、功耗、HBM、ECC、HCCS、SIO、RoCE 与光模块；另有热降频、ECC、RDMA 重传和设备重分配事件 | 单卡快照、代表卡时序、事件日志 |
| 灵衢与 RoCE | L1 电链路宽度和信噪比、L1–L2 光功率/温度/电压/告警、CRC/FEC、端口吞吐及收发包、丢弃、队列、ECN/PFC/CNP、重传；设备级健康、温度、功耗、CPU/内存、风扇、电源和运行时长 | 物理端口清单、代表端口快照和动态时序、L2 光衰/FEC 和 RoCE 拥塞事件 |
| 主机与存储 | CPU PSI、运行队列、配额限流、PCIe、读延迟、队列深度和重试 | 四 rank 历史指标与事件日志 |
| HCCL 与可观测性 | collective 耗时、到达偏差、消息量、时钟误差、路径未核验、采集缺口 | 训练日志、rank 阶段与诊断窗口 |

### 更新和核对样本

按 [全指标回放](#生成全指标模拟回放集) 或 [全景后端回放](#用实际-prometheus-和-elasticsearch-跑全景回放) 生成并导入数据。已有全景目录可以刷新 NPU、A3 链路与设备事件，保留原诊断窗口：

```bash
python -m modules.simulation.src.generate_training_topology "$SRE_REPLAY_DATA" --refresh-observability
```

更新运行中的回放实例后，重载模拟 Prometheus 的配置。回放脚本将作业与 rank 证据写入 `sre-synthetic-topology`，将设备事件写入 `sre-synthetic-device-events`，并在每个场景中导出按时间排序的 `device-events.json`。稳定文档 ID 支持重复导入。后台按钮控制 Prometheus 模拟采集，设备事件由回放脚本导入。

- `observability-manifest.json` 记录各场景事件数、物理链路与证据时间口径。
- `fabric-inventory/links.ndjson` 保存四个超节点的 33,856 条逻辑链路，含设备、端口、对端、子平面和链段。实时交换机库存覆盖每个已建模的端口。吞吐、光功率或电链路信噪比按介质生成基础时序。采样端口还提供更高频的拥塞、错误和光模块等专项时序。
- 每个大集群场景下的 `device-events.ndjson` 可直接作为挂载目录测试样本。对应的 `device-events.bulk.ndjson` 可导入 Elasticsearch。事件保留原始发生时间、模拟采集时间、来源、严重度、稳定事件 ID 和设备身份。事件格式是项目归一化样本。
- 每个场景下的 `device-metric-evidence.ndjson` 以 `event_id` 配对固定事故时间下的指标基线和事故值。事件同时提供 `metric_name` 和标签匹配条件，方便用同一对象在夜莺查实时回放。实时曲线使用当前 Prometheus 抓取时刻，历史事件使用固定事故时钟。验收历史时间关联时使用配对制品。
- 默认实时抓取周期为 5 秒训练、状态和重点时序，60 秒全端口和交换机机箱指标，120 秒单卡全量快照。采集间隔及范围由生成的 Prometheus 配置决定。

### 夜莺验收入口

先在配置后台启动采集。选择 NPU 降频、RoCE 拥塞或灵衢光衰，点击“注入故障”。进入“SREAgent 服务器故障全景”，观察同一条 Step 耗时曲线和注入、恢复事件列表。点“恢复健康”后，瞬时量回到健康区间，累计计数保留。事件带实际注入时间，同时写入回放 Elasticsearch 的 `sre-synthetic-live-events`。交换机详情先显示采集端口总数和双端库存，再按端口查看时序。未采到的专项指标保留空值。

### 关联验收

| 场景 | 应能关联到的证据 |
| --- | --- |
| 单卡慢 | 作业 Step 8 → rank 488 → 单卡温度与频率时序 → 热降频日志；同机对照卡频率保持正常 |
| 灵衢异常 | 模拟 L2 接收光功率下降 → FEC 不可纠增加 → HCCL 等待 → Step 变慢。用 `superpod + device + port` 查指标，用 `link_id` 找对应 L1 端口 |
| RoCE 异常 | 叶交换机上联队列与拥塞事件 → NPU 网口重传 → HCCL 等待。按设备端口及物理邻接核对受影响路径 |
| 路径证据不足 | 可观察到 HBM ECC 提示和训练变慢。事件标记归因未核验，诊断结果仍保留路径待确认 |
| 正常对照 | 同一规模的拓扑、Step 和指标可查询，事件为正常 Step，无人为注入告警 |

训练关联键为 `cluster_id + namespace + run_id + attempt_id + step_id`。设备日志按事故时刻有效的 rank 与物理 NPU 绑定关联。端口匹配还需要 `superpod`、端口和对端，避免不同子平面或机箱的同名端口串联。设备事件在本阶段作为取证旁证，慢 Step 诊断引擎继续使用既有 Step、rank 和通信组证据定界。

设备故障、HCCL 和交换机日志的数据来源、可采字段及真实设备故障码，按客户设备版本和采集方式核对。[MindCluster FaultDiag 来源说明](https://www.hiascend.com/document/detail/en/mindcluster/2610/faultdiag/faultdiagug/docs/en/faultdiag/introduction.md) · [A3 故障报告与光模块字段](https://www.hiascend.com/document/detail/en/mindcluster/2610/faultdiag/faultdiagug/docs/en/faultdiag/ascend-faultdiag-toolkit/05_usage/06_fault_analysis_report.md)

## 生成和验收 1536-rank 无告警盲测

以下命令生成一份带四个超节点历史设备绑定的合成数据。答案文件保存在数据集目录外，由验收命令在所有诊断完成后读取。变更 `--seed` 可重排作业和注入位置。

```bash
python -m modules.simulation.src.generate_blind_replay /tmp/sre-blind-data \
  --namespace sre-demo --seed 41 --answer-key /tmp/sre-blind-key.json
```

用 `promtool tsdb create-blocks-from openmetrics` 将 `backend/metrics.openmetrics` 导入隔离 Prometheus。将 `backend/events.bulk.ndjson` POST 到测试 Elasticsearch 的 `/_bulk?refresh=wait_for`，并确认 Bulk 响应的 `errors` 为 `false`。生成和验收可传入相同的 `--index` 使用独立测试索引。

```bash
python -m modules.simulation.src.blind_replay_acceptance /tmp/sre-blind-data \
  --answer-key /tmp/sre-blind-key.json --prometheus http://127.0.0.1:29090 \
  --elasticsearch http://127.0.0.1:29200 --output /tmp/sre-blind-result.json
```

八个用例覆盖正常训练、单卡轻微拖尾、间歇性拖尾、同节点八卡共慢、两处同时拖尾、采样不足、纯等待和整体等幅变慢。回放包含随机等待干扰、单步噪声和截止时间后的异常样本。验收检查候选命中、误报、缺样时保留未知、历史设备映射和阶段明细查询范围，并记录每次工具耗时。这里的延迟来自本地历史回放。

### 在 A3 后台实时注入

启动模拟采集后，在后台「A3 故障注入」中选择「无设备告警的慢 Step」或「慢 Step 诊断对照」下的场景，再点击「注入故障」。持续到第三个慢 Step 后，本次注入的作业轮次可由现有慢 Step 告警取证。点击「恢复健康」可结束注入，并返回健康对照。

| 后台选项 | 生成的数据与预期诊断 |
| --- | --- |
| 单卡轻微拖尾 | 一个 rank 的同步前耗时持续增加 13 ms，输出一个时序候选。 |
| 单卡间歇拖尾 | 一个 rank 在第 6、8 步变慢，第 7 步正常，输出一个时序候选。 |
| 同节点八卡共慢 | 同一节点上的八个 rank 同时变慢，候选拓扑指向同一节点。 |
| 两处同时拖尾 | 不同节点各有一个 rank 持续拖尾，输出两个候选。 |
| 纯同步等待（对照） | 慢 Step 内部分 rank 的等待增加，同步前耗时保持健康，无局部候选。 |
| 全作业等幅变慢（对照） | 各组同步前耗时共同上升，无局部候选。 |
| 慢 Step 采样不足（对照） | 慢步期间约四成 rank 缺少遥测，诊断保留未知。 |

候选设备由每次注入的编号与四超节点拓扑决定。实时回放提供 Step、同步前耗时、等待和历史拓扑证据，设备侧维持健康。报告中的时序候选仍需阶段明细或设备证据才能进一步归因。独立盲测命令另用于验证带阶段明细的定向查询。
