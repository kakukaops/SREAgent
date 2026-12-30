"""Native Nightingale 9.4 dashboard for the local synthetic inspection group."""
import argparse
import json
from pathlib import Path
import sqlite3
from time import time

from modules.observability.src.npu_metric_catalog import BY_KEY
from .n9e_server_dashboard import evidence_table, summary_panel, variable

IDENT = "sreagent-inspection-fleet"
FLEET = "sreagent-server-fleet"
TITLE = "SREAgent 智能巡检 · 集群总览（六节点模拟）"
DETAIL = "sreagent-inspection-node"
DETAIL_TITLE = "SREAgent 智能巡检 · 单节点详情"
SCOPE = 'cluster_id="synthetic-a3-inspection",source="synthetic"'
NODE = 'node_uid="$node"'


def metric(name, labels=""):
    if name.startswith("@"):
        name = BY_KEY[name[1:]].official
    return name+"{"+SCOPE+(","+labels if labels else "")+"}"


def result(key):
    return metric("sre_patrol_result",f'kind="{key}"')


def selected(name, key="node_uid", fn=None, all_nodes=False):
    expr = metric(name, NODE if key=="node_uid" and not all_nodes else "")
    if fn:
        expr = f"{fn}({expr}[1m])"
    if key!="node_uid":
        binding = metric("sre_patrol_binding","" if all_nodes else NODE)
        expr = f"({expr} * on({key}) group_left(node_uid) {binding})"
    return expr


def port_metric(name,role,fn=None,*,overview=False):
    # Shared equipment is identified by the whole endpoint. Never join by chassis alone.
    tags=f'role="{role}"'
    if not overview:
        tags+=","+NODE
    binding=metric("sre_patrol_port_binding",tags)
    value=metric("sre_sim_a3_"+name)
    if fn:
        value=f"{fn}({value}[1m])"
    if overview:
        return f"({value} and on(switch_uid,port) {binding})"
    return f"({value} * on(switch_uid,port) group_left(node_uid,plane,card,peer,peer_port) {binding})"


def latency(op, all_nodes=False):
    t=selected(f"node_disk_{op}_time_seconds_total",fn="rate",all_nodes=all_nodes)
    n=selected(f"node_disk_{op}s_completed_total",fn="rate",all_nodes=all_nodes)
    return f"1000 * {t} / ({n} > 0)"


