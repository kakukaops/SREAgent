# A3 模拟环境

[夜莺智能巡检大盘 · 部署与验收](../../topology/docs/scale.html)默认使用 4 × 256 卡模拟组。巡检仅手动发起。打开 [Nightingale AI](http://127.0.0.1:17086/nightingale-ai)，在新建会话首页点击 10 分钟巡检或 15 分钟巡检卡，参见[操作指南](../../cluster_inspection/docs/workflow.html)。prepare_tools.sh 和 start_a3.sh 生成独立的 manual-inspection.json，默认模拟作业 sim-training 使用夜莺数据源 2 和 4。复用管理后台的 SRE_INSPECTION_N9E_TOKEN 环境变量访问夜莺代理。

模块一使用[千卡模拟组](../../topology/docs/scale.html)。统一入口为 [管理后台首页](http://127.0.0.1:18090/)。选择“故障模拟”进入巡检及 A3 拓扑回放，选择“巡检配置”查看和发布计划。此组独立暂停、恢复和下载报告。

A3 演练使用独立的 kind CPU 集群验证 Kubernetes 只读取证，用 A3 四超节点合成资产、训练日志和端口遥测验证回放、故障定界及大盘。CPU 作业运行在 Kubernetes 中，A3 设备和互联由合成样本表示。

## 首次准备

在仓库根目录执行。先按 [CPU 演练的夜莺构建步骤](../../../demos/README.md#1-构建夜莺并启动依赖)准备 Demo 二进制和配置，并按[离线构建说明](../../../deploy/README.md#构建发行包)构建工具镜像。默认使用本机的 `sreagent/tools:admin-smoke`，其他标签用 `SRE_RELEASE` 指定。

```bash
export SRE_DEMO_STATE="$PWD/.sre-demo"
export SRE_REPLAY_DATA="$SRE_DEMO_STATE/a3-replay"
# SRE_TOOLS_TOKEN 使用 Nightingale Demo 的工具令牌。
bash modules/simulation/environment/setup_cluster.sh
bash modules/simulation/environment/prepare_tools.sh
python -m modules.simulation.src.generate_training_topology "$SRE_REPLAY_DATA"
```

`setup_cluster.sh` 创建或复用 kind 集群并配置只读取证。在现有环境执行统一启动入口时，若只读权限检查失败，入口会为同一 `sre-reader` 服务账号续签并重新检查。服务运行期间可用 `python3 modules/simulation/environment/renew_reader.py` 提前续签，默认签发 24 小时；`SRE_READER_DURATION` 可调整请求时长。工具 SQLite、Profile 及其他已登记证据保存在 `sreagent-demo-tools-state` 卷中。

## 登记 A3 诊断证据

使用新版工具镜像启动 A3 环境后，在配置后台的「A3 模拟数据与采集」点击「生成数据并启动采集」。首次启动会按工具命名空间生成 19 个合成诊断场景，并在该区显示数量。含双端连线的样本保存在 `$SRE_DEMO_STATE/diagnosis-replay/dataset-a3-wired`。工具服务通过只读挂载直接读取故障窗口和历史绑定。暂停采集后，已生成的诊断数据仍可查询，再次启动会重用这批数据。Prometheus 历史文件和 Elasticsearch Bulk 文件也会生成，供独立导入。

「A3 故障注入」区域显示当前故障。采集启动后可以选择设备故障、无设备告警的慢 Step 或慢 Step 诊断对照，点击「注入故障」或「恢复健康」。各选项对应的数据和预期结论见[场景说明](README.md#在-a3-后台实时注入)。

### 实时告警与诊断闭环

本地规则「训练作业连续变慢（模拟）」只查询 A3 模拟数据源。每次注入建立一个独立的模拟 attempt，使用合成健康基线和三步持续异常。Exporter 将带原始时间的 Step 样本交给 Prometheus，并向 Elasticsearch 写入同一轮次的 Step 元数据。设备场景还提供阶段和 collective 证据。全作业场景发布逐 rank 耗时和角色、组标签，再以历史拓扑查候选设备。Step 8 的证据已发布且耗时超过 120 ms 后，夜莺触发告警并通过本机回调提交调查。告警值是确认步耗时，单位为毫秒，Step 编号在 `sre_step_id`。

打开该告警详情的「AI 分析」，演示版前端会为这条 A3 告警传入专用调查提示和事件 ID。先看工具轨迹是否加载 `training-slow-step`，随后是否调用 `get_alert_event_detail` 与 `analyze_fault_window`。规则诊断返回的 `execution.stages` 按实际结果列出 Prometheus、Elasticsearch、Step 基线、rank 筛查、定向阶段明细和历史拓扑查询。客户可从筛查覆盖、候选的异常 Step、节点与物理卡复核算法结果。规则调查独立于 AI 会话，可直接读取其报告；只有会话确实加载了 Skill 时才将其列为参与步骤。

点击「恢复健康」后，Exporter 先发布同工作量的健康 Step，再清除告警触发条件。夜莺恢复通知会排入独立复查，保留原报告。可用 `list_fault_investigations` 查找 `run_id=a3-live` 的任务，再用 `get_fault_investigation` 查原始报告和 `recovery_task_id`。实时回放保留单独的 Prometheus 序列与 Elasticsearch 索引 `sre-synthetic-live-training`。

首次部署本地开发规则时，使用现有工具令牌并运行 `python -m modules.simulation.src.provision_live_diagnosis "$SRE_DEMO_STATE/n9e.db"`。该命令只维护本地运行的 A3 专用规则和通知，默认使用业务组 1、`sre-topology-replay` 数据源和本机工具回调。已部署的旧回放目录可用 `--scrape-config-only` 刷新 Prometheus 配置，再重启回放 Prometheus。现场告警配置仍用常规 Webhook 接入。复查只验证模拟性能回落。

需要在后台之外登记单个场景时，可用命令行：

```bash
python -m modules.simulation.src.generate_fault_telemetry /tmp/sre-a3-tool-fixtures \
  --namespace sre-demo --case network-slow
bash modules/simulation/environment/prepare_tools.sh /tmp/sre-a3-tool-fixtures
```

用生成的 `manifest.json` 中的身份调用 `analyze_fault_window`。用同一记录的事件时间和 rank 调用 `get_training_topology`。制品保留 `synthetic` 来源标记。工具优先读取按钮生成的同身份合成样本。

## 启动与检查

```bash
bash modules/simulation/environment/start_a3.sh
```

启动入口覆盖 kind、工具服务、夜莺、Redis、CPU 指标服务、Demo Prometheus 和 Elasticsearch，以及 A3 回放 exporter、Prometheus、Elasticsearch 和本机配置后台。开发后台默认通过 `127.0.0.1:18090` 免管理令牌访问。启动脚本验证 Kubernetes Ready、工具认证和观测后端 HTTP 连通性。kind CPU 节点与 Compose 服务均使用 `unless-stopped` 恢复策略。已停止的 kind CPU 节点会被启动，现有集群数据保留。A3 回放样本默认存放在 `$SRE_DEMO_STATE/a3-replay`。配置后台的模拟开关控制回放采集，状态随回放卷保留。

如需核对 A3 场景的诊断结果，按[后端回放说明](README.md#用实际-prometheus-和-elasticsearch-跑全景回放)运行五场景回放。A5/KWOK 和使用 A5 虚拟节点的 Volcano PoC 属于历史演练，本入口只启动 A3 范围。

## 夜莺 9.4.0 升级检查

演示环境使用同版本的官方后端源码和前端归档，构建时叠加 SRE 工具、两个调查 Skill 和 A3 告警页 AI 分析入口。升级前在独立 HTTP、Redis 和 Ibex 端口上启动候选实例，并使用 SQLite 备份副本。保留当前二进制和数据库的快照，供切换失败时配套回滚。9.4.0 启动时会自动迁移数据源描述字段，回滚应使用升级前的数据库快照。

验收顺序为用户登录和告警详情、Skill 加载、SRE 工具鉴权、历史 Step 证据查询、后台注入一次间歇拖尾、夜莺回调生成调查、恢复健康后生成独立复查。使用本地测试模型可以验证 Skill、工具和诊断数据的端到端调用。交付模型仍需按客户的配置验收。

### 可视化核对拖尾筛查

实时拖尾回放由同一组模拟计时生成四条按 rank 的秒值。以下是 SREAgent 模拟指标，现场原生字段按版本和实际制品映射。

| 指标 | 模拟含义 |
| --- | --- |
| `sre_sim_rank_progress_seconds` | 从共同 Step 起点到固定同步点的输入就绪。慢卡增加的是这一段。 |
| `sre_sim_rank_sync_wait_seconds` | 同组最晚就绪加模拟同步开销，再减去本 rank 的就绪时刻。纯等待用例在全部输入已就绪后增加一个组级放行延迟。 |
| `sre_sim_rank_dataloader_blocked_seconds` | 训练线程取数阻塞。同节点共慢用例将新增耗时放在这一段。 |
| `sre_sim_rank_step_wall_seconds` | 模拟 rank 在组放行和固定后续耗时之后的完成时间。用于对照整步时长相近但就绪先后不同的情况。 |

四条时序共用 Step 锚点和 rank、角色、组标签，缺样用例同时省略它们。回放中的分组来自模拟拓扑。真实并行组来自 Trainer/通信组初始化记录，不能按机架、交换机或 SuperPoD 自动推断。筛查继续读取同步前耗时，等待作为解释对照。取数和整步耗时保留为辅助诊断样本。用 `python -m pytest -q modules/simulation/tests/test_live_diagnosis.py` 检查四类信号对齐、等待传播和候选结果。

注入「单卡间歇拖尾」，等待夜莺自动调查完成。在夜莺打开「SREAgent A3 拖尾筛查证据」，或点击诊断报告的 `rank_visualization_url` 直达对应轮次。演示后台的「在夜莺查看拖尾证据」也进入同一看板。

- 原生热力图按 Step 展示筛查偏差和样本覆盖。范围选 `all` 时，每组显示最大偏差和可比 rank 比例；选通信组后可查看逐 rank。缺样只在覆盖图显示为 0，偏差图不填零。
- 原生柱状图按 Step 展示候选同步前耗时、健康中位数、筛查偏差和实际阈值。表格保留命中结果、同组中位数、MAD 和事故时的设备绑定。
- 原生等待对照图使用同一纵轴展示首选候选与对照 rank 的同步前偏差及等待偏差。等待证据来自单独的 `sre_sim_rank_sync_wait_seconds`，不参与候选筛查。

回放发布器只读导出最近 10 份已完成的实时模拟调查。Prometheus 按轮次采集报告中的数值，夜莺按原始 Step 编号展示。诊断算法独立运行。新报告在下一个证据抓取周期内进入看板，默认 15 秒。

首次安装看板时，先启动工具服务与回放发布器，确认已有 `sre-topology-replay` 数据源，并从仓库根目录运行以下命令。数据库与回放目录使用同一套演示配置；写权限按部署身份配置。

```bash
python -m modules.topology.src.n9e_rank_dashboard "$SRE_DEMO_STATE/n9e.db" \
  --route-file "$SRE_REPLAY_DATA/live-evidence/rank-dashboard.route"
```

用生成器的 `--scrape-config-only` 更新旧回放目录的 Prometheus 配置，再让回放 Prometheus 重新加载。原有导入与故障注入继续在后台操作。
