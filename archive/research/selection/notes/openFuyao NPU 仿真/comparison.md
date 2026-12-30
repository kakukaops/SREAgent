# openFuyao 部署与 SREAgent 验证范围

## 有哪些可自建或可申请的 openFuyao 环境？

### Takeaway
v26.09 有可下载的开源管理与调度平台，可在普通 CPU 主机跑 AIO 验证编排与控制面。公开资料另有 UB 软件开发仿真线索，未验证可供 SREAgent 使用的无卡全栈训练或公共真卡实验室申请入口。

### Cited Findings
- 官方快速入门支持单节点业务集群 All-In-One，推荐两个节点分别承载引导与业务集群，最小业务节点 8 核、16 GB、100 GB 系统盘，引导节点 2 核、4 GB、100 GB。支持 openEuler 或 Ubuntu 等列明的 ARM64/x86_64 组合，安装工具建议干净环境。仅验证 openFuyao 管理面和应用部署时无专门 NPU 要求。 [v26.09 快速入门](https://docs.openfuyao.cn/zh/docs/v26.09/quick_start.html) · [安装须知](https://docs.openfuyao.cn/zh/docs/v26.09/cluster_installation_guide/environment_preparation/before_you_start.html)
- NPU Operator 安装和编排 NPU 运行组件，如节点发现、驱动/固件、设备插件等。v26.09 的 vNPU 产品说明明确以一张物理 NPU 为资源，软硬切分、DRA 或设备共享不会凭空产生可执行训练的硬件。 [v26.09 NPU Operator 用户指南](https://docs.openfuyao.cn/en/docs/v26.09/user_guide/npu_operator.html) · [v26.09 发行公告](https://www.openfuyao.cn/zh/blogs/blogsList/openFuyao-26-09-released/)
- v26.09 的超大规模集群指南覆盖真实的 Volcano 组调度和拓扑调度、正式训练、监控闭环，关联的容量仿真为集群监控压力测试。正式训练和容量仿真是不同实验。 [超大规模集群](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/sig-large-scale-cluster/user_guide/large_scale_cluster.html) · [VictoriaMetrics 最佳实践](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/sig-large-scale-cluster/best_practice/best_practices_for_ultra_large_scale_cluster_monitoring_based_on_the_victoriametrics_software_stack.html)
- 华为云开发者社区文章描述 Minikube＋openFuyao 模拟灵衢超节点、UB Controller/CRD、资源调度和热迁移。官方 SIG 仓库中的轻量级 UB DT、高频 UB API Mock 和导入 UB 应用二进制做功能验证的云端仿真，存在于路线图，公开仓库进展栏写的是推动仿真服务开放。不能以文章/路线图为据保证公开申请可用或输出 HCCL/torch_npu 训练 Profile。 [华为云开发者实践](https://bbs.huaweicloud.com/blogs/470820) · [openFuyao SIG-UB](https://gitcode.com/openFuyao/sig-ub-enable)
- 公开 OpenUSim 是独立的 UB 网络模拟器，包含拓扑、流量、队列、拥塞、链路故障与模拟 trace/日志，适合构造有标签的网络场景。官方 CANN NPUSim 是另一个独立项目，其范围为算子开发的 SoC 级仿真、指令级精度与性能验证。 [OpenUSim 仓库](https://gitcode.com/open-usim/openusim) · [NS-3-UB 仓库](https://gitcode.com/open-usim/ns-3-ub) · [CANN NPUSim 仓库](https://gitcode.com/cann/npu-simulator)

### Inferences
- 已有 K8s 环境中应先选需要的控制面或调度组件做兼容性试验。若需要验证完整 openFuyao 平台，使用独立干净 VM 符合文档，避免把安装到既有 A5 kind 作为默认路线。
- 对接社区时，最小可交付需求是一个有 namespace 只读访问能力的真实多卡实验环境，支持指定 workload、导出不同 rank 的 Profiling 及监控和日志，提供 CANN/芯片型号/集群版本。如果只能申请 UB 二进制功能仿真，只增加网络协议场景验证。

### Gaps
- 未进行安装实测。未看到可立即自助申请的 openFuyao 公共真卡训练实验室、具备 K8s API 和真实 HCCL/Profile 的免费环境，也未核实 Minikube＋UB 仿真包的具体可下载入口。
- 不能证明 openFuyao Volcano/设备插件直接消费当前 KWOK A5 数据模型。要实测相同资源名、节点/Pod 注解、拓扑对象、调度器插件版本与 Prometheus 标签映射。

## 对 SREAgent 能补哪些验证能力？

### Takeaway
现有 KWOK 仿真覆盖故障到告警和 Agent 回写，真实 Profile 回放覆盖 NPU 性能证据解释。openFuyao 对本项目的新增价值集中在使用真实控制器与调度决策验证 K8s 取证，以及真 NPU 到位后的目标平台部署验证。

### Cited Findings
- 既有项目通过 KWOK + MindCluster Simulator 的 A5 模板，利用虚拟卡 DeviceInfo 故障注入，以实际 Prometheus、夜莺、证据查询验证告警触发和恢复关联。虚拟节点不执行真实训练容器。 [项目 A5 演练说明](../../../../../demos/README.md#a5-superpod-设备故障演练) · [本地 A5 演练实现](../../../../../demos/a5_demo.py) · [MindCluster Simulator](https://gitcode.com/dongpeng18/mindcluster-simulator)
- 已有官方双 rank 样例，经原始 SQLite、分析摘要及 MindStudio Profiler Agent 接入夜莺，验证 Step/rank/device 和原始 DB 的关联。采样只覆盖部分 rank，原生在线采集、与同次真机 K8s 告警的因果链仍待验。 [项目 Skill](../../../../../modules/step_trace/skills/training-slow-step/SKILL.md) · [官方系统调优公开样例](https://msinsight.readthedocs.io/zh-cn/26.1.0/zh/quick_start/system_tuning_quick_start.html)
- PyTorch DDP 支持对进程组广播和同步梯度。CPU+Gloo 可跑实际分布式进程和计算，施加 CPU 限流能创建可测的作业级因果。 [PyTorch DDP 设计说明](https://docs.pytorch.org/docs/stable/notes/ddp) · [现有 CPU 演练](../../../../../demos/slow_worker.py)

### Inferences
- 在现有 kind 上用真实 worker 的两个 Pod 跑 CPU DDP＋Gloo 并只限流一个 Pod，可验证 Step→rank→Pod UID→cgroup 限流→其他 rank 等待→恢复。这个实验可先推进，openFuyao 对该链路缺失处无必要依赖。
- 仅在目标客户采用 openFuyao，或需要验证拓扑感知/Gang 调度真实失败所产生日志与事件时，优先增加 openFuyao POC。可选足够资源/资源不足或不满足拓扑两组反例，检查 PodGroup、Pod 分配、scheduler Events 及 Agent 报告能否据此区分 NPU 不足和拓扑/组调度约束。A5 器件状态故障仍由现有仿真注入，优先实测组件能否消费模拟对象。
- 对 HCCL/采集验证，离线用更多真机历史样本回放。真机窗口最小从同机两张可 HCCL 互通的卡起，有目标跨节点案例时另需两个节点、对应设备与通信网络遥测。日志、告警不可用独立注入代替真实因果。

### Gaps
- 目前缺同一个真实 NPU 作业的在线采集、异常注入和恢复全链路，以及客户环境的 MindCluster/OpenFuyao 对象字段和权限实际兼容性。
