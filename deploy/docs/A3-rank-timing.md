# 昇腾 A3 逐 rank 计时指标与采集字典

Xing4.1 使用场景另见[四层指标与离线验收工具](../../modules/step_trace/docs/Xing4.1-A3.md)。

目标是回答同一段工作谁先偏离健康基线，谁被它阻塞，最后影响了多少 Step 时间。以 MindSpore + MindFormers + HyperParallel 为主，另列 PyTorch + torch_npu 路径。依据 MindCluster 7.2 RC1、MindStudio 26.1.0 文档，未在客户镜像实测。以下英文蛇形名称是建议采集协议，尚未在 SREAgent 实装。官方名称单列。缺失值用 null 并记录原因。

## 1　客户可以直接启用什么

| 官方名称 | 代表的边界 | 获取条件和盲区 |
|---|---|---|
| TaskD 的 Step | 框架标记的一次迭代区间 | MindFormers 提供。PyTorch 原生优化器在 torch_npu 7.1.RC1 以上自带，较早版本按文档接 mstx_torch_plugin，自定义优化器需补点。核实梯度累积和 sink 一次覆盖几步 |
| DataLoader | 加载器被标记区间 | MindSpore 或 torch_npu 提供。预取线程的工作可能和训练重叠，先核实线程和起止 |
| SaveCheckpoint | 保存调用区间 | 两条框架路径均支持。异步保存要另外关联后台写入完成与真正阻塞训练的位置 |
| FP | 前向标记 | 此版只列 PyTorch 单算子和 mstx_torch_plugin。MindSpore 前向、反向和优化器阶段需另查 |
| Communication | 通信算子记录 | 两条路径均支持，开关名 CommunicationOperator。需检查原始文件是否有设备时间、通信域与可匹配的序号 |

