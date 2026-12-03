# openFuyao 的无硬件测试边界

## openFuyao 能模拟什么？

### Takeaway

openFuyao v26.09 已发布 NPU 纳管、DRA、vNPU 和 SuperPod 拓扑调度能力。可据其 Kubernetes 对象和监控契约扩展现有 KWOK 回归。公开证据支持调度、拓扑和观测模拟，尚未发现可替代真实整机训练的 openFuyao 模拟器。

### Cited Findings

- v26.09 发布说明中的 vNPU 在一张物理 NPU 上进行软切分或硬切分。NPU Operator 处理设备发现、驱动和分配。DRA 通过 ResourceSlice、DeviceClass、CDI 管理真实设备，v26.09 文档对 910B、310P、910C 单 die 和双 die 明确列出不同支持边界。[版本发布](https://www.openfuyao.cn/zh/blogs/blogsList/openFuyao-26-09-released/) · [DRA 指南](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/npu_dra_plugin.html)
- SuperPod 控制器基于 UBS 发现拓扑并维护 `SuperPod` CR，可联动生成 Volcano `HyperNode`。独立 `superpod-exporter` 向 Prometheus 暴露成员关系、内存借用、共享内存和 URMA 设备信息。v26.09 只支持 FM 组网拓扑。[SuperPod 指南](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/superpod_user_guide.html) · [发行版本说明](https://gitcode.com/openFuyao/docs/blob/master/docs/zh/release_notes/version_overview.md)
- 官方 SIG-UB README 列明基于 QEMU 构建 UB 超节点仿真、云端服务、UB API Mock、UB 应用功能测试及性能定性分析在规划范围，2026-04-10 进展明确开源的是 ubs-openstack-enable、ubs-k8s-enable。规划时间表本身无法证实云端服务上线，也不能证明支持 CANN/torch_npu/HCCL 真训练回放。[SIG-UB 官方仓](https://gitcode.com/openFuyao/sig-ub-enable)
- Eagle Eye 面向推理，向 Prometheus 和消息系统提供 Ray/K8s、推理引擎和设备指标。真实硬件监控读取 DCMI/NVML 或系统日志。其接口和指标可用于制定模拟或回放契约。[Eagle Eye 指南](https://docs.openfuyao.cn/zh/docs/v26.09/user_guide/eagle_eye_for_ai_inference.html)
- 独立的 CANN NPUSim 官方仓明确其定位为算子开发的 SoC 级仿真。源码社区有面向特定算子用例的多卡通信仿真开发记录，其产物为逐芯片/算子 trace，未给出可覆盖 Kubernetes 多节点的 PyTorch 训练、HCCL 与 Profile 采集闭环。[NPUSim 官方仓](https://gitcode.com/cann/npu-simulator) · [多卡产物修复开发记录](https://gitcode.com/cann/npu-simulator/pull/25)

### Inferences

- 对 SREAgent，复用 kind/KWOK，通过真实 CRD 结构和最小 fixture 写入 SuperPod/HyperNode 与已分配的 ResourceClaim 状态，或试装同版本调度控制器，可以先验真实 API 查询、权限、拓扑关联、规则告警和证据回查。对象由 fixture 生成时应标明 synthetic，不能验证硬件发现或分配执行。
- 降低测试受限的方式是把已有 A5 故障闭环和同一真实 NPU 事故 Profile/Step 日志按时间、作业、attempt、rank 回放的证据链分别验收。若要验证 Pod 资源限制如何导致实际训练 Step 变慢，在真 kubelet 节点上做 CPU DDP 受控故障。验证 HCCL、链路及采集开销仍需真卡或真实采集产物，合成数据不得与无关 CPU 作业拼成实测因果。

### Gaps

- 未找到可实际申请的官方 UB 仿真服务地址、环境配额和本地镜像，也未找到公开版本支持用无硬件节点运行端到端昇腾训练并导出兼容 MindStudio Profile 的证据。
- 未实测 openFuyao 控制器是否能在现有 kind/KWOK 环境中消费伪造 UBS 数据。适配前要分别验 CRD 静态回放和 Volcano/controller 实际调度。
