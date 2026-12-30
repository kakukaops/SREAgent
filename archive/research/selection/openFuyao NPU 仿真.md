# 用 openFuyao 扩展 NPU 运维仿真

**openFuyao 值得用来验证 NPU 集群管理、拓扑调度和告警取证。公开资料没有证实它能在无物理卡环境中运行分布式昇腾训练，产生真实 HCCL 遥测和 MindStudio Profile。** 现阶段可让已有 A5 仿真继续承担设备故障闭环，再用 openFuyao 补目标平台的拓扑和调度证据。训练侧的因果验证可用真实 CPU DDP 作业先做，昇腾性能归因可继续回放真机产物。若验收必须覆盖同一次 NPU 作业从异常到恢复的全链路，仍需要一段真实昇腾实验窗口。 [openFuyao v26.09 发布说明](https://www.openfuyao.cn/zh/blogs/blogsList/openFuyao-26-09-released/) · [SuperPod 指南](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/superpod_user_guide.html)

## 可自建的平台覆盖控制面和调度

v26.09 官方快速入门提供面向普通主机的 All-In-One 业务集群安装方式，适合验证管理面和应用部署。NPU Operator 负责发现设备及部署驱动、固件和设备插件。vNPU 以物理卡为资源做软切分或硬切分，DRA 提供 Kubernetes 设备申请和分配机制。空集群上可以验证 API、对象和控制面的操作。设备发现和实际分配仍需要设备或适配的模拟数据，能否直接消费现有 KWOK A5 的对象尚未实测。 [快速入门](https://docs.openfuyao.cn/zh/docs/v26.09/quick_start.html) · [NPU Operator](https://docs.openfuyao.cn/en/docs/v26.09/user_guide/npu_operator.html) · [NPU DRA 指南](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/npu_dra_plugin.html)

SuperPod 指南给出了 SREAgent 可以对接的具体证据。控制器基于 UBS 发现拓扑并维护 `SuperPod`，可与 Volcano `HyperNode` 联动。独立 exporter 提供成员关系、内存借用、共享内存及 URMA 设备指标。目标客户使用这套栈时，可以先复现对象和指标契约，再试装对应版本控制器，检查它是否真的生成这些证据。静态样本可验解析和查询，只有调度器实际做出决策时，才可验调度失败的因果和恢复。 [SuperPod 指南](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/superpod_user_guide.html)

## UB 仿真线索适合网络和软件功能测试

openFuyao 的 SIG-UB 路线图列出了 QEMU 超节点仿真、UB API Mock、UB 应用功能测试和云端服务，公开进展里明确开源了 Kubernetes 与 OpenStack 接入项目。华为云开发者文章也展示了 Minikube 和 openFuyao 的灵衢超节点软件实验。公开资料尚未核实可自助申请的仿真环境、可下载的完整镜像，以及对 CANN、`torch_npu`、HCCL 和 MindStudio Profile 的覆盖。建议联系 SIG 时直接问能否运行指定训练任务并导出各 rank 原始 Profile，而非只问是否有超节点模拟器。 [SIG-UB 仓库](https://gitcode.com/openFuyao/sig-ub-enable) · [开发者实践](https://bbs.huaweicloud.com/blogs/470820)

另有两个独立工具值得区分。OpenUSim 面向 UB 网络协议、拓扑、拥塞及故障仿真，可提供有标签的网络场景和模拟轨迹。CANN NPUSim 面向 SoC 和算子开发，可用于范围明确的算子验证。以目前公开范围，它们都没有提供已验证的 Kubernetes 分布式训练到 HCCL Profile 的完整环境。 [OpenUSim](https://gitcode.com/open-usim/openusim) · [CANN NPUSim](https://gitcode.com/cann/npu-simulator)

## SREAgent 可以用三个短实验推进验收

| 试验 | 可立即推进的验证 | 通过口径 |
| --- | --- | --- |
| **拓扑和调度取证** | 先在现有 KWOK 环境加符合 v26.09 的 SuperPod、HyperNode 和监控 fixture，随后在独立实验环境试实际 Volcano 拓扑及组调度 | 资源充分、资源不足和拓扑不满足三类样本能区分。报告可回查 Job、PodGroup、拓扑对象和调度 Events。真实调度验收以控制器输出为准。 |
| **训练侧故障因果** | 在真实 kubelet 节点跑两个 CPU DDP＋Gloo 训练 Pod，只限流一个 Pod | 同一 Step 的 rank 计算变慢、同伴同步等待、Pod cgroup 限流和解除后的恢复能够对齐。 |
| **昇腾证据诊断** | 补充来自同一次真机采集的日志、健康基线和更多 rank Profile，放进现有夜莺与 MindStudio 回放链路 | 报告能区分晚到等待和通信传输退化，证据不足时标明采样覆盖与时钟限制。 |

现有 A5 演练已在实际的 Prometheus、夜莺和工具查询中验证设备告警到恢复，虚拟节点负责提供模拟故障信号。官方双 rank 样例已验证原始 SQLite 到 Agent 分析。两条链分别提供设备侧和性能侧依据。若合成数据没有同一作业的因果关系，回归报告应分别标记来源。 [项目 A5 和 Profile 演练](../../../README.md) · [PyTorch DDP 设计说明](https://docs.pytorch.org/docs/stable/notes/ddp) · [MindStudio 官方样例](https://msinsight.readthedocs.io/zh-cn/26.1.0/zh/quick_start/system_tuning_quick_start.html)

## 真机窗口的最小申请范围

优先申请同一实例的两张可互通昇腾卡，核对设备型号、驱动、CANN 与 `torch_npu` 配套，允许自定义训练并导出 Step、各 rank 原始 Profile 和日志。要验从夜莺告警回查现场，再增加只读 Kubernetes 访问、Pod 归属和设备分配快照。跨节点链路问题则需要至少两个节点和相应网络指标。公开渠道尚未核实 openFuyao 提供上述权限的真卡环境，本次也未实际安装 openFuyao 或验证控制器与当前 KWOK 的兼容性。验证结论基于公开资料和已有项目实验。
