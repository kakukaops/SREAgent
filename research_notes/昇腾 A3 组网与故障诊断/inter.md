# 跨超节点与借轨

## 怎样辨认训练传输平面

### Takeaway
先判断本次通信的成员物理位置、逻辑分组和 HCCL 配置，随后查故障当时是否切换过路径。

### Cited Findings
- 华为云 Snt9b23 的官方示例分 HCCS 与 RoH/RoCE 平面。前者的 L1-1520 至 L2-1520 使用光互联，后者覆盖出超节点通信，存在光模块故障风险。此型号文档限定 RoH/RoCE 借轨在同一通信域一次且不可自动回切，应尽快保存检查点并维修。[华为云超节点算子级重执行](https://support.huaweicloud.com/intl/zh-cn/usermanual-server-modelarts/usermanual-server-0037.html)
- 多超节点需配置 device_ip。即使仅单超节点，HCCL_INTER_HCCS_DISABLE=TRUE 令域内跨机走 RDMA 时也要配置。逻辑 super_pod_id 可将物理域拆小。device_port 是进程通信端口号，不能当交换机物理端口。[CANN 9.0 A3 RankTable](https://www.hiascend.com/doc_center/source/zh/canncommercial/900/API/hcclug/hcclug_000066.html)
- 开启对应算子重执行并满足执行模式等限制时，backup_device_ip 可指向同一 NPU 另一 Die 的网卡，需备用链路健康且两 Device 都对业务可见。切换后共用一张网卡，吞吐可能下降。[CANN 主备网卡约束](https://www.hiascend.com/doc_center/source/zh/canncommercial/900/API/hcclug/hcclug_000066.html)

### Inferences
- 教学图分四种业务。训练为 Device 网卡→接入叶交换机→候选 Spine→对侧叶交换机→对端 Device，扁平组网可省略中间层。存储为 Host→存储网→训练集/检查点，管理为 Host→调度/监控与 BMC→带外网管，各链画作逻辑职责，实际物理端口可能复用。数据加载或保存阻塞先核实文件系统与 Host 口，管理连通不能证明 Device 通信无损。
- 示例，Die0 旧口流量骤降，Die1 流量上涨，训练持续但跨域同步变慢。先查同域 HCCL 重试/切换记录、备用配置及双端计数时间，再查新口排队与旧口光链路。配置只说明可能借轨。物理邻接看 LLDP 与布线，候选路径看故障时路由和 ECMP，实走需同时段流与转发表、端口遥测、路径切换证据。没有细粒度关联只能列候选。

### Gaps
- 未知客户 RoH/RoCE 实际协议、级数、速率、布线、网管能力与存储是否融合。不可将华为云示例泛化成 A3 统一规格，也不能将 RoH 与 RoCE 自动等同。
