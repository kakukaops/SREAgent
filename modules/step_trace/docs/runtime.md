# 性能故障定界

命令在仓库根目录执行。

当前规则见 [节点复核](incident-review.html) 和 [阶段证据](node-review.html)。下列历史命令用于复现，恢复演练与处置不属于节点定界交付目标。

## 训练性能故障定界原型

[HTML 开发计划与进度](../../../archive/step_trace/legacy-design/training_fault_isolation_development_plan.html) · [需求](../../../archive/step_trace/legacy-design/training_fault_isolation_requirements.html) · [技术方案](../../../archive/step_trace/legacy-design/training_fault_isolation_design.html)

用健康与慢步的 CPU worker JSONL 日志验证原型。示例以故障注入后的第 23 步作为目标。

```bash
mkdir -p ./input/fault-windows/local/sre-demo/cpu-replay/first
python -m modules.simulation.src.replay_cpu_fault healthy.jsonl delayed.jsonl --step 23 \
  --window ./input/fault-windows/local/sre-demo/cpu-replay/first/23.json
```

直接回放已归一化的窗口可使用 `python -m modules.step_trace.src.isolation.fault_isolation WINDOW.json`。合成用例用 `python -m unittest modules.step_trace.tests.test_fault_isolation` 验证。

登记窗口放在 `SRE_FAULT_WINDOW_ROOT` 下的 `cluster/namespace/run/attempt/step.json`。交付 Compose 将其指向 `./input/fault-windows`，容器只读。夜莺调用 `analyze_fault_window` 传入五个身份字段。窗口包含 `identity`、`source`、`healthy`、`steps`。训练步记录含 `step_id`、`config`、`tokens`、`stage`、`duration_ms`，可追加已核验的阶段、同次通信和事故拓扑证据。合成结构见 [回放测试](../tests/test_fault_isolation.py)。

当前版本按准确匹配的配置与 tokens 建基线。跨 rank 时钟、传输口径、路径或执行依赖没有证据时，结果保留不确定性。反事实只对明确给出的、有足够拟合精度的活动图建模，恢复只输出建议和模拟验证。

## 从观测后端构建窗口

为工具服务配置 `SRE_DIAGNOSIS_PROMETHEUS_URL` 和 `SRE_DIAGNOSIS_ELASTICSEARCH_URL`。用 `SRE_DIAGNOSIS_STEP_METRIC` 和 `SRE_DIAGNOSIS_ES_INDEX` 指定单个 Step 耗时指标与归一化证据索引。交付 Compose 默认用 `sre_training_step_duration_seconds` 和 `sre-training-evidence-v1`。A3 开发 Compose 默认用 `sre_sim_training_step_duration_seconds` 和 `sre-synthetic-training`。两个后端地址由部署环境提供，工具执行只读查询。

夜莺在告警中核实五字段身份后，给 `analyze_fault_window` 一并传入带时区的 `event_time`。它是查询截止时间，工具取此前 30 分钟内的证据。继续回放已登记窗口时省略该字段。Go 适配器和慢 Step Skill 需随夜莺版本一起更新。

- Prometheus 的 Step 耗时单位为秒。标签包含 `cluster_id`、`namespace`、`run_id`、`attempt_id` 和 `source`。工具按原始样本时间毫秒值与 ES 的 Step 事件进行精确匹配。现场采集链路需要保证两边共享 Step 时间锚点。
- ES 记录保留相同身份及 `step_id`。身份字段和 `kind` 使用可精确查询的 `.keyword` 字段，`@timestamp` 为日期。每步有一条 `kind=step`，含 `baseline`、`completed`、`expected_ranks`、`config`、`tokens` 和 `stage`。同一步的 `rank_phase`、`collective`、`execution_graph` 使用同一时间锚点。模拟源使用 `source=synthetic` 和 `cluster_id=synthetic-a3`，现场源使用 `source=customer_observed`。可参考最新版模拟生成器的 Bulk 记录。
- 历史拓扑按目标 Step 的事件时刻读取。绑定缺失、歧义或与日志中的设备身份冲突时，覆盖信息列出无法核验的 rank。耗时缺报或冲突时保留空值，重复或身份冲突的记录返回 `invalid_evidence`。只有截止时间内与目标事故 Step 明确关联的 `restart` 事件才可用于恢复验证。
- 现场来源 `customer_observed` 的通信候选需要同一 `collective` 记录提供 `verified_paths` 和可回查的 `path_evidence_ref`。工具与事故时拓扑的共享路径求交。只有拓扑、布线或组成员时，仍可判定通信耗时偏离，路径保持未知。

## 候选资源旁证