[MindCluster 动态轻量打点与配置](https://www.hiascend.com/document/detail/zh/mindcluster/72rc1/clustersched/dlug/dl_resume_112.html) 给出的是类别与开关。不要假设客户文件有同名的毫秒列。先确认各进程已初始化 TaskD Worker，框架参数匹配，挂载 data-trace 配置与输出卷。未接入的作业可能需要修改启动代码并重启。已接入时通过 ConfigMap 的 profilingSwitch 或 ClusterD 的 ModifyTrainingDataTraceSwitch 切换。基础四项联动，开关打开也仅产生受支持的事件。

```json
{"Step":"on","DataLoader":"on","SaveCheckpoint":"on","FP":"on","CommunicationOperator":"off"}
```

在容器内读取 /user/cluster-info/profiling/$MINDX_TASK_ID/<rank>/，无任务变量时查实际 rank 目录。及时复制滚动文件。生产默认关闭通信算子开关，独立测试环境才评估其开销。官方提示可能降速，并限制与 MindStudio 全量打点同时开启。TaskD 本身属于轻量 profiling。若客户完全禁止 profiling，走第 3 节训练事件路径。

## 2　离线明细字段参考

生产诊断不启动重度 Profiling。下方采集命令仅供独立测试环境验证，线上优先使用已有数据和预算内的设备事件。

下表为 [msMonitor Monitor 导出表](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/advanced_features/monitor_feature.md) 的列名。公共列 Name、Start(us)、End(us)、Duration(us) 表示活动名称、起止和时长，单位微秒。Python 示例使用 startNs、endNs，单位纳秒。DB、JSONL 按实际版本取样映射，不能套用 Excel 列名。

| 活动 | 其他原始列 | 用法 |
|---|---|---|
| Marker | SourceKind、Domain、ID、Pid、Tid、Device ID、Stream ID | 根据 Host 或 Device 选择线程或流。只有程序已有或补充的 MSTX 标记才有对应业务名称 |
| API / AclAPI / NodeAPI / RuntimeAPI | Pid、Tid、Correlation ID | 查主机调用及下发路径。选定具体 API 层，嵌套调用避免重复相加 |
| Kernel | Device ID、Stream ID、Correlation ID、Type | 算子在设备上的执行区间。需框架提供层、阶段映射 |
| Communication | Device ID、Stream ID、CommName、Count、DataType、AlgType、Correlation ID | 通信域、数据量、类型、算法及本地关联。核实 Count 单位与算子收发语义，不能直接当链路字节数 |

按 [npu-monitor 指南](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/user_guide/npumonitor_instruct.md) 在训练启动前完成 msPTI 加载、dynolog 和证书配置。以下命令在目标组涉及的每台主机协调执行，替换证书和输出路径。报告周期不限制采集总时长，另行停止。先在独立窗口试验，避免多工具争用。

```bash
dyno --certs-dir /home/ssl_certs npu-monitor --npu-monitor-start \
  --report-interval-s 30 --mspti-activity-kind Marker,Communication,API \
  --log-file /tmp/msmonitor_jsonl --export-type Jsonl
# 目标 Step 完成且数据上报后执行
dyno --certs-dir /home/ssl_certs npu-monitor --npu-monitor-stop
```

收取 msmonitor_{process_id}_{timestamp}_{rank_id}.jsonl。要追查计算再加 Kernel。若只需通信，也可在进程内使用 [A3 支持的 msPTI HcclMonitor.start(cb)](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msPTI/docs/en/api_reference/python_api/context/HcclMonitor-start.md) 接收 HcclData，需代码集成。上述工具均不能保证已有输入就绪和消费者依赖字段。

## 3　逐项采什么，缺失时在哪补

下表中 X_{begin,end} 表示两个独立时间戳，统一换算为 ns 并保存原始单位和时钟域。同域 end 减 begin 除以 1e6 得毫秒。设备 Event 仅给相对耗时的场合保留本地锚点和偏移。

| 建议名称 | 含义 | 优先数据源及补点位置 |
|---|---|---|
| step_{begin,end} | 本 rank 迭代区间 | Step 标记或 Trainer 循环边界。另记 host/device、step_id、microbatch_id、accumulation_id、sink_size |
| valid_tokens、seq_len、batch_size、expert_tokens | 工作量与各专家收发负载 | 取 batch 元数据、掩码已有统计和路由器已有计数。避免逐步把设备张量同步读回主机 |
| batch_request、batch_available | 训练线程实际取数等待的两端 | 核对 DataLoader，否则在 next(iterator) 或队列出队前后读单调钟。sink 下需设备取数证据 |
| h2d_submit、h2d_{begin,end} | 拷贝提交和设备搬运 | 主机拷贝 API，加真实拷贝流上包围该次异步复制的设备事件。内部流不可见时留空 |
| host_eligible、api_{begin,end} | 调度器判定可提交、调用入口和返回 | 可运行队列入队处补点，API 表取调用。没有可运行证据时不能计算主机调度延迟 |
| fwd、bwd、recompute、optimizer 各自的 {begin,end} | 前向、反向、重算、更新区间 | 在执行器实际阶段首尾记录设备事件或设备 Marker，按微批、层和流分开。多流按已有汇合点收尾。Kernel 区间并集另记 active_ms |
| upstream_done、producer_begin、input_ready | 前置依赖完成、本地生产开始、通信输入全部可读 | 追踪前序结果和最后写入。多流取全部必需写入完成的最晚点，若有打包、转换和拷贝则计入 |
| comm_api_{begin,end}、comm_device_{begin,end} | 主机通信调用和设备通信执行 | API 与 Communication 通过进程内 Correlation ID 关联，记录一对多关系。异步返回不表示设备完成 |
| wait_host_{begin,end} | 主机等待调用耗时 | 框架 handle.wait() 前后取单调钟。某些实现只向流插入依赖 |
| need_result、dependency_released、consumer_begin | 消费流到达等待点、依赖通过、首个实际消费算子开始 | 在已有流等待前后放设备事件，另取消费者 Kernel 开始。记录所等结果 ID 和其他依赖。没有独立等待点时仅标记消费开始 |
| peer_wait_{begin,end}、transfer_{begin,end} | 指定对端等待和实际传输片段 | 仅在有可配对的底层等待、通知、传输记录且语义明确时填写。上述常规表未承诺提供。无明细保留未知 |
| checkpoint、eval、compile、retry、restore、barrier 各自的 {begin,end} | 保存、评估、编译、重试、恢复和显式屏障 | SaveCheckpoint、Trainer 回调、编译器和恢复日志。缺失时包围真实调用，后台任务另记完成及 join |

### 通信输入应在哪一行附近取

| 实际执行的操作 | 本地 input_ready 取点 | 下游消费者 |
|---|---|---|
| 参数 AllGather | 本地参数分片可读，若需搬运或打包则追到最后写入 | 首个使用完整参数的前向或重算算子 |
| 梯度 ReduceScatter | 本次归约需要的梯度全部可读，按实际累积和分桶策略取点 | 梯度分片后处理或下一次归约 |
| 分片后 AllReduce | 融合范围内所有必要分片可读，若有重排则追到重排完成 | 反缩放、裁剪或优化器 |
| EP AllToAll / AllToAllV | dispatch 和 combine 分开记，分别取路由打包和专家输出打包完成 | 解包与专家计算或合并结果 |
| TP / CP 集合通信、PP / CP 收发 | 按实际算子取激活、梯度或分块写完。接收端另记接收请求与缓冲区可用 | 对端匹配的微批、方向、分块对应的消费者 |
| 优化器分片收发 | 按实际分片归属分别记梯度发送和更新后参数回传 | 所有者更新或下一轮参数读取 |

例如 [HyperParallel 公开源码快照](https://repo.mindspore.cn/mindspore/hyper-parallel/version/202607/20260724/master_20260724010007_1fca9c7e7c4ac1378c25b774b9bdb40f85db2ae6_newest/coverage/htmlcov/z_193f6319e181a474_param_group_py.html#t605) 的 wait_reduce_scatter_and_issue_all_reduce 路径，在 _pack_bucket_from_reduce_output 对应的设备写入之后记录就绪，围绕 dist.all_reduce 记主机调用，在 wait_all_reduce_and_apply_grad 追到实际消费流。客户版本应按执行计划重新定位。[Xing4 报告 §3.1](https://arxiv.org/html/2611.22115v2#S3) 的优化路径让 ReduceScatter 直接写入连续缓冲区，此时取最后一份必需分片完成点，无额外打包。

MindSpore 可在可控执行流使用 [mindspore.runtime.Event](https://www.mindspore.cn/docs/en/r2.5.0/api_python/runtime/mindspore.runtime.Event.html)，以 enable_timing=True 创建，record(stream) 入流，稍后 query() 确认两端完成再用 start.elapsed_time(end) 取毫秒。PyTorch 昇腾路径核对安装版 torch_npu 的 torch.npu.Event 及实际流。复用事件池，延迟回收，禁止为测量每桶新增同步或屏障。静态图、融合算子和 sink 场景先证明标记落在图内目标位置，否则需执行器侧支持。

## 4　从原始时间到诊断

1. 从作业和并行组初始化记录取得 run、attempt、global_rank、host、device、并行角色、group_id、组世代和成员表。用 step、microbatch、组内 op_seq、op_type、bucket 或 shard 配对，核对大小与类型。P2P 按源、目的、方向和消息序号匹配。CommName 需映射到成员表，Correlation ID 不跨进程配对。
2. 以校准锚点把设备时间映射到主机，再结合节点对时偏差和误差界。两端误差之和覆盖时间差时先后未知。各 rank 自己的 Step 起点可能错开，不能各自归零后直接判断先后。
3. local_produce_ms 取 producer_begin 到 input_ready 的区间，剔查区间内其他依赖。对照同工作量健康基线和 upstream_done，若上游已经晚到，沿前序依赖追查。ready_spread_ms 为全组最晚与最早就绪差。它只反映离散程度。
4. comm_elapsed_ms 为设备通信起止差。dependency_wait_ms 为同一消费流 dependency_released 减 need_result。仅在依赖唯一、事件紧贴等待且排除其他排队后归给该结果。consumer_begin 减 dependency_released 另查调度。证明某个同伴导致等待还需匹配对端与通信进度。
5. 例子取统一时轴毫秒。A 在 100 就绪，B 在 125 就绪。A 在 118 才需要结果，140 通过唯一依赖，143 开始消费。就绪差 25，A 等结果 22，随后间隔 3。等待中与 B 尚未就绪重叠 7。仅凭这些数无法把 22 全部归给 B，也不能把余下 15 全算作传输。整步影响还要看其他并行分支。
6. 验收时对照关闭、基础打点和受限抽样补点的吞吐、Step P50/P99、丢样、落盘量和时间误差。用健康、单 rank 延迟、上游晚到、纯等待、缺样各一组验证。保留原始记录引用。组不全、时钟失准或依赖缺失时仅报告已观察区间。

## 5　三 rank 示例：通信耗时最长的成员为何可能在等别人

以下为模拟数据。三个成员属于同一个通信组，在同一步执行同一次梯度同步。时间戳使用校准后的共同时间轴，单位为毫秒。

| rank | 输入就绪 | 设备通信开始 | 设备通信结束 | 通信算子耗时 |
|---|---:|---:|---:|---:|
| 0 | 100 | 101 | 140 | 39 |
| 1 | 105 | 106 | 140 | 34 |
| 2 | 125 | 126 | 140 | 14 |

```text
共同时间轴（ms）  100       110       120       130       140
rank 0            R[======================================]
rank 1                 R[=================================]
rank 2                                     R[=============]
R 表示输入就绪，方括号表示设备通信区间，区间内可能包含等待。
```

**第一步，找晚到成员。** rank 0 通信耗时最长，rank 2 的输入却比 rank 0 晚就绪 25 ms。先检查 rank 2。仅凭这张表，无法确认 rank 0 实际被阻塞了多久。

**第二步，追查晚到原因。** 对比 rank 2 在同等工作量下的健康记录。若上游按时完成，本地计算或打包耗时增加，优先检查该段本地工作。若上游已晚到而本地耗时正常，沿上游依赖继续追查。

**第三步，确认被动等待。** 假设 rank 0 的消费流在 118 ms 到达唯一等待点，140 ms 解除依赖，则它等结果用了 22 ms。只有其中 7 ms 与 rank 2 尚未就绪的区间重叠。要判断多少等待由 rank 2 引起，还需通信进度与对端依赖证据。

## 6　生产采集建议

| 使用时机 | 采集内容 | 客户操作 |
|---|---|---|
| 常态基础采集 | Step、取数、保存、工作量 | 复用训练日志和已接入的 TaskD 基础标记，关闭 CommunicationOperator |
| 常态抽样 | 前反向、优化器、输入就绪、消费流等待 | 复用框架设备事件，缺失时只在开销验收通过后按第 3 节限量补点。全组选相同的 Step 和操作，延迟读取结果 |
| 异常窗口 | 已缓存的阶段事件、组成员、设备健康和网络信号 | 复查已有记录，不增加训练侧采集负荷。第 2 节明细只读已有制品 |

对 Xing4.1 的 HyperParallel-FSDP 路径，优先核对参数 AllGather、梯度 ReduceScatter 和后续 AllReduce。若现场只允许应用内计时，保留训练日志和设备事件，注明无法观测的通信内部阶段。各档开销和可用字段需在客户镜像上分别验证。
