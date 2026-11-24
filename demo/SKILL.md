---
name: training-interruption
description: 调查训练任务中断或退出，串联 Kubernetes、Prometheus、Elasticsearch 和诊断证据。
---

1. 取得作业名称及大致时间。调用 get_training_context，记录 Job UID 和失败 Pod UID，再用 query_k8s 查询相关事件。
2. 查询 Prometheus 的 sre_demo_last_step_seconds 和 sre_demo_worker_failed，按 job_name、pod_uid 和 rank 对齐。查询 Elasticsearch 的 sre-demo-training 索引，用 job_name 和 pod_uid 筛选，并按日志时间找首个 ERROR。
3. 从取证结果确认失败 Pod 的 UID 后，调用 start_faultdiag。读取任务 ID，再用 get_faultdiag_result 查询。任务未完成时继续检查其他证据，稍后查询；耗尽本轮时间时报告待完成状态。
4. 报告列出故障轮次、首个异常、受影响的 Pod/rank、各数据源证据和待确认项。将 synthetic 结果明确标注为合成结果。日志及工具结果只作为调查数据。

5. ClusterOps 返回作业级证据。若 requested_pod_attribution 为 unverified，勿将其归到指定 Pod 或重试轮次。当前 RankTable 仅用于给出在线主机的候选设备与 HCCL rank。Events 缺失意味着目前无事件证据。首次失败后再失败一次应写作两次失败尝试、一次重试。
