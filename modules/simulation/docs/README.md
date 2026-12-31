# 数据模拟与回放

[客户演示 · Docker Compose 离线部署](../../../deploy/docs/a3-demo-deploy.html)

[当前千卡环境](../../topology/docs/scale.html) · [原六节点端口级故障验证](inspection-live.html#wiring)

[智能巡检实时模拟操作指南](inspection-live.html) · [管理后台首页](http://127.0.0.1:18090/)

巡检组使用 19090 和 19200 两个已有演示数据源，按 synthetic-a3-1024 隔离。[拖尾筛查](rank-window.html)复用主 Prometheus。[旧回放归档说明](legacy-retirement.html)。

命令在仓库根目录执行。模拟服务由两条路线共用，运行时依赖与诊断模块分开维护。

| 验证范围 | 入口 |
| --- | --- |
| 设备事件、NPU 和网络信号 | `npu_telemetry.py`、`a3_fabric_telemetry.py`、`a3_fabric_exporter.py`、`observability_events.py` |
| 训练进度和诊断窗口 | `generate_fault_telemetry.py`、`generate_blind_replay.py`、`live_rank_replay.py`、`xing_replay.py` |
| 环境、身份和拓扑 | `environment/`、`generate_training_topology.py`、`topology_backend_replay.py` |
| 灰障研究实验 | [专题索引](../../step_trace/docs/research/index.html) 和 [验收索引](../../step_trace/docs/validation/index.html) |


[A3 模拟环境](a3-environment.md)负责启动 Kubernetes 取证、工具服务、夜莺和观测后端。本页介绍合成数据的生成与回放。

## 生成全指标模拟回放集

下面的离线样本供算法测试。使用专门的实验目录和隔离后端，不能导入日常演示库。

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

## 慢 Step 模拟数据与验收

千卡演示参见 [Rank 窗口的生成与核验](rank-window.html)。离线四 Rank 历史样本的字段见上表，关联检查见 [慢 Step 验收指南](../../step_trace/docs/runtime.md)。旧全景和盲测实验保存在[历史说明](../../../archive/code/2026-12-31/modules/simulation/docs/README.md)中。
