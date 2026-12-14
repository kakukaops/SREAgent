# NDTimeline 与 SMon 的生产证据

## NDTimeline 采集了什么

### Takeaway

字节研究中的 NDTimeline 是植入定制版 Megatron-LM 的抽样式设备事件追踪。它按训练语义记录粗粒度操作，在其 GPU 生产环境中提供跨 rank 时间线。

### Cited Findings

- NDTimeline 默认抽样 10% 的 Step。记录 microbatch 粒度前向和反向、PP 点对点发送与接收、DP 参数 AllGather 和梯度 ReduceScatter 的起止。每个前向或反向跨度包含多个 GPU kernel，记录包括 Step、microbatch、PP rank、DP rank。系统定期同步作业机器时钟。[OSDI 2025 论文 §3.1](https://arxiv.org/html/2505.05713v2#S3.SS1)
- MegaScale 公开的 CUDA Event Monitor 对关键片段打设备事件，用本地文件及独立 streamer 经 Kafka 导入分析库，展示 rank/并行视角热图和时间线。作者称生产开启时开销相对训练时间可忽略，所引章节未给可移植到 NPU 的量化上界。[MegaScale §5.1](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf#page=9)
- 公开论文引用 veScale 的 NDTimeline 路径，目前该路径本次未能打开。veScale 官方 issue 的维护者回复说明 flush 异步进行，示例误在每 Step 调用 wait，维护者建议将 wait 移出训练循环。[veScale issue #47](https://github.com/volcengine/veScale/issues/47)

### Inferences

- 生产常态使用少量带训练语义的设备事件与后台批处理，能兼顾低开销和时间线信息。GPU 文献中的开销和默认采样比例需要在 NPU 作业重新验收。

### Gaps

- 原论文没有定量报告 SMon/NDTimeline 在客户目标模型、硬件和版本上的采集开销。公开 GPU 代码不能证明现有 Ascend 版本已经发出等价证据。

## SMon 怎么区分拖尾及其影响

### Takeaway

SMon 部分自动化 what-if 分析，在采样会话之后估算作业、Step 和 worker 的拖尾影响。核心输入是可对齐的操作事件和依赖关系。

### Cited Findings

- what-if 使用同类、可比操作的替代时长，计算操作用均值，通信使用估计传输时长的中位数。通信估算取本地结束时间减同一次 collective 或 P2P 中最晚开始时间，再基于同 stream 顺序、计算通信依赖及跨 rank 约束模拟。原长时与理想重放的比值是 slowdown，按保留某操作类型或某 worker 的原始时长估计其贡献。[OSDI 2025 论文 §3.2–3.3](https://arxiv.org/html/2505.05713v2#S3.SS2)
- SMon 自动在每次 NDTimeline 采样会话后运行，一次会话几十步，输出整体、逐 Step、逐 worker slowdown。热图按 DP×PP 和 Step 下钻，值班人员辨识 worker 局部、PP 划分、序列长度不均等模式。部署后一月帮助定位三个故障机器案例、一例序列长度不均、一例 PP 分区不均。[OSDI 2025 论文 §8](https://arxiv.org/html/2505.05713v2#S8)
- 研究覆盖 5 个月内 3,079 个合格预训练作业，每个至少使用 128 GPU。作者估计 42.5% 至少慢 10%，10.4% GPU-hour 为拖尾浪费。真实原始 Step 与原时长重放误差中位数 1.3%、P90 5.5%，对误差超过约 5% 的 trace 排除。粗粒度采样难定位 TP/CP 组内拖尾，所有 microbatch 都慢时很难重建理想状态，CPU 启动间隙、取数和 GC 可带来误差。[OSDI 2025 论文 §§3–7](https://arxiv.org/html/2505.05713v2#S3)
- 开源 artifact 提供 Python 分析器、三份样本 trace 与预期结果，包括阶段不均、序列长度不均、人工单 worker 降速。输入包含 global rank、DP/PP、Step、操作类型、起点、时长、序号、虚拟 stage 和 microbatch。输出包括 S、S_t、S_w、M_W、M_S、热图和 Perfetto 参考时间线。[ByteDance-Seed StragglerAnalysis](https://github.com/ByteDance-Seed/StragglerAnalysis)

### Inferences

- 可先用发布样本作独立算法基线，随后为 HyperParallel/HSDP 另建依赖。对于跨层和跨组重叠，不宜用固定 Megatron PP/DP 依赖或通用的最晚就绪近似直接下结论，需验证实际调度与 clock domain 误差。
- 论文结果是字节样本条件下估算。不能由此外推真实昇腾集群的收益、覆盖或准确率。

### Gaps

- 实际生产 SMon 的延迟、告警精确率、开销预算，以及完整常态数据链路并未在开源 simulator artifact 中给出。
