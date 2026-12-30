"""Additional A3 inspection fields. Sources are wire families, not proof of site coverage."""
from dataclasses import dataclass

# Normalized UID labels require a verified, time-valid lookup before ingestion.
SCOPES = {
    "节点资源": ("各物理节点，检查板卡可见性与采集完整性", "node_uid"),
    "K8s 节点条件": ("按节点 UID 与 condition、status 分开查询", "node_uid,condition,status"),
    "Pod 就绪": ("当前命名空间、Pod UID 和 condition", "namespace,pod_uid,condition"),
    "Pod 容器": ("事故时的 Pod UID 与容器名，不跨重建累加", "namespace,pod_uid,container"),
    "容器等待": ("逐个 Pod、容器与等待原因，不把缺序列当作零", "namespace,pod_uid,container,reason"),
    "PVC": ("按挂载节点、命名空间和卷声明区分，同名重建须拆窗", "node_uid,namespace,persistentvolumeclaim"),
    "训练尝试": ("同一 run 和 attempt 的已完成步骤，区分阶段与工作量", "namespace,run_id,attempt_id"),
    "CPU 核": ("逐核逐模式核对 CPU 累计秒数", "node_uid,cpu,mode"),
}


@dataclass(frozen=True)
class Field:
    group: str
    scope: str
    source: str
    title: str
    method: str
    rule: str
    guard: str


FIELDS = {}


def add(name, group, scope, source, title, method, rule, guard):
    if name in FIELDS:
        raise ValueError(name)
    FIELDS[name] = Field(group,scope,source,title,method,rule,guard)


def npu(name, scope, title, method, rule, guard):
    add(name, "NPU", scope, "MindCluster NPU Exporter", title, method, rule, guard)


npu("npu_chip_info_link_status", "RoCE", "NPU 网口 Link", "zero", "已纳管业务口出现 DOWN（0）", "−1 是读取失败。核实网口启用状态和维护记录")
npu("npu_chip_link_speed", "RoCE", "网口默认速率 MB/s", "decrease", "速率较上一点降低", "默认速率不能代替实时吞吐或协商带宽")
npu("npu_chip_link_up_num", "RoCE", "网口 UP 次数", "increase", "同一端口 UP 次数增加，核实链路波动", "恢复事件不能单独证明断链原因")
for direction, label in (("rx","接收"),("tx","发送")):
    npu("npu_chip_info_bandwidth_"+direction,"RoCE",label+"速率 MB/s","both","实时速率持续偏移","无需对速率再次求导，核对通信量")
    npu("npu_chip_info_hccs_bandwidth_info_"+direction+"_X","HCCS链路",label+"带宽 GB/s","low","同编号链路带宽持续降低","−1 采集失败。核对并行组、采样周期和对端")
    npu("npu_chip_info_hccs_statistic_info_"+direction+"_cnt_X","HCCS链路",label+" flit 计数","rate_both","相邻增量换算 flit/s 后持续偏移","仅在确认累计语义后启用，不直接换算字节")
    npu("npu_chip_mac_"+direction+"_pause_num","RoCE",label+" PAUSE 帧","rate_high","PAUSE 帧增速持续偏高","区分普通 PAUSE 和 PFC，联查双端速率")
    npu("npu_chip_mac_"+direction+"_bad_pkt_num","RoCE",label+"坏包","increase","同方向坏包数新增","与 FCS 和字节计数可能同源，不重复归因")
    npu("npu_chip_mac_"+direction+"_bad_oct_num","RoCE",label+"坏包字节","increase","坏包字节计数新增","不得把字节当成包数，与坏包数量同查")
for suffix,title in (("out_of_order","乱序或重复报文"),("verification_err","域段校验失败"),("qp_status_err","QP 状态错误")):
    npu("npu_chip_roce_"+suffix+"_num","RoCE",title,"increase","计数新增时复核 QP 与对应网络路径","需结合实际业务端点、重传及对端事件")
for name,title in (("machine_npu_nums","可见 NPU 数"),("machine_healthy_npu_nums","健康 NPU 数"),("machine_card_nums","模组数")):
    npu(name,"节点资源",title,"decrease","同一主机可见数量下降","核实维护、重启、采集和设备分配。模组、NPU、Die 数不可互换")
npu("machine_unhealthy_npu_nums","节点资源","不健康 NPU 数","positive","大于零时回查芯片健康位","主机汇总不能定位具体卡，不和同卡信号重复计票")
npu("machine_unknown_npu_nums","节点资源","未知健康状态数","positive","大于零提示采集异常","优先核对 DCMI 与 Exporter，不判断设备损坏")

