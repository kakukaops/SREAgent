# ModelArts 资源与自定义指标

## 默认指标有哪些，按什么维度看

### Takeaway
ModelArts 的默认作业页提供资源趋势，AOM 持有更细的容器和专属池节点指标。其公开目录中的芯片、互连、存储信号足以支撑多条排查分支，粒度与型号、驱动、池类型有关。

### Cited Findings

- ModelArts 控制台查看作业整体或具体任务/节点，默认运行中看最近 15 分钟，结束态看起止窗，可选择更细时间窗口。作业页资源数据保留 30 天。默认指标包括 CPU、内存、GPU/NPU、容器上下行网络速率及磁盘吞吐。NPU 显存旧通用指标标注即将废弃，分别迁移 Snt3 DDR 与 Snt9 HBM 指标。作业列表利用率提醒按 **worker-0 实例各卡平均值低于 50%**，与全作业或最慢 rank 的利用率是不同口径。[作业资源监控](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0015.html)
- AOM 的数据源是 `Prometheus_AOM_Default`，可按 `service_id=<训练作业ID>` 找容器指标，也可用 PromQL，官方示例的 1 分钟是统计周期选项，不能据此断定原始所有指标统一按 1 分钟采集。容器标签包括 `modelarts_service`、`service_id`、Pod 名 `instance_name`、`container_id`、`node_ip`、`cid`、项目/用户/池/队列标签。节点指标仅专属池采集，节点标签包括 `cid/node_ip/host_name/pool_id`，IB/RoCE 可用 `device_name/port`，NFS 可用 `filesystem/mount_point`。[AOM ModelArts 全指标与标签表](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/resmgmt-modelarts_0033.html)
- AOM 目录另外列主机 CPU/iowait、内存、块设备 IO 次数/总耗时/队列、NFS GETATTR/ACCESS/LOOKUP 等 backlog wait 与 RTT；列 NPU AI/Vector Core、AI CPU/控制 CPU、温度/频率/电压/功耗、HBM 容量/使用/带宽/温度、HBM 错误及隔离页。容器可见 NPU RoCE TX/RX 速率，专属池侧另有 pause/PFC、CRC/错误、retry、PSN 乱序/重复、CNP、部分光模块功率、HCCS 总量及按交换芯片的带宽和可用 credit。示例 `ma_node_npu_roce_new_pkt_rty_total`、`ma_node_npu_roce_rx_cnp_packets_total`、`ma_node_mountstats_getattr_rtt`。Snt9B23 的 HCCS 带宽项标驱动 24.1.RC3.5+，credit 标 25.1.RC1+，算子重传部分字段标 Snt9B23 HDK 24.1.RC3.3+。这些是不同域的计数或速率，不能全当成训练 Step 耗时。[AOM ModelArts 全指标](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/resmgmt-modelarts_0033.html)
- 大盘还可看作业失败率、恢复成功率、恢复时长、资源消耗趋势及 TOP 作业。文档中恢复成功定义为作业成功拉起并使用加速卡，适用于平台可靠性统计。是否恢复到先前训练吞吐需要额外的 Step 证据。作业列表 Excel 可导前 200 行，专属池节点列表也有 XLSX 导出。该导出针对作业/节点列表，原始时序另走 AOM 查询路径。[训练大盘](https://support.huaweicloud.com/develop-modelarts/develop-monitoring-0001.html) · [训练作业列表](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0013.html) · [专属资源池](https://support.huaweicloud.com/resmgmt-modelarts/resmgmt-modelarts_0005.html)

### Inferences

- worker-0 平均利用率会隐藏其他节点，也可能平滑掉本节点异常单卡。低利用率本身可能是其他 rank 晚到造成等待。我们应用同 Step、同角色的离群 rank 和慢步/新鲜度告警。主机、NPU、存储、互连指标按故障分支作为佐证。
- AOM 官方默认标签只能由文档确认到 job/Pod 名/容器/节点/池与部分设备接口字段。生产上需要历史 Pod UID、实际 rank 到物理 NPU、通信组世代及有效区间。链路指标和作业标签并存也不自动证明流量经过某端口。
- 不直接抄 AOM 建议阈值。目录中可见 910C 交换机故障数量行写“连续4个周期原始值 >=0”，而取值范围也是 >=0；MAC 坏包行的建议 PromQL 引用了 PFC 计数器。属于文档口径值得复核，没有测得平台实际按这些规则执行。[AOM 指标与建议规则](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/resmgmt-modelarts_0033.html)

### Gaps

- 未获得客户版本与真实 AOM 样本，因此无法确认逐卡详细标签、短时尖刺保留与采样/刷新的实际时延，或控制台各种指标各类聚合的口径。
- 公开资源文档未给出按事故时刻查询 Pod UID → attempt → rank → NPU → collective/端口的产品查询契约。产品内部实现未知，不能断言平台无内部映射。

## 如何采自定义训练信号和取出时序

### Takeaway
AOM 已有 Prometheus 语义、外部 Grafana、API 和 Remote Read 等能力。通用时序采集相似，ModelArts 的训练作业集成和型号/实例特定能力需要现场适配。

### Cited Findings

- Loss、Step 耗时、GPU throughput 可作为自定义指标。HTTP 路径在训练容器启动独立指标进程，开放例如 `/metrics`，创建作业时登记 URL/端口，由平台抓取。命令路径由平台执行稳定的命令读取文件并取得 Prometheus 文本，需秒级响应。两条自定义上报路径均提示 **10秒内超过 32KB 可能丢数据**，另提示细粒度打点可能发生重复时间戳，文档措辞存在歧义，不能推导精确可达采样率。第三种是训练代码通过华为云 AOM SDK 上传自定义维度，并带云授权/region。[训练作业监控指标与三种上报](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-1424.html) · [创建自定义训练作业](https://support.huaweicloud.com/develop-modelarts/develop-modelarts-0006.html)
- ModelArts 原生页用于常用趋势，全部已上报指标在 AOM，可配阈值告警或通过 Grafana 加 AOM 的 Prometheus 实例，后者按 Access Code 授权。AOM 官方 API 有 PromQL 区间/瞬时查询、序列、标签与元数据，实例范围的区间 API 要求相应指标读取 IAM 权限，`step` 是查询分辨率，不能恢复采样时未记录的尖刺。[监控概述](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/resmgmt-modelarts_0032.html) · [Grafana](https://support.huaweicloud.com/usermanual-aom2/mon_01_0077.html) · [AOM API](https://support.huaweicloud.com/api-aom/topic_300000002.html) · [查询区间](https://support.huaweicloud.com/api-aom/ListRangeQueryAomPrometheusInstance.html)
- AOM 文档提供自建 Prometheus Remote Read；另有原始指标的多写转储，但只支持 CCE/通用实例、部分区域需工单，预聚合与部分默认指标排除，原始名称也可能与界面展示不同。AOM 可配置 15/30/60/90 天仅针对文档列举的实例且受限开放，作业页面明确的 30 天另行判断。[Remote Read](https://support.huaweicloud.com/intl/zh-cn/usermanual-aom2/mon_01_0124.html) · [多写](https://support.huaweicloud.com/intl/zh-cn/usermanual-aom2/aom_03_0013.html) · [时序保留](https://support.huaweicloud.com/intl/zh-cn/usermanual-aom2/mon_01_0145.html)
- ModelArts 专属资源池节点故障事件可上报 AOM，通过事件来源 ModelArts、故障码条件接短信/邮件等通知。轻量算力集群参考架构另有 AOM/CES 与 SMN Webhook。统计监控与资源告警之外，ModelArts 文档也描述故障检测、自动重启、故障节点隔离、卡死检测、算子重执行、失败日志分析等训练平台能力，不能归为 AOM 单一监控选择。[节点故障](https://support.huaweicloud.com/intl/zh-cn/trouble-modelarts/modelarts_13_0292.html) · [轻量集群监控告警](https://support.huaweicloud.com/bestpractice-modelarts/modelarts_auto_data_911024.html) · [模型高可用](https://support.huaweicloud.com/intl/zh-cn/usermanual-standard-modelarts/develop-modelarts-0121.html)

### Inferences

- 共同的监控思路是常驻低成本采集、按归因分支用主机/设备/网络辅助、按需短窗 Profile。可替换的是 AOM Prometheus 视图与夜莺+Prometheus 的时序消费及告警层；作业身份、训练生命周期及证据关联必须接现场训练栈。
- 每 Step / rank / phase 数据优先走结构化事件和制品，常驻时序保存作业级与少量角色/阶段聚合，显式记录丢点与覆盖。AOM 32KB 限制只证实两条已说明的 ModelArts 自定义采集链路存在丢失风险，不能推广为所有 AOM 或 Prometheus API 都有此限制。
- 客户使用 ModelArts 时，可以验证是否能授权读取其 AOM 数据，经查询 API 或 Remote Read 映射到我方指标语义，省去重复采集。夜莺仍可继续告警和调查。是否支持该默认实例、具体字段、所需查询频率和租户隔离，先用真实样本验证。

### Gaps

- 尚未实测 AOM 默认实例是否开放 Remote Read 或导出到本地这一客户场景，亦未实测不同区域、版本、池子的数据时延、丢失率或权限绑定。
- 常驻指标目录和对外 API 未找到可获取原始逐 rank 事件、历史 topo 与自动诊断 JSON 的公共契约。不能由缺乏文档推断产品内部无能力，更不能推断实际诊断准确率。
