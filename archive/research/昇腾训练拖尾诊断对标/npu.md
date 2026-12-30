# 昇腾侧低开销时间线能力

## Ascend A3 有可复用的设备事件吗？

### Takeaway
有本卡设备流事件与计时 API。把它接到实际算子流和依赖后，可以构建稀疏的 NPU 时间线。文档给出的 API 能力仍需在客户版本上复测读事件路径和生产开销。

### Cited Findings
- MindSpore 2.5 文档提供 Ascend 上的 `mindspore.runtime.Event(enable_timing=True)`、`record`、`query`、`elapsed_time` 与流侧 `wait`，并描述事件在首次记录时惰性初始化。样例含显式同步，不构成高频异步采样的低开销保证。[MindSpore Event 接口](https://www.mindspore.cn/docs/en/r2.5.0/api_python/runtime/mindspore.runtime.Event.html)
- CANN 9.1 文档列出 A3 对同流 elapsed time 与 `aclrtEventGetTimestamp` 的支持。后者是 AI 处理器启动后的微秒时间，卡间原点不可直接比较。文档给出的标准读数顺序包含完成 stream 同步。[同流耗时](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/910/API/runtimeapi/aclpythondevg_01_0100.html) · [设备事件时间戳](https://www.hiascend.com/document/detail/en/CANNCommunityEdition/910/API/runtimeapi/aclcppdevg_03_1780.html)
- CANN 说明 `ACL_EVENT_TIME_LINE` 本身影响事件 API 性能，某些标志组合下记录事件可能等待资源，每卡事件数也有上限。[CANN Event 创建与限制](https://www.hiascend.com/document/detail/en/CANNCommunityEdition/910/API/runtimeapi/aclcppdevg_03_0081.html)

### Inferences
- 常态每 rank/Step 复用 Trainer、HyperParallel 的稀疏 host 边界。若需设备开始、完成或等待，优先事件池、低频窗口采样、延后在已有完成点读取并异步批量写出。仅在客户版本确认查询/读取不会阻塞训练时才采用该实现。事件池满或缓冲积压直接记录丢样。
- 校准设备时钟与主机参考时钟，并验证跨节点残余偏差；打点证据小于误差时，结论退为组内待定。先用单卡时长比较筛候选，可降低对统一绝对时钟的依赖。集体通信的跨卡 ready 顺序仍依赖统一时间与误差界限。
- 验收至少记录采集开关 A/B 下的吞吐、相同工作量的 P95/P99 Step 时长、事件丢失与容量、监控读写负担，再逐级扩大集群规模。版本或执行模式不支持可信设备边界时，保留为主机侧定位。

### Gaps
- 未取得客户 MindSpore、HyperParallel、CANN、HCCL 实际版本与流执行/图下沉方式。未验证在这套栈对已有完成点取读数的功能正确性及开销。

## HyperParallel 与 HCCL 可以取得哪些定位边界？

### Takeaway
HyperParallel 有已有的异步归约、句柄和结果消费边界，可作为埋点候选。要区分生产端数据就绪、实际通信、消费端暴露等待，应按实际流依赖打点。

### Cited Findings
- MindSpore 公布的 HyperParallel 源码中，HSDP 路径可等待 ReduceScatter、为活跃桶下发异步 AllReduce。[MindSpore 发版代码](https://repo.mindspore.cn/mindspore/hyper-parallel/version/202607/20260703/r1.0.0_20260703000008_14380de6b82098d1455f1ea1229e946337a0351c_newest/coverage/htmlcov/z_193f6319e181a474_param_group_py.html)
- HyperParallel 的一个 MindSpore AsyncCollectiveTensor 路径将 `CommHandle.wait()` 作为消费流依赖下发，主机不阻塞。Python `wait()` 的调用耗时在该路径并不等于设备等待时长。[HyperParallel MindSpore 后端](https://repo.mindspore.cn/mindspore/hyper-parallel/version/202607/20260724/master_20260724010007_1fca9c7e7c4ac1378c25b774b9bdb40f85db2ae6_newest/coverage/htmlcov/z_899d5f4d12a2aaf3_platform_py.html)
- Xing4 技术报告明确超节点内 AllGather、ReduceScatter 与超节点间 AllReduce 可以同反向计算重叠，跨节点归约融合，通信同步可以推迟到反向结束。Step 和算子分解来自 1,024 卡分析环境，生产预训练是 8,192 张 910C。[Xing4 技术报告第 3 节](https://arxiv.org/html/2611.22115v2#S3)
- 专项 MindSpore Profiler 可产出 Step/计算通信统计、时间线和通信分析数据库，多卡场景可检验低开销采集的语义。[MindSpore Ascend 性能分析](https://www.mindspore.cn/tutorials/en/r2.6.0/debug/profiler.html)

### Inferences
- 客户首选一条实际固定复用的跨超节点梯度归约（确认配置），独立辨认输入 ready、host submit、device complete、consumer dependency/wait 等边界。同事件带 attempt、step/microbatch、rank、设备、流、通信组和组世代、操作/序号、字节数、计时来源与误差。预留局部缺样标记，禁止视为零。
- 设备事件的通信区间仍可能包含设备调度或等其他参与者；以最后一个成员开工到完成之差估“传输”的论文做法只是一种模型估算。物理端口归因再结合 HCCL/链路证据，同窗 NPU/ECC/流量指标不能代替事件依赖。
- 想获得 SMon 级反事实需覆盖关键依赖链的多个 collective 及计算边界，并用重放基线和真实可控注入对照验证。单一同步点仍可低成本筛常见候选。

### Gaps
- 未从公开报告找到 Xing4 生产常驻逐 rank、逐 Step 就绪、通信执行、消费方等待原始序列或对应开关，需向客户索取同一通信组两个 rank 的已有记录和实际版本配置。
