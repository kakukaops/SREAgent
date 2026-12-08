# 昇腾 A3 官方资料归档

归档保留 16 份可核验的官方原件。各版本用于对照本地安装与现场实物，产品范围按引用文件原文及实际采集结果确认。两份旧版 PDF 用作历史字段参考。执行 `sha256sum -c SHA256SUMS` 校验文件。[SHA-256 清单](SHA256SUMS)

## 业务与分析

| 本地文件 | 版本、用途和官方出处 |
| --- | --- |
| [Ascend PyTorch Profiler 指南](业务与分析/Ascend-PyTorch-Profiler-指南-v2.7.1-26.1.0.md) | Ascend/pytorch v2.7.1-26.1.0 中文版。数据库表、通信 JSON、`STEP_TIME` 和 `StepTraceTime` 单位。主线英文资料的同名字段使用不同单位，须用现场版本和样本验证。[官方原文](https://raw.githubusercontent.com/Ascend/pytorch/v2.7.1-26.1.0/docs/zh/ascend_pytorch_profiler/ascend_pytorch_profiler_user_guide.md) |
| [CANN HCCL 运行时日志](业务与分析/CANN-HCCL-日志字段-9.0.html) | CANN Community Edition 9.0。核对 `LocalRank Key Info`、`userRank`、`hostIp`、`devicePhyId`、`deviceIp` 和通信配置日志。[官方原文](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/900/API/hcclug/hcclug_000024.html) |
| [MindStudio Insight 用户指南](业务与分析/MindStudio-Insight-7.0.RC3-用户指南-01.pdf) | 7.0.RC3 01，2025-04-24，139 页。用来对照集群分析、通信矩阵和界面操作。[官方 PDF](https://www.hiascend.com/doc_center/source/zh/mindstudio/70RC3/msinsightug/msascendinsightug/MindStudio%20Insight%207.0.RC3%20%E7%94%A8%E6%88%B7%E6%8C%87%E5%8D%97%2001.pdf) |

## 计算与设备

| 本地文件 | 版本、用途和官方出处 |
| --- | --- |
| [NPU Exporter Prometheus 接口](计算与设备/npu-exporter-Prometheus-接口-v26.2.0.md) | MindCluster v26.2.0。指标名、类型、单位、产品适用范围和标签组，涵盖 NPU、HBM、ECC、光模块、HCCS、RoCE、SIO 等。[官方原文](https://raw.githubusercontent.com/Ascend/mind-cluster/v26.2.0/docs/zh/scheduling/06_api/00_npu_exporter/01_prometheus_metrics_api.md) |
| [NPU Exporter 部署说明](计算与设备/npu-exporter-部署说明-v26.2.0.md) | MindCluster v26.2.0。配置目录、采集组、指标开关、周期、版本及部署条件。[官方原文](https://raw.githubusercontent.com/Ascend/mind-cluster/v26.2.0/docs/zh/scheduling/05_developer_guide/00_installation_deployment/00_manual_installation/03_npu_exporter.md) |
| [数据信息说明工作簿](计算与设备/数据信息说明.xlsx) | 上游固定提交 `e1c32ef724c33fe4be2de226c3ce7e8af204085b`。查指标和数据字典，现场需核验组件版本及型号适用范围。[官方原件](https://raw.githubusercontent.com/Ascend/mind-cluster/e1c32ef724c33fe4be2de226c3ce7e8af204085b/docs/zh/resource/%E6%95%B0%E6%8D%AE%E4%BF%A1%E6%81%AF%E8%AF%B4%E6%98%8E.xlsx) |
| [NPU Exporter 使用的 HDK 接口](计算与设备/NPU-Exporter调用的HDK接口.xlsx) | 上游固定提交 `e1c32ef724c33fe4be2de226c3ce7e8af204085b`。核对 exporter 底层 HDK 调用和来源。[官方原件](https://raw.githubusercontent.com/Ascend/mind-cluster/e1c32ef724c33fe4be2de226c3ce7e8af204085b/docs/zh/resource/NPU-Exporter%E8%B0%83%E7%94%A8%E7%9A%84HDK%E6%8E%A5%E5%8F%A3.xlsx) |

## 网络与拓扑

| 本地文件 | 版本、用途和官方出处 |
| --- | --- |
| [A3 HCCN 使用导读](网络与拓扑/A3-HCCN-使用导读-26.1.html) | A3 HDK 26.1。读法、平台差异和 `-i` 的芯片物理 Die ID。 [官方原文](https://www.hiascend.com/doc_center/source/zh/HDK/2610/A3/A3HCCN/hccntool_004.html) |
| [A3 HCCN 统计字段](网络与拓扑/A3-HCCN-统计字段-26.0.RCx.html) | A3 HDK 26.0.RCx。PFC、CNP、ECN、重传、FCS、字节、方向、端口状态与适用产品。 [官方原文](https://www.hiascend.com/doc_center/source/zh/HDK/260RCx/A3/A3HCCN/a3hccntoolrcx-039.html) |
| [A3 RankTable](网络与拓扑/A3-RankTable-CANN-9.0.html) | CANN 商用版 9.0。节点内物理 Device、SDID、Rank、网口/IP、备用网口和逻辑超节点。 [官方原文](https://www.hiascend.com/doc_center/source/zh/canncommercial/900/API/hcclug/hcclug_000066.html) |
| [FaultDiag 日志采集](网络与拓扑/FaultDiag-日志采集.md) | 上游固定提交 `e1c32ef724c33fe4be2de226c3ce7e8af204085b`。主机、Device、LCNE、BMC、交换机、HCCN 与离线来源结构，查 A3 对应小节。 [官方原文](https://raw.githubusercontent.com/Ascend/mind-cluster/e1c32ef724c33fe4be2de226c3ce7e8af204085b/docs/zh/faultdiag/ascend-faultdiag-toolkit/05_usage/02_log_collection.md) |
| [FaultDiag 诊断项说明](网络与拓扑/FaultDiag-诊断项说明.md) | 同一固定提交。光模块、连接、报错与产品适用范围。 [官方原文](https://raw.githubusercontent.com/Ascend/mind-cluster/e1c32ef724c33fe4be2de226c3ce7e8af204085b/docs/zh/faultdiag/ascend-faultdiag-toolkit/07_references/02_diagnosis_items.md) |
| [FaultDiag 故障分析报告](网络与拓扑/FaultDiag-故障分析报告.md) | 同一固定提交。NPU ↔ L1、L1 ↔ L2、NPU ↔ RoCE、交换机 ↔ 交换机的双端字段、SN、端口和光通道。 [官方原文](https://raw.githubusercontent.com/Ascend/mind-cluster/e1c32ef724c33fe4be2de226c3ce7e8af204085b/docs/zh/faultdiag/ascend-faultdiag-toolkit/05_usage/06_fault_analysis_report.md) |
| [MindCluster 附录](网络与拓扑/MindCluster-7.0.RC1-附录-RankTable.pdf) | 7.0.RC1 01，2025-04-30，43 页。第 9 章 `hccl.json`、第 10 章环境变量、第 11 章 Device Plugin 通信文件，作为历史参考。 [官方 PDF](https://www.hiascend.com/doc_center/source/zh/mindcluster/70rc1/clustersched/reference/appendices/MindCluster%207.0.RC1%20%E9%99%84%E5%BD%95.pdf) |
| [MindCluster Kubernetes 原生对象](网络与拓扑/MindCluster-Kubernetes-原生对象-v26.2.0.md) | MindCluster v26.2.0。Pod、设备分配注解、节点身份和对象配置。 [官方原文](https://raw.githubusercontent.com/Ascend/mind-cluster/v26.2.0/docs/zh/scheduling/06_api/12_k8s.md) |
| [MindCluster hccl.json 文件说明](网络与拓扑/MindCluster-hccl-json-v26.2.0.md) | MindCluster v26.2.0。Operator 生成方式、配置载体、容器挂载路径和 A3 字段示例。 [官方原文](https://raw.githubusercontent.com/Ascend/mind-cluster/v26.2.0/docs/zh/scheduling/06_api/14_hccl.json_file_description.md) |

## 在线补充材料

ModelArts Lite Server 的 PDF 直链下载返回 HTTP 403，保留超节点操作级重执行和切路/借轨的在线文档。云平台的型号和监控目录适用于文档列出的平台范围。[ModelArts 超节点文档](https://support.huaweicloud.com/intl/zh-cn/usermanual-server-modelarts/usermanual-server-0037.html)

FaultDiag Quick Start 提供离线交换机包链接，此归档保存采集和报告文档，交换机样例包留作现场解析适配参考。[官方 Quick Start](https://github.com/Ascend/mind-cluster/blob/e1c32ef724c33fe4be2de226c3ce7e8af204085b/docs/zh/faultdiag/ascend-faultdiag-toolkit/03_quick_start/quick_start.md)
