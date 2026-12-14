# 昇腾 A3 慢 Step 诊断拓扑构建指南

## 先看四个 rank 的例子

简化的混合分片训练，取两个物理超节点各两个参与者，忽略其他设备。假定训练框架确认了以下分组和依赖。编号、布线、时间均为示例。

```text
               物理超节点 A                    物理超节点 B
               Pod a / Host a                 Pod b / Host b
分片 0         r0 / Device 0 ─── AR-0 ─────── r2 / Device 0
                    │                              │
                   RS-A                           RS-B
                    │                              │
分片 1         r1 / Device 1 ─── AR-1 ─────── r3 / Device 1
```

竖线代表本例中超节点内的 ReduceScatter 组，横线代表对应分片的跨超节点 AllReduce 组。这里每组恰有两人。实际建模保存「rank 属于组」和组内顺序，避免把大组展开成虚构的两两直连。每次操作另有实例 ID。

| Step 812，微批 3，桶 7 | 观测时间，单位 ms | 可得结论 |
|---|---|---|
| RS-A 输入 | r0 在 100 就绪，r1 在 125 就绪 | 先沿 r1 的输入回查 |
| RS-A、RS-B 输出及打包 | r0 在 132 可参加 AR-0，r2 在 109 可参加 | r0 比 r2 晚 23，r0 的晚到可能来自上游 |
| AR-0 结果 | r2 消费流从 118 等到 145，唯一依赖为 AR-0 | r2 等结果 27，尚不能把 27 全归给 r1 |

检查 r1 同工作量健康记录、上游完成点和实际生产时长。如果上游正常而本地生产耗时增加，再查 Host a 和 Device 1。若 AR-0 两端同时就绪仍通信缓慢，再查对应网络。不要按等待最长的 rank 直接换卡。

## 从哪里取得每条关系

| 关系 | 现场动作 | 校验 |
|---|---|---|
| 作业轮次 → Pod → Node | K8s 读取 workload UID、ownerReferences 链、Pod UID、spec.nodeName、status.hostIP、Node UID、容器 ID 和分配注解 | 重启、弹性伸缩或调度迁移时创建新快照。裸机用启动器运行 ID、进程启动时间、主机资产 ID |
| 全局 rank → 本机 Device | 作业实际使用的 hccl.json 或 RankTable，取 server_list[].device[] 中 rank_id、device_id、device_ip，结合 server_id 和 host_ip。无表时由启动器或进程导出实际绑定 | 核对容器可见设备及进程映射。server_id 可能是名称。不能假设 local_rank 就是物理编号 |
| Device → 芯片、物理超节点 | 使用下列 npu-smi 查询，保存主机、NPU ID、Chip ID、物理 ID、物理超节点身份和 SDID | RankTable 的 super_device_id 对照 SDID。逻辑 super_pod_id 可由用户划分，另存物理归属 |
| rank → 通信组和并行角色 | 在 HyperParallel、MindSpeed 等创建或重建组时导出角色、组实例、世代、有序全局 rank 列表、并行坐标 | 从组对象查成员，从框架拿角色。两个成员相同的组仍可为不同实例 |
| 组 → 操作 → 上下游 | 记录组内操作序号、类型、微批、桶或分片、输入生产者和消费依赖。通信活动关联本进程的设备与流 | 框架组和 HCCL CommName 需要明确映射。P2P 另存源、目的和消息编号。不能用跨进程 Correlation ID 拼接 |
| Device → HCCS 或 RDMA 端点 → 交换端口 | 主机取 HCCS 信息、网卡 IP 与 LLDP。网络侧取设备唯一标识、端口、邻居、分拆口和布线表 | HCCS 结合厂家接线与映射表，RoCE 逐跳核对双端邻居。两种平面分别建图，缺失段保留未知 |

依据见 [CANN A3 RankTable](https://www.hiascend.com/doc_center/source/zh/canncommercial/900/API/hcclug/hcclug_000066.html)、[MindCluster hccl.json](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/06_api/14_hccl.json_file_description.md) 和 [FaultDiag 采集项](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/faultdiag/ascend-faultdiag-toolkit/05_usage/02_log_collection.md)。

### 框架侧

MindSpore 2.11 文档提供 [get_process_group_ranks](https://www.mindspore.cn/docs/en/stable/api_python/communication/mindspore.communication.get_process_group_ranks.html)。PyTorch 见 [distributed API 索引](https://docs.pytorch.org/docs/stable/genindex.html)。以下两行分属不同训练栈，在分布式初始化后按实际版本选用，参数来自框架已创建的业务组。

```python
members = mindspore.communication.get_process_group_ranks(group_name)
members = torch.distributed.get_process_group_ranks(process_group)
```

省略 MindSpore 组名会查询世界组。接口只能查询已知组。若已有完整组导出，直接采集。否则在建组处增加一次导出，组重建时更新，无需每步遍历。依赖图可按训练计划缓存，动态路由、重试和实际操作序号需按发生情况修正。

### 主机侧只读采集

```bash
npu-smi info -l
npu-smi info -m
npu-smi info -t spod-info -i "$npu_id" -c "$chip_id"
npu-smi info -t hccs -i "$npu_id" -c "$chip_id"
hccn_tool -i "$chip_phy_id" -lldp -g
cat /etc/hccn.conf
```

先用前两条和资产映射确定各参数。hccn_tool 使用芯片物理 ID，按机型核对，串行执行。交换侧由网管提供 LLDP 邻居、接口清单、HCCS 映射及变更历史。仅对实际支持的设备使用对应命令。

### 网络关系的可信范围

示意候选链为 r0 → 主机 a 网卡 → Leaf A 下行口 → 上联 → Spine → Leaf B → 主机 b 网卡 → r2。每条物理边存两端设备、接口、平面、来源和有效期。LLDP 证明相邻，转发表与路由快照给出候选路径。若要证明操作确实经过某口，需要操作与流的对应、当时的转发或流级遥测以及切换记录。多路径允许多条实际路径。特定部署支持 [HCCS 切换和 RoCE 借轨](https://support.huaweicloud.com/intl/zh-cn/usermanual-server-modelarts/usermanual-server-0037.html)，备用 IP 只能说明配置可能性。

## 接入本系统

1. [快照导入器](../src/import_rank_snapshots.py)已读取 Kubernetes、RankTable、inventory、communication_groups 和 fabric_links。现场先验证 hostIP、Node UID、device_id、AscendReal 分配令牌能唯一连接。名称型 server_id、无表启动或不同分配注解需先适配。
2. [时间查询](../src/training_topology.py)按故障发生时刻选历史关系。每条关系保留来源及有效区间，发生重调度、换卡、重建组或改线时结束旧版本。禁止把静态候选路径写入 verified_paths。
3. 按[逐 rank 时间字典](../../../deploy/docs/A3-rank-timing.md)连接事件。首轮验收选一个真实作业、两个连续通信组、一个桶，要求能从等待者回查上游生产者并落到唯一物理设备。另测重启前后同号 rank 不串联、缺组信息不归因、无实际路径证据只列候选端口。

本指南为采集设计。现场的组导出、设备映射、网络路径及时间精度仍需用客户样本验证。
