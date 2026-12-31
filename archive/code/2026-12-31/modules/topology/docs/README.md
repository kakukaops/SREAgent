# 拓扑与监控大盘

命令在仓库根目录执行。

## 夜莺原生服务器蜂窝大盘

使用实际后端回放输出中的诊断报告，生成 Prometheus 主机／卡状态和夜莺导入模板。测试 Prometheus 中的 `server-status` job 抓取固定路径 `/server-status.prom`。

```bash
python -m modules.topology.src.n9e_server_dashboard "$SRE_REPLAY_DATA/topology.json" /tmp/sre-topology-joined /tmp/sre-n9e-dashboards \
  --exposition "$SRE_REPLAY_DATA/server-status.prom"
python -m modules.topology.src.provision_topology_dashboard --url http://127.0.0.1:17086 --group 1 --prometheus http://127.0.0.1:29090 --a3-fabric
```

命令提示输入现有夜莺的管理员密码。上面的 Prometheus 地址适用于本仓库使用宿主机网络的 Demo 夜莺，其他部署用夜莺容器可达的地址。需要单独试装时才使用 `modules/simulation/topology-dashboard.compose.yaml`。安装器按业务组内的标识更新看板，并使用实际 ID 生成下钻链接。服务器故障全景从已采集服务器、候选和受影响数量，以及候选交换机名单开始。下方提供训练 Step 耗时、模拟事件、四个超节点的服务器蜂窝图和互联设备入口。服务器状态按最高严重度聚合，红色表示同机存在首发嫌疑卡，黄色表示观测影响，浅红表示候选交换机覆盖内尚未观测到影响，灰蓝表示无异常标记。点服务器查看 NPU 候选与影响范围，再按 rank 下钻到对应单卡。单卡先显示诊断状态、芯片与网络健康、演示故障码和计算证据，随后提供显存与互联指标。指标名称与官方原始字段的对应关系见 [NPU 指标目录](../../observability/src/npu_metric_catalog.py) 和 [MindCluster NPU Exporter Prometheus 指标说明](https://github.com/Ascend/mind-cluster/blob/master/docs/zh/scheduling/06_api/00_npu_exporter/01_prometheus_metrics_api.md)。光模块面板使用 Atlas 900 A3 SuperPoD 的示例口径，现场需按具体机型与 Exporter 版本确认。该发布流程使用模拟诊断快照，客户实时接入需要单独配置状态刷新。


全量模拟 NPU 的背景快照每 120 秒采集一次，动态时序每 5 秒采集一次，仅覆盖四个故障场景各三张代表卡。单卡慢展示降频与温度变化，灵衢异常展示 HCCS 带宽和 CRC，交换机异常展示 RoCE 拥塞，路径证据不足场景额外包含 HBM/ECC 的独立演示信号，用于核对大盘显示与诊断证据边界。故障码 900001 是演示值。旧回放目录可用 `python -m modules.simulation.src.generate_training_topology "$SRE_REPLAY_DATA" --refresh-npu` 更新 NPU 样本与采集配置，再重启回放 Exporter 和 Prometheus、重新导入夜莺大盘。采集继续由后台模拟开关控制。

按超节点与灵衢子平面筛选全景中的互联设备图，再点设备下钻。灵衢 L1、灵衢 L2 和 RoCE 详情首屏显示在线状态、CRC 采样覆盖和所选端口物理对端，下方依次查看链路错误、拥塞或吞吐等证据，以及设备状态和全端口清单。主看板的候选交换机名单来自诊断映射，互联设备图用于进入端口证据。旧版独立互联总览可用安装器的 `--archive-obsolete-overview /path/to/new-backup.json` 备份并移除。

已有拖尾筛查证据盘时，全景及服务器详情提供入口。需要还原某次诊断的证据时，从诊断报告打开对应调查轮次。

- [昇腾 A3 慢 Step 诊断拓扑构建指南](A3-diagnosis-topology.md)
