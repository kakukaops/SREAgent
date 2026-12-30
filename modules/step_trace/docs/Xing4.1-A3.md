# Xing4.1 在昇腾 A3 上的训练故障指标与节点定界

此页保留历史采集清单及复现说明。当前上线边界见[采集决策](collection-plan.html)，节点判定见[当前验收](incident-review.html)。历史处置建议不属于本模块交付。


面向 MindSpore 训练值班人员。沿用[现场调研中的方案 C](https://chatgpt.com/share/6b235047-23fc-83e8-b762-d6e2a30d701f)，目标是把慢 Step 缩小到可复查的设备、主机或共享链路，保留暂时无法定界的情况。本文没有客户原始样本。公开模型支持的框架、论文采用的策略及客户镜像实际启用的功能需要分别核验。

**最小可用路径**是全作业进度、同组同次输入就绪、每个 rank 的工作量和当时的设备绑定。仅有这些可以筛查迟到成员。需要判断是否更换机器时，增加前序依赖、本地阶段偏差、同机与异机对照及独立硬件证据。硬故障、无进度和慢步分别调查，不等到作业超时才取证。

## 生产准入清单

**低开销是指标准入的前提。生产期间不启用重度 Profiling，包括故障窗口。** 下方四层字典说明各项证据的语义和可能来源。具体上线范围以本清单为准。默认只读已有信号，新增探针在同类测试作业验证前关闭。

| 优先级与场景 | 最小字段 | 频率、粒度与成本控制 | 缺失时怎么办 |
|---|---|---|---|
| P0 进度与吞吐 | Step、成功更新、elapsed、分母、有效 tokens、overflow、阶段、最后成功时间 | 复用原有日志周期，采集端按作业聚合。仅有均值就保留窗口边界 | 能判慢或停步，无法还原单步 |
| P0 拓扑与负载 | 成员、角色、物理绑定、Expert 与 Owner 归属、累积和重算配置 | 读取启动记录和调度快照，仅变更时更新。动态路由只用已有计数 | 无组信息不比较 rank，无绑定不指向节点 |
| P0 设施与采集质量 | NPU 健康、频率、错误，CPU 限流、存储时延、网络错误及拥塞，覆盖率、新鲜度 | 沿用现有 Exporter 和网管周期，在采集端算增量。避免每个 rank 单独查询主机与交换机 | 缺失与零分开，缺路径不归因端口 |
| P1 同组慢成员筛查 | progress_ms、data_block_ms、实际工作量、样本身份 | 先复用已有点。若需新增，每个采样 Step 只选一个目标组内的同一操作，复用 Step 起点和最后写入事件。主机异步读取，保留同角色健康基线 | 缺设备起点或输入边界时仅显示 Host 阶段，禁止拿通信总耗时替代 |
| P1 等待与负载复核 | need_ms、release_ms、upstream_wait_ms、expert_tokens、DSA 分块、Owner 角色 | 仅在已有事件或预算内的固定采样点取值。优先复用路由统计，禁止逐层逐专家导出张量 | 缺依赖就只报告晚到候选，缺工作量就不进行节点归因 |
| 离线补证 | Kernel、HCCL 小任务、Notify Wait、逐流传输、完整 Timeline | 仅解析已有制品。生产不开启全量跟踪，不要求客户为验收补采 | 无制品仍可完成轻量验收 |

**试点采样建议，尚未实测。** 在同类测试任务上先试每 20 个逻辑更新共同采 1 步，固定组、固定桶、固定微批。组内各进程用相同的更新编号和偏移在本地决定，不能用各自随机数或增加通信。每个命中 rank 最多新增 4 个设备事件，分别为 Step 起点、输入就绪、既有消费者等待前后。已有等价点直接复用。若缺测需另外追查上游，在另一轮抽样中替换观察点，不能将不同步拼成同一条因果链。该方案要求框架可在实际流安放标记；做不到时只用 P0。

例如一个 64 人组每分钟 60 次更新，按上述计划每分钟共 192 条记录，至多 768 次事件记录。按每条 256 字节估算，原始载荷 48 KiB/分钟，另计序列化、传输、事件池与索引。全组共用同一个采样计划，不为每个 rank 写逐桶 Prometheus 序列。按固定容量复用事件和内存队列，满时丢样并计数，训练线程不等采集器。故障时先读取已有缓存，不自动提高采样率。

**收益与代价。** 每 20 步采 1 步可能漏掉短暂故障。连续 3 个慢步最多命中 1 个样本，达不到现有筛查要求的 2 个异常样本。不能把未命中解释成健康。仅在预算允许且确有需要时，测试每 40 步连续采 2 步的等平均频率方案，评估峰值扰动和固定周期偏差。长期运行按采样轮次统一调整偏移。未取得可比基线时保留证据不足。

**开销验收。** 在相同镜像、拓扑、负载和暖机条件下交替运行关闭和开启组，分开比较被抽样步与全部步。记录有效吞吐损失 (1−开启吞吐/关闭吞吐)、Step P50/P99 增幅、CPU、HBM、输出字节、队列峰值和丢样。预先与客户确认各项预算，基线抖动过大、未验证或超预算时不启用新增点。运行中超预算先关新增点，回到已有日志和设施信号。通过功能测试不能证明开销达标。

## 1　把四层数据接起来

| 层 | 运维问题 | 常态记录 | 异常时补充 | 缺失时结论上限 |
|---|---|---|---|---|
| L0 作业与负载 | 同样的工作是否慢了 | 更新进度、有效吞吐、回调分母、工作量、训练阶段 | 路由、分块、优化器分工 | 只报告日志窗口变化 |
| L1 rank | 谁的哪段工作先偏离 | 全组一致抽样，取数、输入就绪、阶段边界、Step 完成 | 上游、消费等待、计算流事件 | 只报告迟到成员 |
| L2 通信 | 在等输入、等设备还是执行通信 | 组成员、操作序号、状态、可用的设备区间 | API、任务、通知、传输与重执行 | 只报告受影响通信组 |
| L3 设施 | 能否落到主机、卡或链路 | K8s 分配、设备健康、Host、存储、HCCS 和 RoCE 双端信号 | 故障时转发、切路、对照组、故障日志 | 只列候选故障域 |

下表中小写字段为建议的内部事件键。原生字段、采集方式单列。一个字段有公开接口并不代表客户已开启。优先查现有产物，其次用框架开关，最后在执行框架补事件。所有成本等级都要在同负载压测窗口验证。

### L0　先控制工作量

| 事件字段及单位 | 来源和获取方式 | 使用限制 |
|---|---|---|
| step_id、callback_ms、updates、per_step_ms、last_success_ts | 查实际 Trainer 打印位置。MindFormers MFLossMonitor 输出 per_step_time，另取回调开始结束、dataset_sink_mode、batch_num、initial_step、overflow、实际更新计数 | 下沉分支会除以 batch_num。多步均值只作为窗口，不能填到每个 Step。区分尝试、跳过和成功 |
| valid_tokens、padded_tokens、seq_bucket、microbatch、accumulation、tokens_per_s | Dataset/批构造处读取掩码统计和配置，按更新窗口去掉副本重复计数。吞吐为有效 token 总量除以同窗墙钟秒数 | 分开预训练、微调、长上下文、编译、恢复、评估和保存。固定并行布局与数据版本 |
| expert_tokens、expert_id、expert_rank、dispatch_bytes、combine_bytes | 先查 MindFormers 的 moe_monitor 输出 tpe。由路由或 EP 初始化记录关联 layer、微批、专家归属。缺收发量时从路由分配元数据补 | 确认 tpe 是局部、全局还是复制后的计数，按实际目的 rank 聚合。保留专家最大值/均值和 rank 最大值/均值，均值为零留空 |
| muon_owner、matrix_shape、matrix_count、muon_compute_ms、redistribute_ms | 从分布式优化器的矩阵分配表和重分配事件导出 Owner、形状、分组和版本。用设备事件区分收集、正交化、回传 | 只对启用 Muon 的步骤比较同职责、同矩阵规模。Owner 慢不能直接判坏卡 |
| dsa_bucket、query_blocks、kv_window、indexer_ms、recompute | 从有效配置和注意力调度器记录分块、有效 KV 范围、稀疏策略、重算分支。必要时单独记录 Indexer 及辅助反向 | 只在启用对应路径时要求。相同 token 数也可能有不同工作量。不能把辅助反向当成主干反向起点 |
| loss、global_norm、loss_scale、overflow、skipped_updates | 复用训练日志和更新状态 | 数值异常旁路告警，不能用 Loss 波动直接定位物理节点 |

[模型卡](https://huggingface.co/XingChen-AGI/Xing4.1-Preview-MindSpore)给出 MindFormers 训练入口。[训练报告 §3、§5](https://arxiv.org/html/2611.22115v2#S3)说明分层通信、Muon、重计算、长序列和 CPU 亲和性。[回调源码](https://www.mindspore.cn/mindformers/docs/en/master/_modules/mindformers/core/callback/callback.html)是公开 master 示例。

在支持此配置的 [MindFormers 监控实现](https://www.mindspore.cn/mindformers/docs/en/master/feature/monitor.html)上可试以下片段。先选真实 MoE 层号，在两个同组进程检查是否输出 tpe 和微步编号。间隔按微步，不能默认等于优化器更新次数。

```yaml
monitor:
  moe_monitor:
    save_tokens_per_expert_interval: 10
    target_layers: [5, 10]
```

如果该训练入口没有注册此监控，优先让框架团队导出已有路由统计，避免逐专家同步读回 NPU。配置阶段记录真实层号、Owner 表及分组世代，运行期间仅在变化时更新。

### L1　筛出先慢的工作

| 字段 | 从哪里取 | 判读 |
|---|---|---|
| data_block_ms、queue_empty_ms、h2d_ms | 训练线程请求到可用、预取队列、拷贝流事件。TaskD DataLoader 先核对边界 | 后台读盘时间和训练阻塞分列。下沉模式核验设备取数 |
| fwd_ms、bwd_ms、recompute_ms、optimizer_ms、checkpoint_ms | Trainer 的现有事件、TaskD 支持的标记、实际生产流首尾 Event | 记录每段是否包含依赖等待。异步保存另记后台完成与等待，不把并发区间相加 |
| progress_ms、ready_ms、error_ms | 对同一次操作，前者是本 rank 设备 Step 起点至输入最后写完的正耗时，后两项为已对时的输入时刻与误差上界 | 本地耗时用于离群筛查。只有全组时钟可信且最晚成员下界高于其他所有上界才报告唯一最晚者 |
| upstream_wait_ms、compute_ms | 前序结果依赖的等待区间、本地生产设备活动。最好按同阶段活动区间并集统计 | 上游等待先升则回查上一组。无依赖证据即使本地阶段增长也不能当成纯计算 |
| need_ms、release_ms、dependency_wait_ms | 消费流到达既有等待点与依赖通过。单一依赖成立时取差 | 只说明消费受阻。peer 就绪差、Notify Wait 和 Step 可节省时间不能互换 |
| step_wall_ms、sample_coverage、sample_age_s、drop_count | 框架完成边界、计划组成员和采集器自监控 | 先区别进度停滞和采集断流。缺样记未知，保留最后一次成功时间 |

[MindCluster 动态打点](https://www.hiascend.com/document/detail/zh/mindcluster/72rc1/clustersched/dlug/dl_resume_112.html)的 FP 在该版只列 PyTorch 单算子，CommunicationOperator 不宜默认常开。缺点时用 [MindSpore Event](https://www.mindspore.cn/docs/en/r2.5.0/api_python/runtime/mindspore.runtime.Event.html) 在真实流记录，延迟 query 后取 elapsed_time。Event 的毫秒差不提供跨卡绝对时间。图模式先验证落点，禁止为计时新增逐桶全局同步。详见[逐 rank 打点字典](../../../deploy/docs/A3-rank-timing.md)。

### L2　每个操作的输入都不同

| 操作 | 生产端就绪 | 消费端 | 先查什么 |
|---|---|---|---|
| 参数 AllGather | 参数分片更新、搬运完成 | 本层前向或重算 | 预取是否太晚，哪层首次暴露等待 |
| 梯度 ReduceScatter | 该参数本轮梯度完成 | 连续梯度缓冲区对应分片 | 同层反向、重算和前序依赖 |
| 跨超节点融合 AllReduce | 本次融合范围内所需 RS 输出均可读 | 梯度处理或更新 | 是否继承域内延迟。公开优化路径直接写连续缓冲区，无需假设额外打包 |
| EP 分发和回传 | 路由结果与专家输出分别就绪 | 专家计算和结果合并 | 两个方向分别比较，确认实际是否采用融合实现 |
| Muon 收集/回传、PP 收发、CP 分块交换 | 对应矩阵、激活、梯度或 KV 块写完 | 对端对应的消费者 | 按实际实现记录源、目的、方向、矩阵或块编号 |

**拆开六段时间。** Host API 入口到返回、内部任务下发、设备前置依赖、集合通信活动、通知等待和传输片段各自记录。前三项可以交叠，后两项可能嵌套在集合通信中。只有明确内部打点才能叫下发耗时，API 结束到设备开工的差值可能包含排队，甚至为负。

| 能力 | 已有字段与获取方式 | 生产使用边界 |
|---|---|---|
| [MindSpore 2.9 THM](https://www.mindspore.cn/docs/en/r2.9.0/api_python/env_var_list.html) | 启动前按版本配置 MS_ENABLE_THM 中 HCCL_WATCHDOG 和 HCCL_STATUS_SAVE，可另设 HCCL_STATUS_SAVE_CONFIG 指向路径和间隔配置 | 用于卡住、超时和最后进度。状态保存默认关闭，未另配时启用后的默认保存间隔为 30 秒。图模式核实 Ascend 与 JIT O0/O1 限制，不能还原毫秒级等待 |
| [msPTI HcclData](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msPTI/docs/en/api_reference/python_api/context/HcclData.md) | HcclMonitor.start 回调的 start/end 为设备 ns，另有 device_id、stream_id、name、comm_name、bandwidth | 是公开的算子级采集入口，需接入、试采与评估开销。零时间戳留空。没有直接提供对端迟到原因 |
| [msMonitor](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/advanced_features/monitor_feature.md) | 只读已有 Marker、Communication、API 和 Kernel 明细 | 按本进程 Correlation ID 配对并标注单位。不能据此跨进程连接同次通信 |
| [MindSpore Profiler](https://www.mindspore.cn/docs/en/r2.5.0/model_train/optimize/profiler.html) | 已有导出先读 ASCEND_PROFILER_OUTPUT/step_trace_time.csv，核对每迭代计算和通信统计 | 先读版本与表头，属于 Profiling 产物。聚合值不能标定某个 peer |
| [HCOMM 源码变更](https://gitcode.com/cann/hcomm/pull/4726) | HcclCommProfiling、DfxProfilingHandler、DfxProfilingReporter、动态加载 libprofapi.so 是排查入口 | PR 不能证明客户 A3 的 AI CPU 执行分支已接通。需按客户 CANN tag、展开模式、设备和导出结果验证。没有证据保证常驻 Notify Wait 全量低开销 |

#### 已有 msProf 导出如何验收

按 [MindStudio 26.2 DB 字段参考](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/msProf/docs/en/user_guide/profile_data_file_references_db.md)，在同一份导出内操作。先检查采集参数与各表覆盖，通信小任务需要相应的 hccl、ascendcl、task-time 配置，task-time=l0 时不能依赖该明细。

| 表 | 核对字段和动作 |
|---|---|
| CANN_API | globalTid、name、connectionId、startNs、endNs。用进程、时间与连接上下文核对 Host 关联，防止一对多重复统计 |
| COMMUNICATION_OP | opId、groupName、opType、algType、deviceId、connectionId、count、dataType、retry、relay。comm_ms=(endNs−startNs)/1e6。retry、relay 分别查重传和借轨 |
| COMMUNICATION_TASK_INFO | opId、groupName 对大算子，globalTaskId 对 TASK。保留 timestampNs、taskType、notifyId、planeId、srcRank、dstRank、transportType、linkType、size、rdmaType |
| TASK、STRING_IDS | 从 TASK 查设备及起止，检查 ID 复用。STRING_IDS 解码名称，链路及传输类型按对应枚举表解码，不能跨 DB 比较整数 ID |

先按任务类型确认真正的等待记录，再在同一流与操作内算等待区间并集。跨流相加是工作量，不能解释为墙钟。只有 notifyId 没有结束时间时保留未知。通信 count 的逻辑元素量、任务 size 字节数和物理口字节计数分别存放。

### L3　用独立证据验证节点

| 观察对象 | 采集位置及指标 | 现场对照 |
|---|---|---|
| 设备 | NPU Exporter、驱动、BMC 的健康、错误码、ECC、温度、频率、功耗、HBM、AI Core 利用率 | 同 SKU、相同计算阶段。利用率低也可能是在等数据 |
| 主机和存储 | node_exporter、cgroup、调度绑定、客户端日志。CPU throttling、PSI、NUMA、亲和、读写延迟、队列和重试 | 同机多卡、同一数据分片、同一挂载点分别对照，排除共享存储瓶颈 |
| HCCS | npu_chip_info_hccs_statistic_info_tx_cnt_X、rx_cnt_X、crc_err_cnt_X（后两项沿用同前缀），双端链路、光功率及背压 | TX/RX 单位为 flit。按机型选择 X。Atlas 900 A3 为 1–7，9000 A3 为 2–7。采集失败的 −1 不能当健康零 |
| RoCE | hccn_tool 及交换侧按方向核对 roce_ecn_db_num、roce_tx_cnp_pkt_num、roce_rx_cnp_pkt_num、roce_new_pkt_rty_num、PFC、出口队列 | 比同一窗口增量，跨重启重设基线。ECMP/借轨下需流级证据，LLDP 仅证明邻接 |

参见 [MindCluster 7.3 Prometheus 指标](https://www.hiascend.com/document/detail/en/mindcluster/730/clustersched/schedulingug/dlug_api_004.html)、[A3 HCCN 统计](https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html)与[拓扑构建指南](../../topology/docs/A3-diagnosis-topology.md)。设备编号必须沿故障时刻的 run、attempt、Pod UID、Node UID、Device、Die、网卡和双端端口追溯。保留历史版本，不能用今天的分配解释昨天的 rank。

## 2　让现场交付可验证

### 常态与短窗分工

1. 作业启动时归档生效配置、分组有序成员、Expert 与 Owner 映射、硬件分配、时钟来源。重调度、组重建或角色变化即切换版本。
2. 常态保存作业进度、工作量、设备健康和采集质量。对所有成员使用相同的抽样计划。按操作类别和角色聚合次数、分位数、缺样率。轮次、步号、微批、桶、逐专家和逐连接明细放事件，不做常驻 Prometheus 标签。
3. 延迟告警时保留前后窗口。若已接入事件缓存，按每秒事件数 × 每条字节 × 保留秒数估算每进程空间，记录覆盖和丢弃数。未预采集的历史不能事后重建。生产仅依靠已有日志与已验证的轻量信号，仍缺字段就降低结论级别。
4. 在同负载分别测关闭、基础监控、抽样 Event的有效吞吐、P50/P99、CPU、HBM、磁盘、丢样和时间误差。由现场约定预算。压力测试留在隔离后的维护环境。

### 工具一　同组输入与负载验收

在仓库根目录执行。示例是 8 个 rank 的独立测试窗口，使用现有 rank_screening 筛查逻辑。命令不依赖 NPU，不写夜莺、Prometheus 或训练进程。

```bash
python3 -m modules.step_trace.lab.xing.xing_window --example > /tmp/xing-window.json
python3 -m modules.step_trace.lab.xing.xing_window /tmp/xing-window.json
```

| JSON 区域 | 合同 |
|---|---|
| scope | 一份文件只包含同一配置、同一轮次、同一组及世代、同一角色、同一微批/层/桶/操作相对序号和消息规格。anchor 固定 device_step_begin。跨组依赖分文件调查。不能将交换机下所有设备当作训练组 |
| nodes | 全组预期全局 rank 字符串到故障时刻 Node UID 的映射。由拓扑快照提供，不能从实际上报成员反推 |
| steps | 先 healthy 后 incident，递增 step_id 和 timestamp_ms（统一的 Step 事件索引，不能拿来算设备就绪差）。updates 必须为 1，间隔平均应回到 L0 |
| rows | 一行一个 rank。需 valid_tokens、seq_bucket、expert_tokens、muon_owner、dsa_bucket、recompute 及 progress_ms。每个 rank 与自己的健康工作量严格匹配。已确认不适用填 na，未知留空。工作量频繁变化先分层构造可比窗口 |
| 可选证据 | ready_ms 需全组共同时间原点并提供 error_ms。need_ms、release_ms 使用同域，只有 single_dependency 为真才算消费等待。data_block_ms、upstream_wait_ms、compute_ms、comm_ms 有足够基线时给出增量 |

筛查至少 5 个健康样本、2 个异常步、每组至少 8 人且满足 90% 覆盖。小组只保留观察值，不放宽门槛。保留既有相对偏差和 5 ms 绝对门槛，离线 review 另列至少两次增加 5 ms 的阶段，均为筛查参数，未对客户标定。全组同幅变慢应回查 L0，不能因没有离群者宣布健康。

示例中 rank 3 的输入连续晚 20 ms，取数阻塞从 4 增到 24 ms。其自身消费等待 10 ms，其他成员等待 30 ms。shortlist 指向 node-3，review 提示查数据供给。若改为上游等待增加 20 ms，upstream_check_required 提示回查上一组。verified_last_ready 只验证时间顺序，空列表可能是误差重叠或缺样。任何结果都不触发隔离。

### 工具二　已有 msProf SQLite 导出的字段验收

```bash
python3 -m modules.profiling.src.msprof_audit /path/to/msprof.db
```

在离线副本上只读运行，扫描大表可能产生较大 I/O。检查主字段 missing、可选字段 optional_present、rows 和有效时间区间。mean_interval_ms 为表级粗略校验，混合算法的均值不用作性能基线。unique_task_matches 要求同组和 opId 唯一，并严格匹配设备、globalTaskId 和起点。该保守校验可能漏掉异步时间戳有偏差的记录。unresolved_tasks 包括重复 ID 或边界不符，不能算作无等待。表不全时不输出匹配数。工具不执行 HCCL，不会自动重建 Notify 因果。

### 系统当前边界与值班动作

| 观察结果 | 允许的结论和下一步 |
|---|---|
| per_step_time 升高，分母未知 | 回调区间回归，核实成功更新计数和同步边界 |
| tpe、DSA 或 Owner 发生变化 | 负载不可比，先分层重算，保留工作量异常 |
| 相同工作量，单 rank 反复迟到，上游未知 | 迟到候选，沿依赖向前追。不能按排名驱逐 |
| 本地阶段反复退化，上游正常，同一物理设备有同期错误或独立对照复现 | 提交设备或主机隔离复核，附原始证据和影响范围。交平台确认检查点、替代资源和协调恢复能力 |
| 多节点同一链路异常，输入基本同时就绪 | 先交网络侧确认实际使用路径，避免批量逐出计算节点 |
| 只有等待增加、进度停止或监控断流 | 分别查通信执行、最后未完成操作、采集系统，不能混为一类 |

当前在线路径由 observed_window.py 查询带环境前缀的 rank_progress_seconds，rank_sync_wait_seconds 用于可视化对照。模拟器中后者包含从就绪到统一释放的时间，不能直接映射为 dependency_wait_ms。现有 rank_layout 每个 rank 只允许一个比较组。上述两工具是新增离线入口，尚未自动从客户日志取数、关联多个组或接入在线告警。接入前要求同一组健康和异常各一份原始记录、对应配置和分配快照，以及同一时间窗双端设施信号。用以下命令复测对照场景。

```bash
python3 -m unittest modules.step_trace.tests.test_xing
```
