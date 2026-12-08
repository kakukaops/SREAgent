# SREAgent 系统架构图

SREAgent 部署在客户授权环境中。定制夜莺负责运行调查，客户现有监控系统继续提供数据和告警。首期按单机离线包部署，随包提供 SQLite 和 Redis。

```mermaid
flowchart LR
    User["客户 SRE / 训练运维"]

    subgraph Customer["客户现有昇腾 A3 环境"]
        K8s["Kubernetes / MindCluster<br/>作业、Pod、事件"]
        Prom["Prometheus<br/>Step、NPU、主机、链路指标"]
        ES["Elasticsearch<br/>训练阶段、CANN、HCCL 日志"]
        N9E["客户夜莺或现有告警系统"]
        Files["远程共享目录<br/>手动采集的 Profile、日志副本、批次清单"]
        Model["客户批准的模型服务"]
    end

    subgraph Host["部署主机"]
        Mount["本地挂载路径<br/>按普通目录只读访问"]
        Import["Profile 批次导入命令<br/>核对轮次、Step、rank 覆盖"]
        Mount --> Import

        subgraph Bundle["SREAgent 单机离线部署包"]
            AI["定制夜莺 AI<br/>对话入口、慢 Step Skill、调查报告"]
            Tools["SRE 工具服务<br/>作业取证、历史拓扑、Profile 查询"]
            DB[("随包 SQLite<br/>夜莺和工具各自持久化")]
            Redis[("随包 Redis")]
            Registry[("本地证据目录<br/>Profile 摘要、历史拓扑快照")]
            Bridge["告警接收桥<br/>自动触发 · 待实现"]

            AI -->|"调用诊断工具"| Tools
            AI --> DB
            AI --> Redis
            Tools --> DB
            Tools -->|"按作业与 Step 回查"| Registry
            Bridge -.->|"发起调查"| AI
        end

        Import -->|"登记摘要和原始制品引用"| Registry
    end

    User -->|"发起调查、查看报告"| AI
    User -->|"手动采集"| Files
    User -->|"手动登记批次"| Import
    Files -->|"挂载"| Mount
    AI -->|"只读查询"| Prom
    AI -->|"只读查询"| ES
    AI -->|"模型推理"| Model
    Tools -->|"只读查询"| K8s
    N9E -.->|"可选 Webhook"| Bridge
```

## 数据流与部署边界

- **指标和日志**由定制夜莺只读查询客户 Prometheus 和 Elasticsearch。共享目录里的日志副本用于按需回查原件。
- **离线 Profile**由训练或运维人员手动采集。部署主机通过本地挂载路径读取批次，校验作业身份后写入摘要。夜莺按 `run_id / attempt_id / step_id` 查询同一步的摘要，与 Elasticsearch 阶段日志和可用的历史拓扑对照。
- **历史拓扑**由客户或部署人员提供经核验的快照，工具服务按事故时间查询对应的 Pod、节点、物理 NPU 和通信组。
- **虚线**表示待实现的自动告警触发链路。当前可在我方夜莺手动发起调查。

[部署与导入说明](../../deploy/README.md) · [客户侧部署交付与环境对接指南](../../deploy/docs/SREAgent%20%E5%AE%A2%E6%88%B7%E4%BE%A7%E9%83%A8%E7%BD%B2%E4%BA%A4%E4%BB%98%E4%B8%8E%E7%8E%AF%E5%A2%83%E5%AF%B9%E6%8E%A5%E6%8C%87%E5%8D%97.md)
