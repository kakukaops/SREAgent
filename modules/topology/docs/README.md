# 拓扑与监控大盘

命令在仓库根目录执行。

## 夜莺原生服务器蜂窝大盘

使用实际后端回放输出中的诊断报告，生成 Prometheus 主机／卡状态和夜莺导入模板。测试 Prometheus 中的 `server-status` job 抓取固定路径 `/server-status.prom`。

```bash
python -m modules.topology.src.n9e_server_dashboard "$SRE_REPLAY_DATA/topology.json" /tmp/sre-topology-joined /tmp/sre-n9e-dashboards \
  --exposition "$SRE_REPLAY_DATA/server-status.prom"
python -m modules.topology.src.provision_topology_dashboard --url http://127.0.0.1:17086 --group 1 --prometheus http://127.0.0.1:29090 --a3-fabric
```

命令提示输入现有夜莺的管理员密码。上面的 Prometheus 地址适用于本仓库使用宿主机网络的 Demo 夜莺，其他部署用夜莺容器可达的地址。需要单独试装时才使用 `modules/simulation/topology-dashboard.compose.yaml`。安装器先建一张共享服务器详情盘，再建四个超节点的总览，并按实际 ID 填充点击跳转链接。页面采用夜莺原生蜂窝图。顶部两块面板分别显示 RoCE 与灵衢交换机，下面四块超节点面板每格代表一台服务器。只有经诊断定界的交换机显示红色。状态按最高严重度聚合，红色为同机存在首发嫌疑卡、黄色为观测影响、浅红为候选交换机覆盖内未观测受影响、灰蓝为无异常标记。点击服务器后，可在八张卡的状态面板继续点单卡，查看该 NPU 的频率和计算活跃度。单卡详情按芯片与网络健康、计算与运行环境、HBM 与 ECC、HCCS 与 SIO、RoCE 与光模块分区。指标名称与官方原始字段的对应关系见 [NPU 指标目录](../../observability/src/npu_metric_catalog.py) 和 [MindCluster NPU Exporter Prometheus 指标说明](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/06_api/00_npu_exporter/01_prometheus_metrics_api.md)。光模块面板使用 Atlas 900 A3 SuperPoD 的示例口径，现场需按具体机型与 Exporter 版本确认。该发布流程使用模拟诊断快照，客户实时接入需要单独配置状态刷新。


全量模拟 NPU 的背景快照每 120 秒采集一次，动态时序每 5 秒采集一次，仅覆盖四个故障场景各三张代表卡。单卡慢展示降频与温度变化，灵衢异常展示 HCCS 带宽和 CRC，交换机异常展示 RoCE 拥塞，路径证据不足场景额外包含 HBM/ECC 的独立演示信号，用于核对大盘显示与诊断证据边界。故障码 900001 是演示值。旧回放目录可用 `python -m modules.simulation.src.generate_training_topology "$SRE_REPLAY_DATA" --refresh-npu` 更新 NPU 样本与采集配置，再重启回放 Exporter 和 Prometheus、重新导入夜莺大盘。采集继续由后台模拟开关控制。

全景盘还包含训练 Step 耗时、设备与训练事件摘要，以及灵衢 L1、灵衢 L2 和 RoCE 设备入口。顶部“回放场景”切换训练和事件，“模拟故障 / 超节点 / 灵衢子平面”用于物理互联面板。卡级频率和计算活跃度统一使用单卡指标源，五个训练场景的 Prometheus 快照只保留 Step 和逻辑交换机证据。旧版独立互联总览可用安装器的 `--archive-obsolete-overview /path/to/new-backup.json` 备份并移除。