def dashboards(source, fleet, topology_source, overview_id, detail_id, admin_port=18090):
    node=variable("node","当前节点",f'label_values({metric("node_load1")},node_uid)')
    node["datasource"]["value"]=source
    panels=[]
    y=0

    def add(item):
        item.update(datasourceValue=source,datasourceCate="prometheus")
        panels.append(item)

    def heading(key, text):
        nonlocal y
        panels.append(dict(type="text",version="4.0.0",id=key,name="",custom=dict(
            version="4.0.0",content="### "+text,justifyContent="left"),
            layout=dict(i=key,x=0,y=y,w=24,h=2)))
        y+=2

    def stats(key,title,pairs,desc="",digits=0):
        nonlocal y
        p=summary_panel(key,title,pairs,0,y,height=4,description=desc)
        # 9.4 renders white values on transparent stat cards when colorMode is absent.
        p["custom"].update(colorMode="value",graphMode="none",orientation="auto",colSpan=0)
        p["options"]["standardOptions"]["decimals"]=digits
        add(p)
        y+=4

    def table(key,title,expr,columns,sort,height,description):
        nonlocal y
        add(evidence_table(key,title,expr,columns,sort,y,height,description))
        y+=height

    def charts(*specs):
        nonlocal y
        for i,(key,title,pairs) in enumerate(specs):
            height=8
            add(dict(id=key,name=title,type="timeseries",version="4.0.0",
                     layout=dict(i=key,x=12*(i%2),y=y+height*(i//2),w=12,h=height),
                     targets=[dict(expr=q,legend=label,instant=False,kind="query",
                                   resultType="time_series",refId=chr(65+j)) for j,(label,q) in enumerate(pairs)],
                     custom=dict(version="4.0.0",drawStyle="lines",lineWidth=2,spanNulls=False),
                     options=dict(standardOptions=dict(unit="none",decimals=2),
                                  legend=dict(displayMode="list",placement="bottom"))))
        y+=8*((len(specs)+1)//2)

    stats("training","全作业 · 实时训练概览",[
        ("Step · ms",metric("sre_training_step_duration_seconds")+" * 1000"),
        ("吞吐 · tokens/s",metric("sre_training_tokens_per_second")),
        ("取数 · ms",metric("sre_training_data_wait_seconds")+" * 1000"),
        ("保存 · 秒",metric("sre_training_checkpoint_seconds"))],digits=1)
    stats("quality","数据完整性 · 最近一次 150 秒巡检",[
        ("应查",result("expected")),("实查",result("observed")),("指标未决",result("unresolved")),
        ("日志未决",result("log_unknown")),("距窗口结束 · 秒","time() - "+metric("sre_patrol_window_end_seconds")),
        ("刷新成功 1",metric("sre_patrol_last_run_ok"))],
        "每分钟读取一次已完成的巡检。结果过期或失败时停止展示旧判定。暂停采集时当前数据为空。")
    stats("outcome","全组巡检结论 · 线索需结合报告复核",[
        ("关联节点",result("related_nodes")),("直接信号",result("signal")),
        ("指标候选",result("candidate")),("日志信号",result("log_signal")),
        ("频率候选",result("log_candidate")),("交叉复核组",result("cross"))],
        "关联节点包含同机旁证。共享域和作业级线索不折算为故障节点。")
    table("coverage","采集与告警覆盖",metric("sre_patrol_coverage"),
          {"metrics":"指标取数","logs":"日志检查","alerts":"告警","unmatched":"范围内未匹配","pending":"告警未知组"},
          "metrics",4,"未配置告警源或证据不完整时，不能认定为未告警。")
    table("evidence","异常对象和证据 · 最近完成的巡检",metric("sre_patrol_evidence"),
          {"entity":"对象","relation":"归属","name":"主要证据","decision":"结果","alert":"告警匹配","cross":"交叉复核","value":"组数"},
          "entity",8,"按相同对象与判定合并同名证据，最多列出 32 行。完整证据与同窗报告见大盘上方链接。")
    table("nodes","节点复核清单 · 同机旁证也会计入",metric("sre_patrol_node_findings"),
          {"node_uid":"节点","value":"关联证据组数"},"value",7,"仅按联合报告已有的作业、设备及同机关系汇总。零组不等于健康。")
    heading("peers","六节点横向比较 · 每条曲线代表一台主机")
    charts(*[(k,t,[("{{node_uid}}",q)]) for k,t,q in [
        ("load","主机负载 · 1 分钟",metric("node_load1")),
        ("mem","可用内存 · GiB",metric("node_memory_MemAvailable_bytes")+" / 1073741824"),
        ("delay","平均读时延 · ms",latency("read",True)),
        ("clock","每台主机最低 AI Core 频率 · MHz","min by(node_uid) ("+metric("@frequency_mhz")+")"),
        ("retry","每台主机八卡 RoCE 重传合计 · 包/s","sum by(node_uid) ("+selected("@roce_retransmit_total",fn="rate",all_nodes=True)+")"),
        ("restart","容器重启 · 近 1 分钟增量",selected("kube_pod_container_status_restarts_total","pod_uid","increase",True))]])
    heading("fabric-summary","网络分域 · 两个超节点内的灵衢与跨域 RoCE")
    stats("topology-count","采样范围 · 交换端口按设备和端口去重",[
        ("主机","count("+metric("sre_patrol_host_info")+")"),
        ("NPU","count("+metric("@frequency_mhz")+")"),
        ("板载 L1","count(count by(switch_uid) ("+metric("sre_patrol_port_binding",'role="l1_up"')+"))"),
        ("灵衢光支路","count("+port_metric("live_port_link_up","l2_down",overview=True)+")"),
        ("RoCE 接入","count("+port_metric("live_port_link_up","leaf_down",overview=True)+")"),
        ("共享上联","count("+port_metric("live_port_link_up","leaf_up",overview=True)+")")])
    charts(("ub-quality","灵衢 L2 · 各超节点最弱接收光功率 dBm",[
        ("{{superpod}}","min by(superpod) ("+metric("sre_sim_a3_live_optical_rx_power_dbm")+
         ' * on(switch_uid,port) group_left(superpod) '+metric("sre_patrol_port_binding",'role="l2_down"')+")")]),
        ("leaf-queues","RoCE Leaf 共享上联 · 出口队列 KiB",[
         ("{{switch_uid}} {{port}}",port_metric("egress_queue_bytes","leaf_up",overview=True)+" / 1024")]))
    table("port-observations","当前端口异常状态 · 不重复计算共享上联",
          metric("sre_sim_a3_port_state")+" == 3",
          {"switch_uid":"交换设备","port":"设备端口","value":"异常状态码"},
          "switch_uid",5,"模拟器即时状态，非巡检结论。当前没有异常时为空。")
    heading("training-history","全作业训练趋势")
    charts(("step","整个作业 · Step 与取数 ms",[("Step",metric("sre_training_step_duration_seconds")+" * 1000"),
                                                 ("取数",metric("sre_training_data_wait_seconds")+" * 1000")]),
           ("tokens","整个作业 · tokens/s",[("吞吐",metric("sre_training_tokens_per_second"))]))
    heading("events","日志与事件 · 复用 Elasticsearch 去重结果")
    stats("delivery","主动检查与投递",[("已检查",result("log_checked")),("恢复",result("recovery")),
          ("日志投递成功 1",metric("sre_patrol_delivery")),("告警未知组",result("alert_unknown"))])
    table("logs","按对象和类型查看当前窗事件",metric("sre_patrol_log_count"),
          {"entity":"对象","stream":"来源","rule":"事件","decision":"判定","value":"去重次数"},
          "entity",7,"不计入请求和心跳。查看精确时间和历史、同组频率请打开日志明细。")
    table("scene","演练控制 · 不参与巡检判定",metric("sre_patrol_scene"),{"scene":"当前注入场景"},"scene",4,
          "场景切换后，巡检窗口仍可能保留之前的证据。")
    overview_panels=panels
    panels=[]
    y=0
    stats("node-current","当前节点 · 实时资源读数",[
        ("主机负载",selected("node_load1")),
        ("可用内存 · GiB",selected("node_memory_MemAvailable_bytes")+" / 1073741824"),
        ("读时延 · ms",latency("read")),
        ("八卡最低主频 · MHz","min by(node_uid) ("+selected("@frequency_mhz")+")"),
        ("关联证据组数",selected("sre_patrol_node_findings"))],
        "所有图表随当前节点切换。关联组数来自最近 150 秒巡检，实时读数与判定时间可能不同。",2)
    heading("wiring","节点连接 · 域内 NPU → 板载 L1 → 灵衢 L2 ｜ 跨域 NPU → RoCE Leaf → Spine")
    panels[-1]["custom"]["content"]=(
        "### 所选节点的模拟布线 · 共享上联仅作候选路径\n\n"
        "域内　8 张 NPU ⇄ 7 颗板载 L1（电）⇄ P0–P6 各 16 颗 L2（光）⇄ 同域主机  \n"
        "跨域　NPU 网口 ⇄ Leaf 下联 ⇄ Leaf 共享上联 ⇄ Spine A / B ⇄ 对端 Leaf  \n"
        "主机　eth0 ⇄ VPC 管理与存储　｜　带外维护通过 BMC")
    panels[-1]["layout"]["h"]=6
    y+=4
    table("host-binding","主机与网络平面",metric("sre_patrol_host_info",NODE),
          {"node_uid":"节点","host":"模拟主机","superpod":"超节点","leaf":"RoCE Leaf","host_nic":"主机网","management":"带外"},
          "host",4,"主机 eth0 承载管理与存储业务，独立于 NPU 训练网络。")
    for role,title in [("leaf_down","八张 NPU → Leaf 直连下联口"),("leaf_up","Leaf → Spine 共享候选上联"),
                       ("l1_down","NPU 0 → 板载灵衢 L1 电口"),("l1_up","灵衢 L1 → L2 光口 · 每平面采样 L2[5]")]:
        near={"switch_uid":"本侧交换设备","port":"本侧端口"}
        far={"peer":"对端设备","peer_port":"对端口"}
        cols={**near,**far} if role.endswith("_up") else {**far,**near}
        table("map-"+role,title,metric("sre_patrol_port_binding",NODE+f',role="{role}"'),
              {"plane":"平面",**cols},
              "port" if role=="leaf_down" else "plane",7 if role!="leaf_up" else 4,
              "模拟丝印。共享上联只表示可能经过，不能证明本次通信选中了该路径。")
    heading("detail","所选节点 · 计算、主机与容器")
    charts(("compute","利用率 · %",[(title,selected("@"+key)) for title,key in
                                [("AI Core","core_util"),("Cube","cube_util"),("Vector","vector_util"),("HBM","hbm_util")]]),
           ("temperature","温度 · ℃",[("芯片",selected("@temperature")),("HBM",selected("@hbm_temperature"))]),
           ("power","芯片功耗 · W",[("功耗",selected("@power"))]),
           ("ecc","HBM ECC · 近 1 分钟增量",[("单比特",selected("@ecc_single_total",fn="increase")),
                                              ("多比特",selected("@ecc_double_total",fn="increase"))]),
           ("psi","PSI 等待占比 · %",[(k,selected(f"node_pressure_{k}_waiting_seconds_total",fn="rate")+" * 100")
                                       for k in ("cpu","io","memory")]),
           ("cfs","容器限流周期比例 · %",[("限流",selected("container_cpu_cfs_throttled_periods_total",fn="rate")+
              " * 100 / ("+selected("container_cpu_cfs_periods_total",fn="rate")+" > 0)")]),
           ("working","容器工作集 · GiB",[("工作集",selected("container_memory_working_set_bytes")+" / 1073741824")]),
           ("oom","OOM · 近 1 分钟增量",[("内核",selected("node_vmstat_oom_kill",fn="increase")),
                                        ("容器",selected("container_oom_events_total",fn="increase"))]))
    heading("ub","域内灵衢 · 七个子平面 P0–P6，光链路两端分别观测")
    def ports(key,title,role,items):
        legend={"leaf_down":"卡 {{card}} · {{port}}","leaf_up":"{{port}}","spine_down":"{{switch_uid}}",
                "l1_down":"{{plane}}","l1_up":"{{plane}}","l2_down":"{{plane}}"}[role]
        return key,title,[(label+" "+legend,port_metric(n,role,fn)) for label,n,fn in items]
    charts(ports("l1-width","板载 L1 电口 · Lane 宽度","l1_down",[("宽度","electrical_lane_width",None)]),
           ports("l1-snr","板载 L1 电口 · HiLink SNR dB","l1_down",[("SNR","live_electrical_hilink_snr_db",None)]),
           ports("l1-power","灵衢 L1 上联 · 发送光功率 dBm","l1_up",[("TX","live_optical_tx_power_dbm",None)]),
           ports("l2-power","灵衢 L2 下联 · 接收光功率 dBm","l2_down",[("RX","live_optical_rx_power_dbm",None)]),
           ports("l2-crc","灵衢 L2 下联 · 每分钟 CRC 增量","l2_down",[("CRC","trend_crc_errors_total","increase")]),
           ports("l2-fec","灵衢 L2 下联 · 每分钟不可纠 FEC 增量","l2_down",[("FEC","trend_fec_uncorrectable_total","increase")]))
    heading("net","跨域 RoCE · 区分本机网口、直连 Leaf 和共享上联")
    charts(ports("link","RoCE Leaf 直连下联口 · 1 在线、0 断开","leaf_down",[("Link","live_port_link_up",None)]),
           ports("queue","Leaf 共享上联 · 出口队列 B","leaf_up",[("队列","egress_queue_bytes",None)]),
           ports("uplink-ecn","Leaf 共享上联 · ECN 标记次数/s","leaf_up",[("ECN","trend_ecn_marks_total","rate")]),
           ports("spine","Spine 侧 · 接收吞吐 B/s","spine_down",[("RX","live_port_rx_bytes_per_second",None)]))
    charts(ports("crc","RoCE 直连 Leaf 下联口 · 近 1 分钟错误增量","leaf_down",
                 [("CRC","trend_crc_errors_total","increase"),("不可纠 FEC","trend_fec_uncorrectable_total","increase")]),
           ports("light","RoCE 直连 Leaf 下联口 · 光功率 dBm","leaf_down",
                 [(k,"live_optical_"+k+"_power_dbm",None) for k in ("rx","tx")]))
    charts(("roce","本机 NPU 网口 · 八卡拥塞反馈合计 次/s",[(k,"sum by(node_uid) ("+selected("@"+v,fn="rate")+")") for k,v in
            [("PFC RX","roce_pfc_rx_total"),("CNP RX","roce_cnp_rx_total"),("ECN RX","roce_ecn_total")]]),
           ("npu-retry","本机 NPU 网口 · 分卡重传 包/s",[("卡 {{vdie_id}}",selected("@roce_retransmit_total",fn="rate"))]))
    heading("host-net","主机侧 VPC 和存储 · 不包含 RoCE 训练流量")
    charts(("network","主机 eth0 吞吐 · MiB/s",[(k,selected(f"node_network_{k}_bytes_total",fn="rate")+" / 1048576") for k in ("receive","transmit")]),
           ("nfs","NFS RPC 重传 · 次/s",[("重传",selected("node_nfs_rpc_retransmissions_total",fn="rate"))]),
           ("rw","磁盘读写时延 · ms",[("读取",latency("read")),("写入",latency("write"))]),
           ("bandwidth","磁盘吞吐 · MiB/s",[(k,selected(f"node_disk_{k}_bytes_total",fn="rate")+" / 1048576") for k in ("read","written")]),
           ("iops","磁盘 IOPS",[(k,selected(f"node_disk_{k}_completed_total",fn="rate")) for k in ("reads","writes")]),
           ("busy","磁盘忙碌占比 · %",[("忙碌",selected("node_disk_io_time_seconds_total",fn="rate")+" * 100")]),
           ("disk-count","磁盘在途请求 · 个",[("请求",selected("node_disk_io_now"))]),
           ("capacity","剩余空间 · GiB",[(k,selected(v)+" / 1073741824") for k,v in
                                     [("挂载","node_filesystem_avail_bytes"),("PVC","kubelet_volume_stats_available_bytes")]]))
    heading("k8s","所选节点 · Kubernetes 与训练阶段")
    charts(("ready","Kubernetes · 1 表示异常条件成立",[("节点未就绪",selected("kube_node_status_condition")),
            ("Pod 未就绪",selected("kube_pod_status_ready","pod_uid")),("容器等待",selected("kube_pod_container_status_waiting_reason","pod_uid"))]),
           ("phase","对应 Rank · 取数阶段耗时 ms",[(k,selected("sre_training_phase_"+v+"_seconds","rank")+" * 1000")
                                                   for k,v in [("墙钟","duration"),("CPU","cpu")]]))
    admin=f"http://127.0.0.1:{admin_port}"
    links=[dict(title=title,url=url,targetBlank=True) for title,url in (
        ("巡检证据与日志查询",admin+"/inspection-results.html"),("下载最新巡检报告",admin+"/api/sim-latest-report"),
        ("故障模拟",admin+"/simulation.html"),("原 A3 拓扑全景",f"/dashboards/{fleet}?prom={topology_source}&superpod=A3-02&plane=1"))]
    links.insert(0,dict(title="查看单节点详情",url=f"/dashboards/{detail_id}?node=sim-node-01",targetBlank=False))
    overview=dict(version="3.0.0",var=[],panels=overview_panels,links=links)
    for p in panels:
        if p["id"] in {"compute","temperature","power","ecc"}:
            for target in p["targets"]:
                target["legend"]+=" · 卡 {{vdie_id}}"
    detail=dict(version="3.0.0",var=[node],panels=panels,links=[
        dict(title="返回集群总览",url=f"/dashboards/{overview_id}",targetBlank=False)])
    return overview,detail


def provision(db, group, backup, admin_port=18090):
    """Local demo only. Snapshot the affected records before changing either in one transaction."""
    if not 1<=admin_port<=65535:
        raise ValueError("invalid admin port")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM busi_group WHERE id=?", (group,)).fetchone():
            raise ValueError("missing demo group")
        sources=dict(db.execute("SELECT identifier,id FROM datasource WHERE plugin_type='prometheus'"))
        source=sources["sre-demo-prometheus"]
        original=sources["sre-topology-replay"]
        targets={}
        for ident in (FLEET,IDENT,DETAIL):
            matches=db.execute("""SELECT b.id,b.name,b.group_id,b.update_at,b.update_by,p.payload
                FROM board b JOIN board_payload p ON p.id=b.id WHERE b.ident=?""",(ident,)).fetchall()
            if len(matches)>1 or matches and matches[0][2]!=group:
                raise ValueError("ambiguous or foreign dashboard")
            if matches:
                targets[ident]=matches[0]
        if FLEET not in targets:
            raise ValueError("install original A3 overview first")
        fleet=targets[FLEET][0]
        old=json.loads(targets[FLEET][-1])
        stamp=int(time())
        def write(key,data):
            db.execute("INSERT INTO board_payload(id,payload) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                       (key,json.dumps(data,ensure_ascii=False)))
            db.execute("UPDATE board SET update_at=?,update_by='sre-demo' WHERE id=?",(stamp,key))
        with backup.open("x",encoding="utf-8") as stream:
            json.dump(targets,stream,ensure_ascii=False,indent=2)
        def ensure(ident,title):
            if ident in targets:
                key,old_title=targets[ident][:2]
                if old_title!=title:
                    db.execute("UPDATE board SET name=?,update_at=?,update_by='sre-demo' WHERE id=?",
                               (title,stamp,key))
                return key
            return db.execute("""INSERT INTO board(group_id,name,ident,tags,public,create_at,update_at,create_by,update_by)
                   VALUES(?,?,?,?,0,?,?,'sre-demo','sre-demo')""",
                           (group,title,ident,"SREAgent",stamp,stamp)).lastrowid
        key=ensure(IDENT,TITLE)
        detail_id=ensure(DETAIL,DETAIL_TITLE)
        configs=dashboards(source,fleet,original,key,detail_id,admin_port)
        for ident,uid,config in zip((IDENT,DETAIL),(key,detail_id),configs,strict=True):
            if ident not in targets or json.loads(targets[ident][-1])!=config:
                write(uid,config)
        link=dict(title="六节点智能巡检",url=f"/dashboards/{key}",targetBlank=False)
        links=old.get("links",[])
        updated=[entry for entry in links if entry.get("title")!=link["title"]]+[link]
        if updated!=links:
            write(fleet,dict(old,links=updated))
        return link["url"]


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database",type=Path)
    parser.add_argument("--backup",type=Path,required=True)
    parser.add_argument("--group",type=int,default=1)
    parser.add_argument("--admin-port",type=int,default=18090)
    args=parser.parse_args()
    with sqlite3.connect(args.database.resolve().as_uri()+"?mode=rw",uri=True,timeout=15) as db:
        print(provision(db,args.group,args.backup,args.admin_port))
