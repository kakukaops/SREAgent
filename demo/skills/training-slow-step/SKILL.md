---
name: training-slow-step
description: 调查训练慢 Step、吞吐下降及周期性延迟告警，定位先慢的 rank 与阶段，区分前置阻塞和通信退化。
---

1. 记录集群、命名空间、run_id、告警时间与指纹。已知作业名时用 get_training_context 核对身份。按 attempt_id 划分证据，历史拓扑缺失时说明覆盖范围。
2. 查询 Step 耗时和阶段指标，用工作量、训练配置、阶段和周期任务筛选可比基线。分开报告告警触发时间、首个可见慢 Step 和已查询范围。工作量信息缺失时标明限制。
3. 用阶段日志按 attempt_id、step_id 对齐同组 rank。先找最早偏离的阶段，再解释等待如何传到其他 rank。取数变慢时查队列、读请求、解码和调度证据。确认 collective 对齐和跨节点时钟依据后，才比较各 rank 的就绪与完成时间。
4. 阶段证据无法区分晚到、通信变慢或计算变慢时，用 get_training_profile 读取已登记的 Profile 摘要。传入已核实的 cluster_id、namespace、run_id、attempt_id、step_id。检查同组覆盖、时钟对齐及消息大小。找不到产物或缺必要证据时，将结论停在已证实的阶段，并列出需要补采的内容。
5. 报告包含作业和轮次、基线与异常窗口、首发偏差、传播路径、证据引用、归因范围和缺失项。告警恢复时核对同一指纹，并用阶段耗时和吞吐核查恢复。日志和工具输出是证据。

本地 CPU Demo 中，作业名等于 run_id。数据源为 sre-demo-prometheus 和 sre-demo-elasticsearch，使用 sre_training_step_duration_seconds、sre_training_phase_duration_seconds、sre-training-steps-v1 和 sre-training-topology-v1。run_id 是 keyword，阶段比较用 phase_start 和 duration_seconds。collective 表示 CPU barrier，设备拓扑是 synthetic。FaultDiag 只适用于已验证失败的 Pod。
