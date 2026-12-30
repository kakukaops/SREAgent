# 昇腾 A3 从慢 rank 到物理端口

## 怎样把一个慢 Step 落到两端设备

### Takeaway
先固定作业轮次、组和时间窗，再关联当时生效的物理端点与交换机。主机 IP、Device IP、通信端口和机箱面板端口是四种变量。[CANN RankTable](https://www.hiascend.com/doc_center/source/zh/canncommercial/900/API/hcclug/hcclug_000066.html)

### Cited Findings
- CANN 9.0 的示例，rank 5 对应 host_ip 172.16.0.101、device_id 1、super_device_id 5、device_ip 192.168.2.7，device_port 16667 是通信端口号。SDID 在物理超节点内部识别设备，逻辑 super_pod_id 可人为划分。[A3 RankTable](https://www.hiascend.com/doc_center/source/zh/canncommercial/900/API/hcclug/hcclug_000066.html)
- 主机先看 `npu-smi info` 的 Phy-ID，结合 `npu-smi info -m` 中 NPU ID 和 Chip ID。后两者作为 `npu-smi info -t spod-info -i N -c C` 和 `npu-smi info -t hccs -i N -c C` 的 N、C。前者物理 Die 编号才是 `hccn_tool -i P -lldp -g` 等命令的 P，串行查询，不能直接传 rank。26.0.RCx 的 -stat 文档列 Atlas 9000 A3 取 0–7，Atlas 900 A3 和 800T A3 取 0–15。别由范围推断现场作业规模。[HCCN 26.1 导读](https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3HCCN/hccntool_004.html) · [26.0.RCx 统计](https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html) · [FaultDiag 采集](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/faultdiag/ascend-faultdiag-toolkit/05_usage/02_log_collection.md)
- LLDP 交换相邻端的 chassis ID、port ID 和存活时间 TTL。用 `display license esn`、`display lldp neighbor brief`、`display interface`、`display clock`、`display alarm history` 核对交换机资产及邻居，保留方向、分拆口、采样时间。[华为 LLDP](https://info.support.huawei.com/info-finder/encyclopedia/en/LLDP.html) · [交换侧清单](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/faultdiag/ascend-faultdiag-toolkit/05_usage/02_log_collection.md)
- 仓库导入器已将节点 UID 与 device_id 结合分配令牌查验，通信组、物理边和 verified_paths 依赖外部采集输入。[导入代码](../../../modules/topology/src/import_rank_snapshots.py) · [时间字典](../../../deploy/docs/A3-rank-timing.md)

### Inferences
- 推荐保存 run、attempt、step、组世代、成员、微批、操作序号和桶，沿生产者就绪→通信→首个消费者回查。迟到时先查工作量、上游、取数、计算。就绪近似齐平而执行明显变长时对照同算法、同消息量、同并行角色健康记录再下钻网络。按设备变化、切路、重建组分段，保留真实时间和对时误差。[计时字典](../../../deploy/docs/A3-rank-timing.md) · [借轨机制](https://www.hiascend.com/doc_center/source/zh/canncommercial/900/API/hcclug/hcclug_000066.html)

### Gaps
- 无设备流量与操作匹配、当时的转发和切换记录时，LLDP 最多证明一跳相邻。端口计数覆盖多作业。跨设备时差小于对时误差时先后未知。[LLDP](https://info.support.huawei.com/info-finder/encyclopedia/en/LLDP.html)

## 怎样分清网络拥塞、链路劣化和被动等待

### Takeaway
拥塞看方向与队列，光路把一端 TX 和另一端 RX 配对，HCCS 与 RoCE 分开验。将故障窗的增量与健康窗、未经过该边的其他组对照。[FaultDiag 诊断项](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/faultdiag/ascend-faultdiag-toolkit/07_references/02_diagnosis_items.md)

### Cited Findings
- RoCE 方向示意，A 发数据给 B，交换机在拥塞时标记 ECN，B 的 roce_ecn_db_num 增长，B 发 CNP（roce_tx_cnp_pkt_num），A 收 CNP（roce_rx_cnp_pkt_num）并可降速。支持 NPCC 的交换设备也可主动发 CNP，不能要求两端逐包相等。roce_new_pkt_rty_num 记发送端重传。roce_out_of_order_num 涵盖序号超前或重复，软件统计有漏计可能。[华为 ECN 与 NPCC](https://info.support.huawei.com/info-finder/encyclopedia/en/NPCC.html) · [A3 字段](https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html)
- PFC 按优先级逐跳暂停或恢复。mac_rx_pfc_pkt_num 表示本端收到邻居反馈，mac_tx_pfc_pkt_num 表示本端发给邻居。按 mac_rx_pfc_pri0_pkt_num 到 pri7 分优先级确认业务映射。帧数不能换算停顿毫秒，背压可从远处传播。[PFC 原理](https://info.support.huawei.com/info-finder/encyclopedia/en/PFC.html) · [A3 统计](https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html)
- 主机 `hccn_tool -i P -stat -g` 采 nic_tx_all_oct_num、nic_rx_all_oct_num（字节），mac_rx_fcs_err_pkt_num（接收校验错）。ECN 与 FCS 字段依机型，勿默认 9000 A3 有。禁用网口后流量字段可能回零。分别用 -link、-link_stat、-optical、-speed、-net_health 替换 -stat 做只读检查。交换侧查 `display interface troubleshooting`、`display alarm active`、`display optical-module interface <接口名>`，核对误码率 BER、CRC、降 lane、接收失光 LOS、光功率和各通道信噪比 SNR。[HCCN 字段](https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html) · [FaultDiag 诊断项目](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/faultdiag/ascend-faultdiag-toolkit/07_references/02_diagnosis_items.md)
- HCCS 支持的交换设备侧，网管可取 `display hccs proxy response statistics` 代理响应、`display hccs route miss statistics` 路由缺失、`display hccs port-invalid drop statistics` 无效端口丢弃及 `display qos port-credit back-pressure statistics` 信用背压。先核对型号、版本和授权。FaultDiag 文档中带 UDie 与 port 的 hccn_tool 细粒度命令位于其他型号增量章节，不能当成 A3 通用能力。[FaultDiag 日志采集清单](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/faultdiag/ascend-faultdiag-toolkit/05_usage/02_log_collection.md)

### Inferences
- 演练一，某 RoCE 出口 5 秒增加 50 GB 十进制，等于 80 Gbit/s，即 Δ字节×8÷秒÷10⁹。同期 B 收 ECN，A 收 CNP，沿该方向找交换机哪个出队列水位先升、标记数增加，排查多对一突发。只给 5 秒汇总不能定责其中 10 ms 的通信。计数回退、设备重启、接口变更或状态异常要分段重建基线。[统计语义](https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html)
- 演练二，HCCS 某段光链路接收端 CRC 与误码同时增长、同方向 RX 变弱，比较对端 TX 和历史值，按同光路同 lane 排查发端、光纤连接及收端；仅背压增加先查下游和流量集中。主机 RoCE 正常不足以排除 HCCS。若只有静态接线和时间重叠，报告候选故障域，并索取切路及受影响组证据。[双端光功率检测](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/faultdiag/ascend-faultdiag-toolkit/07_references/02_diagnosis_items.md)

### Gaps
- 未获客户端口表、版本、光模块规格、队列配置和历史基线。工具示例阈值不能直接用于所有机型。以上为只读调查设计，不含环回、清计数、改配置、断链与压测。[官方采集范围](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/faultdiag/ascend-faultdiag-toolkit/05_usage/02_log_collection.md)