def kube(name, scope, title, method, rule, guard):
    add(name,"Kubernetes",scope,"kube-state-metrics",title,method,rule,guard)


kube("kube_node_status_condition","K8s 节点条件","节点条件","condition","Ready=false 或内存、磁盘、PID 压力、网络不可用条件为 true，连续 3 点激活","需按条件标签选取对应的 0/1 序列，Unknown 不等于 False")
kube("kube_node_spec_unschedulable","节点资源","禁止调度","rise","禁止调度位由 0 变为 1","可能是计划维护。禁止调度本身不表示已运行作业受损")
for key, title in (("ready","Pod 未就绪"),("scheduled","Pod 未调度")):
    kube("kube_pod_status_"+key,"Pod 就绪",title,"condition","condition=false 序列连续 3 点为 1","核对启动、终止、弹性伸缩阶段，按 UID 过滤")
kube("kube_pod_container_status_ready","Pod 容器","容器就绪","fall","容器就绪由 1 变为 0","初始未就绪时先核对生命周期")
kube("kube_pod_container_status_restarts_total","Pod 容器","容器重启次数","increase","相同 Pod UID 和容器的重启计数有新增","与 K8s 事件和退出原因核对，排除主动重启")
kube("kube_pod_container_status_waiting_reason","容器等待","容器等待原因","waiting","选定的异常等待原因位为 1 时记录","排除 ContainerCreating 等正常过渡，序列缺失不等于无异常")
for key,title,method,rule in (
    ("oom_events_total","容器 OOM 事件","increase","容器 OOM 次数出现新增"),
    ("memory_working_set_bytes","容器内存工作集 B","high","工作集持续偏高，核对限制与回收"),
    ("cpu_usage_seconds_total","容器 CPU 累计秒","rate_both","相邻增量 / 秒得到使用核数，持续变化时复核限流和负载")):
    add("container_"+key,"主机","容器","cAdvisor",title,method,rule,"核对 cgroup ID、重建和 CPU 聚合口径，不能由 OOM 事件推断已杀进程")
add("node_cpu_seconds_total","主机","CPU 核","node_exporter","CPU 分模式累计秒","cpu","按核计算相邻增量占时，idle 降低或 iowait、steal 持续升高","不同模式不可混合，iowait 会回退，回退时不判定")
for key,title,method,rule in (
    ("available_bytes","PVC 可用字节","low","可用空间持续下降或最新为零"),
    ("inodes_free","PVC 可用 inode","low","可用 inode 持续下降或最新为零"),
    ("used_bytes","PVC 已用字节","high","已用字节持续升高，核对容量与配额")):
    add("kubelet_volume_stats_"+key,"存储","PVC","kubelet",title,method,rule,"依赖卷驱动提供统计。同一共享卷在多机出现不能重复计为独立故障")
for key,scope,title,method,rule in (
    ("disk_read_bytes_total","磁盘","磁盘读取字节","rate_both","读取 B/s 持续偏移，联查读时延和吞吐"),
    ("disk_written_bytes_total","磁盘","磁盘写入字节","rate_both","写入 B/s 持续偏移，联查检查点"),
    ("disk_io_time_seconds_total","磁盘","块设备忙碌秒数","rate_high","相邻忙碌秒数增量除以区间秒数后持续偏高"),
    ("filesystem_files_free","挂载","文件系统剩余 inode","low","剩余 inode 持续降低或最新为零"),
    ("filesystem_device_error","挂载","文件系统统计错误","one","统计采集错误位为 1 时提示数据缺口"),
    ("nfs_rpc_retransmissions_total","主机","NFS RPC 重传","increase","客户端 RPC 重传计数新增，核对服务端与网络")):
    add("node_"+key,"存储",scope,"node_exporter",title,method,rule,"按真实挂载与底层设备去重。主机 NFS 统计不能直接指向单个共享卷")
for key,title,method,rule in (
    ("tokens_per_second","训练有效吞吐 tokens/s","low","相同批量和阶段下有效吞吐持续降低"),
    ("data_wait_seconds","取数等待秒数","high","每步取数等待持续增加，核对输入重试和存储时延"),
    ("checkpoint_seconds","保存耗时秒数","high","仅比较已完成的保存操作，耗时持续升高"),
    ("skipped_steps_total","跳过更新次数","increase","本次尝试跳过更新的累计数新增，核查溢出或跳步策略")):
    add("sre_training_"+key,"训练","训练尝试","训练日志适配",title,method,rule,"项目归一化名称，需框架日志显式映射。不可把同一训练事件重复抓取当作多个独立样本")
