# SREAgent 客户侧部署架构图

一台客户授权的 Linux 主机运行整套 Docker Compose。随包提供定制夜莺、工具服务和 Redis，两个 SQLite 数据库分别随所属服务初始化。客户侧的训练、监控和模型服务按现场地址接入。

```mermaid
flowchart LR
    User["客户 SRE 浏览器"]
    Entry["客户批准的访问入口<br/>按需配置 HTTPS 反向代理"]
    Artifact["离线发行包<br/>镜像归档、Compose、配置模板、校验清单"]

    subgraph Host["客户部署主机"]
        Bind["宿主机发布端口<br/>夜莺默认 127.0.0.1:17086"]
        TopologyBind["全景页默认 127.0.0.1:18091"]
        Site["全景静态发布目录"]
        Mount["客户共享目录的本机挂载点<br/>Profile 制品和批次清单"]
        Import["主机上的 Profile 导入命令"]
        Input["部署目录 ./input<br/>kubeconfig、Profile 摘要、历史拓扑快照"]

        subgraph Network["Compose 服务网络"]
            N9E["定制 Nightingale 容器<br/>HTTP :17086"]
            Tools["SRE 工具容器<br/>HTTP :8086"]
            Redis["Redis 容器<br/>TCP :6379"]
            Topology["可选全景拓扑容器<br/>HTTP :8091"]
            Admin["可选 Profile 管理后台<br/>默认宿主机 127.0.0.1:18090"]
            N9E -->|"工具 HTTP · 共享令牌"| Tools
            N9E -->|"redis:6379"| Redis
        end

        subgraph Volumes["Docker 持久卷"]
            NV[("nightingale-data<br/>n9e.db")]
            TV[("tools-data<br/>tools.sqlite3")]
            RV[("redis-data<br/>Redis AOF")]
        end

        Bind -->|"宿主机端口映射"| N9E
        TopologyBind -->|"宿主机端口映射"| Topology
        Topology -->|"只读挂载"| Site
        Mount -->|"只读读取"| Import
        Mount -->|"只读挂载"| Admin
        Admin -->|"预览和确认导入 · 写 profiles/"| Input
        Import -->|"登记摘要到 profiles/"| Input
        Tools -->|"只读挂载为 /input"| Input
        N9E -->|"/var/lib/sreagent"| NV
        Tools -->|"/state"| TV
        Redis -->|"/data"| RV
    end

    subgraph Site["客户现有服务"]
        Prom["Prometheus 或已验证的兼容源"]
        ES["Elasticsearch"]
        Model["客户批准的模型服务"]
        K8s["Kubernetes API / MindCluster"]
        Diag["ClusterOps Agent Core<br/>按需启用"]
        Share["客户共享文件系统"]
    end

    Artifact -->|"校验、导入镜像、启动 Compose"| Network
    Alerts["客户告警系统 · 现场配置"]
    Alerts -.->|"授权 Webhook"| Tools
    User --> Entry
    Entry --> Bind
    Share -->|"客户侧挂载"| Mount
    Tools -->|"按事故窗口只读查询"| Prom
    Tools -->|"按事故窗口只读查询"| ES
    N9E -->|"模型 API"| Model
    Tools -->|"只读 kubeconfig"| K8s
    Tools -.->|"可选诊断"| Diag
```

| 部署项 | 当前做法 |
| --- | --- |
| 访问入口 | 由 `SRE_HTTP_BIND` 和 `SRE_HTTP_PORT` 控制宿主机发布地址，默认仅本机可访问。需要从其他机器访问时，按现场要求配置反向代理或调整监听和访问控制。 |
| 内部服务 | 工具服务和 Redis 无宿主机端口映射。两端通过环境配置使用同一个工具令牌。 |
| 文件访问 | Profile 可在主机用命令导入，也可用独立后台预览并确认导入。工具容器只读挂载 `./input`。启用后台时，仅后台获得对 `./input/profiles` 的写权限。 |
| 全景拓扑 | 使用可选 Compose 服务独立发布，默认只监听宿主机回环地址。客户访问通过批准的认证入口。 |
| 数据备份 | 维护三个命名卷及站点配置。备份和恢复时同时考虑 `./input` 内的证据及配置文件，并按客户要求管理凭据。 |
| 告警接入 | 工具服务支持告警 Webhook 入队、去重与恢复复查，已通过本地模拟验证。客户侧需验收回调可达性、鉴权和事件字段。 |

[当前 Compose 配置](../compose.yaml) · [离线部署说明](../README.md) · [系统架构图](../../docs/system/SREAgent%20%E7%B3%BB%E7%BB%9F%E6%9E%B6%E6%9E%84%E5%9B%BE.html)
