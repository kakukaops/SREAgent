# A3 节点内部与超节点交换结构

## 一台机器有几张卡，384 又指什么

### Takeaway
建议以华为团队公开的 CloudMatrix384 作为可定量还原的实例，并标出 Atlas 900 A3 产品页及 MindCluster 的不同计数视角。客户部署以现场实物和配置为准。

### Cited Findings
- [Atlas 900 A3 SuperPoD 产品页](https://e.huawei.com/cn/products/computing/ascend/atlas-900-a3-superpod) 展示 12 计算柜、4 总线设备柜，最多 384 NPU 和 192 CPU，支持多种逻辑超节点规模。
- [华为团队 CloudMatrix384 论文 §3.3 图3–5](https://arxiv.org/html/2506.12708v2#S3.SS3) 描述 48 个计算节点，每节点 8 个 910C 双 Die 封装和 4 CPU。每颗封装有两个计算 Die。384 个 NPU 对应 768 个 Die，不能直接写成作业的 rank 数。
- [MindCluster 7.0 RC1 Atlas 900 A3 亲和规则](https://www.hiascend.com/doc_center/source/zh/mindcluster/70rc1/clustersched/dlug/dl_affinity_0007.html) 文中每节点 8 个 HiAM，每模组两个按调度口径编号的处理器，如 0 和 1 经 SIO 互联，模组间用 HCCS-L1，计算节点间用 HCCS-L2。该示例 sp-block=32 的 64 处理器任务划为两组，每组两台 16 处理器节点，同逻辑组用 HCCS，跨组用 RoCE。此处 Pod 的 rank 序号不能直接替代每个训练进程的 global_rank。
- [HDK A3 HCCN 26.0 RCx](https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html) 的 -i 是芯片物理 ID，Atlas 9000 A3 范围 0–7，Atlas 900 A3 / 800T A3 范围 0–15。严禁将 9000 和 900 混写。

### Inferences
- 建模先对照机型和资源计量口径，分列封装、芯片物理 ID、进程可见编号和 rank。图中明确 48×8=384 和 48×16=768 的单位。

### Gaps
- 无法推断客户具体机型、暴露设备数和组内成员。

## 两台计算节点怎样互联

### Takeaway
用 CloudMatrix384 的图4和图5画一张缩略图，再放大一个子平面，标注连线完整规律和省略项。

### Cited Findings
- [CloudMatrix384 论文 §3.3.2–3.3.3](https://arxiv.org/html/2506.12708v2#S3.SS3.SSS3) 每节点有 7 颗板载 L1 UB 交换芯片，接本地 8 个 NPU 和 4 个 CPU。通信柜放 L2。L2 分成 7 个独立子平面，每个有 16 颗 L2 交换芯片，每颗 48 个 28 GB/s 口。每台节点第 i 颗 L1 向第 i 个子平面的 16 颗 L2 各接一条上联。设计上无带宽超售。L1/L2 表示交换层次，并非 OSI 层。
- [CloudMatrix384 论文 §3.2–3.3](https://arxiv.org/html/2506.12708v2#S3.SS2) 每 Die 到 UB 单向 7×224 Gb/s = 196 GB/s，单封装单向 392 GB/s，双向合计 784 GB/s。每 Die 另有 RDMA 接口单向至多 200 Gb/s，整节点 3.2 Tb/s。此云架构将跨超节点 RoCE 同连接调度、监控和存储的 VPC 网络分离。此为理论接口能力，不能当作集合通信吞吐基线。
- [华为云 Snt9b23 专项文档](https://support.huaweicloud.com/intl/zh-cn/usermanual-server-modelarts/usermanual-server-0037.html) 给出 HCCS 平面 L1-1520 与 L2-1520 之间采用光互联，多路径可切换，RoH/RoCE 另有借轨。该特性有具体型号和配置限制，切勿外推到全部 A3。

### Inferences
- 由图5可推得七张 48×16 的二部图。校验单平面上联 48×16=768，七平面 5376 条，每节点 112 条。数字是 L1–L2 连接数，不代表机箱、光模块或独立线缆数量。示例 A.Die → A.L1[3] → P3.L2[5] → B.L1[3] → B.Die，另可经 P3.L2[8]。画实线示例和虚线候选即可。若仅 A 到 P3.L2[5] 这条边出错，查两端口；若多个节点通向同一 P3.L2[5] 的边同期异常，查共享芯片及所在板卡电源等。切勿凭关联确定因果。

### Gaps
- 论文的 UB 设计图、MindCluster 的 HCCS 调度说明与云场景的 1520 故障机制应各自标注来源。公开例子无法推出实际子平面到机柜、板卡、面板口、拆分通道、光模块 SN 的映射。需核对实装接线表和转发证据。