定界后，按候选的阶段和事故时绑定匹配下列 Prometheus 指标。配置项 `SRE_DIAGNOSIS_RESOURCE_PREFIX` 默认为现场 `sre_`、A3 模拟 `sre_sim_`。指标沿用 Step 耗时的五个范围标签和时间锚点。

| 阶段 | 指标后缀 | 资源标签 |
| --- | --- | --- |
| 计算 | `npu_clock_hertz`、`npu_temperature_celsius` | `node` 和 `device` |
| 主机 | `host_cpu_psi_ratio`、`host_cpu_throttled_ratio` | `node` |
| 数据 | `storage_io_latency_seconds`、`storage_retries_total` | `node` |
| 通信 | `network_ecn_marks_total`、`network_pfc_pause_total`、`network_retransmits_total` | 拓扑核验的 `switch` 和 `port`，或主机侧 `node` 和 `port`，且该绑定只对应通信组唯一的已核验共享路径 |

每项至少需要 3 个相同配置、tokens 和阶段的健康样本。使用健康中位数作基准，变化需超过该指标的绝对阈值、健康中位数的 20% 和基线波动范围。计数器按相邻 Step 的增量计算每秒速率，跳步、重复样本和计数器回退会使对应区间不可用。设备映射或旁证缺失时保留时序候选。

报告优先排列有旁证支持的候选，其次是只有时序证据的候选，最后是存在反向指标的候选。每项旁证带资源、采样时间、事故值、健康中位数和样本数。置信状态是基于规则的证据标记。只有可信活动图产出了反事实收益时，才估算候选恢复后剩余的额外耗时。

### A3 原生 NPU 指标

生成事故时拓扑时，可在已核验的物理设备绑定中补充 `node_uid` 和 `exporter_vdie_id`，分别来源于 Kubernetes Node UID 和 NPU Exporter 的 `vdie_id`。两者必须由现场资产盘点和分配证据关联到正确物理 Die。Prometheus 抓取为 exporter 样本添加 `cluster_id`、`node_uid`，保留原生 `vdie_id` 和时间戳。这里的 `node_uid` 需要采集侧配置，Exporter 的 `id` 不参与关联。

对具备该绑定的计算候选，工具查询 `npu_chip_info_aicore_current_freq` 和 `npu_chip_info_temperature`，分别以 MHz 和摄氏度读取；频率转换为 Hz。每个 Step 取不晚于 Step 完成、至多早 15 秒的最近样本。健康对照要求至少 3 个不同采集时刻，且所有样本都处于事故绑定的有效期内。

### 主机、存储和网络

- PSI 用 `node_pressure_cpu_waiting_seconds_total` 的区间速率，容器限流用 cAdvisor 受限周期与总周期的增量比。cAdvisor 的 `id` 通过容器实例绑定的 `container_cgroup_id` 关联。
- 读延迟用 `node_disk_read_time_seconds_total` 除以 `node_disk_reads_completed_total` 的同区间增量。只有卷到块设备的映射已核实时才填写 `storage_device`。无读操作、计数器回退或不同区间均不参与对比。
- RoCE 保留端点 RX ECN、TX/RX PFC 和 TX 重传。灵衢用已绑定的 `hccs_link` 对应本地 CRC 计数。两类旁证分别匹配 collective 的 `transport`。交换机值通过资产 `switch_uid`、面板口、光通道及网络平面关联，所用指标由现场型号和固件的解码字段映射。项目提供 `python -m modules.observability.src.a3_switch_telemetry MAPPING.json DECODED.ndjson`。新版模拟目录中可以找到两个文件的样例，真实的 Telemetry 解码和字段路径由设备型号决定。
- CANN、HCCL 和 VRP 日志可用 `python -m modules.observability.src.a3_native_logs SOURCE.json RAW.log OUT.bulk.ndjson` 转换。来源元数据记录采集时间、时区及设备身份。导入 `SRE_DIAGNOSIS_DEVICE_EVENT_INDEX` 指定的索引，默认 `sre-a3-device-evidence-v1`。诊断使用 Step 前 15 秒内可与事故绑定核对的事件，返回原始记录位置。HCCL `userRank` 保留组内语义，日志只作资源旁证。

### 历史绑定采集与导入

`python -m modules.topology.src.import_rank_snapshots REGISTRY SNAPSHOT.json` 导入单份快照，也可加 `--poll-seconds 10` 消费按时间排序的目录。已有版本可重复导入。输入格式参考模拟输出的 `rank-snapshots/`，必须声明完整的预期 rank。导入器核对 Workload UID、运行 Pod 的实际分配、节点 UID、RankTable 和设备盘点，并在换绑时结束旧绑定的有效期。设备盘点每行以 `node_uid + device_id` 标识芯片，`allocation_token` 对应 `huawei.com/AscendReal` 中的实际分配值。

现场也可以运行 `python -m modules.topology.src.import_rank_snapshots REGISTRY CAPTURE.json --capture --poll-seconds 10`，使用只读 kubeconfig 定期读取对象。配置沿用快照的 `identity`、`expected_ranks` 等字段，并提供 `workload_resource`、`workload_name`、`pod_selector`、`inventory_file` 和可选的 `rank_configmap` 或 `rank_table_file`。配置 `container_name` 时，用 Pod 的容器 ID 连接配置中已核实的 `cgroups` 映射。快于轮询周期的变化需由现场 watch 或调度事件生产者保存快照。ConfigMap 方式要求能验证工作负载归属。

采集配置可加 `fabric_links_file`，指向当前双端库存的 NDJSON。离线快照使用内嵌的 `fabric_links`。设备清单逐行按从 NPU 端口出发的顺序列出 `fabric_link_ids`。工具核对起点 Node UID、链路连续性、网络平面和证据端口，同一快照内同一端口不能有多个物理对端。完整现场字段与验收步骤见 [计算与网络连线交付](../../../deploy/docs/%E6%98%87%E8%85%BE%E8%AE%AD%E7%BB%83%E6%85%A2%20Step%20%E7%8E%B0%E5%9C%BA%E5%AF%B9%E6%8E%A5%E4%B8%8E%E9%AA%8C%E6%94%B6%E6%8C%87%E5%8D%97.md#8-计算服务器与网络连线交付)。

## 结论级验收门禁

以诊断报告为验收入口。每项结论要能沿作业身份、事故时间和资源身份回到原始证据，失败样本应产生约定的降级状态。新增结论或启用新数据源时，同步更新下表、样本及断言。下面的后端门禁会发现生成场景和覆盖矩阵不一致的情况。

| 报告结论 | 必须可回查 | 回归负例 | 模拟验证之后仍需现场补证 |
| --- | --- | --- | --- |
| 同工作量下出现持续慢步 | Step 耗时原始指标、同轮次训练事件、配置、tokens、阶段和健康样本 | 单步波动、工作量变化、checkpoint、停步、缺报和跨轮次查询 | 实际框架的有效工作量口径与事件时钟 |
| 计算、主机或存储候选 | 阶段偏离或成员晚到、事故时设备绑定、对应原生指标与样本时间 | 错设备、过期样本、样本不足、反向信号、计数器复位 | 实际原生标签、采样周期、存储卷映射及健康样本覆盖 |
| 通信异常与路径 | 同次 collective、受影响 rank、双端连线、端口信号及日志原文位置 | 缺时钟、成员或传输时间；缺链、到期、链条不匹配、只有物理邻接 | 现场交换机原生口径、同次流或路由证据 |
| 历史重调度与恢复 | 事故时绑定、换绑后绑定、同工作量续训观测 | 换绑后查旧事故、恢复证据晚于查询截止、工作量不可比 | 现场快照覆盖、checkpoint 与调度器原始记录 |
| 拟合后预计收益 | 可信依赖图及图拟合误差 | 拟合失败时不输出收益 | 真实作业活动图和人工复核样本 |

使用 [模拟数据导入包](../../simulation/docs/README.md#生成全指标模拟回放集) 准备隔离后端后运行：

```bash
python -m modules.simulation.src.diagnosis_acceptance /tmp/sre-fault-dataset \
  --prometheus "${LAB_PROM_URL:?请指定隔离实验库}" --elasticsearch "${LAB_ES_URL:?请指定隔离实验库}"
```

门禁使用实际观测窗口读取入口和历史拓扑查询，对 19 个场景做结论检查。它另外查询 5 个错误关联或缺失用例，通过临时拓扑副本注入错设备、缺链、链路过期，并用错误轮次与提前截止查询验证隔离。门禁只读访问后端，失败返回非零退出码并说明哪条结论或证据出现断点。需要匹配隔离测试索引时传入 `--training-index` 和 `--device-index`。普通 Python 回归覆盖其它模拟负例，真集群验收结果单独记录。

## 告警调查与巡检

工具服务使用同一个 SQLite 状态卷保存调查。HTTP 接口沿用工具服务的 Bearer token。夜莺 v9.4 的单条 Webhook 指向 `POST /tools/submit_nightingale_fault_alert`，并在请求头配置该 token。事件的 `tags_map` 提供 `cluster_id`、`namespace`、`run_id` 和 `attempt_id`，`annotations.sre_step_id` 提供已核实的 Step，兼容 `annotations_json`。触发时用 `trigger_time` 作调查查询截止，恢复时用 `recover_time` 发起一条独立复查。用 `hash` 和 `first_trigger_time` 匹配同一次告警。回调通道使用单条发送，原生接口入队成功返回 HTTP 200 兼容通知媒介。

其他告警源走 `POST /tools/submit_fault_alert`，请求体提供训练身份、`fingerprint`、带时区的 `starts_at` 和 `status`。`firing` 需要五个身份字段。传 `event_time` 查询观测后端，省略该字段读取登记窗口。后续用 `resolved`、同一指纹、开始时间及 `ends_at` 关联原任务。采用观测后端的告警会返回 `recovery_task_id`，保留原调查结果。恢复通知仅记录告警状态，性能是否恢复由后续证据决定。

用 `POST /tools/get_fault_investigation` 提供 `task_id` 查询状态和报告，用 `POST /tools/list_fault_investigations` 提供空对象查看最近 20 条。首次入队即返回 HTTP 202。每服务实例有两个后台工作线程；暂时无法访问后端最多重试至三次。任务处理中途重启后，租约过期可重新领取。

A3 开发环境每五分钟巡检后台按钮生成的模拟清单。可通过 `SRE_FAULT_PATROL_INTERVAL_SECONDS` 调整周期。现场按需配置 `SRE_FAULT_PATROL_MANIFEST` 指向工具容器可读的清单，结构为 `{"cases":[{"identity": {...}, "use_observed": true, "event_time": "..."}]}`。由训练侧更新近期 Step 和时间；同一巡检周期内同一身份只调度一次。已结束的巡检任务保留七天，告警任务保留在同一状态卷。

恢复复查仍是只读链路。已有证据表明 checkpoint 和资源条件通过，并能验证同工作量续训时，以 90% 的额外耗时恢复比例作为模拟判据；低于该值时报告建议回退到最近有效 checkpoint。缺审批或不可比时记录人工复核或等待补证。模拟结果不调用调度接口。

运行本地闭环测试可用 `python -m unittest modules.step_trace.tests.test_investigations -v`。现场测量协议见 [昇腾慢 Step 现场验收](../../../deploy/docs/%E6%98%87%E8%85%BE%E8%AE%AD%E7%BB%83%E6%85%A2%20Step%20%E7%8E%B0%E5%9C%BA%E5%AF%B9%E6%8E%A5%E4%B8%8E%E9%AA%8C%E6%94%B6%E6%8C%87%E5%8D%97.md)。

## 无设备告警的全作业慢 Step 筛查

原有 `analyze_fault_window` 入口先确认同配置、tokens 和训练阶段的连续慢 Step。目标 Step 有 `rank_layout` 时，工具按同一作业和轮次一次查询 rank 同步前耗时。数据契约如下。

- Prometheus 使用 `sre_rank_progress_seconds`，模拟使用 `sre_sim_rank_progress_seconds`。样本由训练计时端按 rank 记录固定同步点前的耗时，单位为秒，和 Step 事件使用同一毫秒时间锚点。标签沿用 Step 的五个范围标签，再加 `rank`、`role` 和 `group_id`。训练计时与并行策略配置提供这些字段。同步后等待耗时不参与筛查。
- Elasticsearch 的目标 Step 提供 `expected_ranks` 和 `rank_layout`。后者按 `role`、`group_id` 列出 `members` 整数数组，合计覆盖本次作业的全部 rank，每个 rank 出现一次。角色和组必须在所用基线与慢步区间内语义一致。并行策略或训练计时口径改变时生成新的 `config`，重启换轮次时更新 `attempt_id`。
- 阶段明细可保存在同索引的 `kind=rank_phase_detail` 事件中。使用数字 `rank`、可精确查询的 `step_id.keyword` 和相同的 Step 时间锚点。沿用 `rank_phase` 的阶段字段，可附历史绑定中的 `node`、`physical_npu` 和 `pod_uid` 做交叉核验。这类明细只在出现候选后按目标 Step 和候选 rank 查询。

算法先用各 rank 至少五个同工作量的健康样本算自身中位数，再用同角色同组的变化中位数和 MAD 对照。候选至少在两个慢 Step 同时超过自身基线与同组变化，最小偏差为 5 ms 和 3%，并需超过同组波动阈值。每次组对照至少有八个样本且覆盖 90% 组成员。其他组缺样时保留已达标组的候选。初筛中有 rank 未完成两次比较时，整体范围标为 `partial`，阻止整单交接。

`diagnosis.rank_screening` 报告覆盖率、命中的慢 Step 和缺证组摘要。短名单最多展示八个候选，观测流程最多展开 32 个。历史拓扑将候选映射到事故时节点和物理卡。仅有耗时的候选标记为 `pre_sync_regression`，恢复状态保持待补证。若更细的阶段或资源证据存在，则沿用现有归因规则。全体同步变慢、纯等待、缺样或采集身份冲突均可能保留局部原因未知。现场应采集健康样本以校准阈值，并验证训练框架可稳定提供同步前计时及角色、组标签。
