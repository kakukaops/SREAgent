"""Scope-specific sections for the native 1024-card inspection boards."""
from copy import deepcopy
from .n9e_server_dashboard import evidence_table,summary_panel
from modules.observability.src.npu_metric_catalog import BY_KEY


def refine(boards, source, scope, arrange, admin_port):
    def q(name, filters='node_uid="$node"'):
        return name+"{"+scope+(","+filters if filters else "")+"}"

    def heading(key,title):
        return dict(id=key,type="text",version="4.0.0",name="",layout=dict(i=key,w=24,h=2,x=0,y=0),
                    custom=dict(version="4.0.0",content="### "+title,justifyContent="left"))

    def chart(key,title,*pairs):
        p=deepcopy(template)
        p.update(id=key,name=title)
        p["layout"].update(i=key,w=12,h=8)
        p["targets"]=[dict(template["targets"][0],expr=v,legend=k,refId=chr(65+i))
                      for i,(k,v) in enumerate(pairs)]
        return p

    def table(key,title,expr,cols,sort):
        p=evidence_table(key,title,expr,cols,sort,0,6,"空白表示当前没有适用数据，不能据此认定健康。")
        p["datasourceValue"]=source
        return p

    def ordered(b,keys):
        return [b[k] for k in keys.split()]

    def items(i):
        return {p["id"]:p for p in boards[i]["panels"]}

    host=items(12)
    template=host["network"]
    g=items(11)
    for i in range(1,5):
        p=g[f"domain-{i}"]
        p["targets"][0]["expr"]=p["targets"][0]["expr"].replace("node_findings","node_state")
        p["description"]="灰色缺证，绿色已查未命中，橙色候选，红色直接信号。命中优先，覆盖缺口另列。"
        p["options"]["thresholds"]["steps"]=[dict(value=v,color=c,type="" if v else "base")
            for v,c in [(3,"#c63837"),(2,"#cf7717"),(1,"#188472"),(None,"#758898")]]
    g["nodes"]["custom"]["sortOrder"]="descend"
    g["nodes"]["name"]="按证据组数降序 · 仅列有线索的节点"
    g["nodes"]["targets"][0]["expr"]+=" > 0"
    gap=table("missing","覆盖缺口 · 仅列未决项",q("sre_patrol_node_coverage",'kind=~"gap|log_gap"')+" > 0",
              {"node_uid":"节点","kind":"gap 指标 / log_gap 日志","value":"未决项数"},"value")
    gap["custom"]["sortOrder"]="descend"
    # The temporary d0..d15 channels are not additional cards or aggregate access ports.
    for t in g["topology-count"]["targets"]:
        if t["legend"]=="NPU":
            t["expr"]=t["expr"].replace(scope,scope+',vdie_id=~"[0-7]"')
        if t["legend"]=="RoCE 接入":
            t["expr"]=t["expr"].replace('role="leaf_down"', 'role="leaf_down",port!~".*-d[01]"')
            t["legend"]="RoCE 卡级接入"
    extrema=[]
    for k in ("load","mem","delay","clock","retry","restart"):
        expr=g[k]["targets"][0]["expr"]
        op="bottomk" if expr.startswith("min") else "topk"
        pick=op+" by(superpod) (1, "+expr.split("by(superpod) (",1)[1]
        extrema.append('label_replace(('+pick+'),"measure","'+g[k]["name"].split(" · ",1)[-1]+'","node_uid",".*")')
    extreme=table("extreme","各域当前极值来源 · 同值取一项"," or ".join(extrema),
                  {"superpod":"域","node_uid":"主机","measure":"指标","value":"当前值"},"superpod")
    boards[11]["panels"]=arrange(ordered(g,"training outcome quality coverage delivery")+
        [heading("legend","四域巡检 · 红色信号 / 橙色候选 / 灰色缺证 / 绿色已查未命中")]+
        ordered(g,"domain-1 domain-2 domain-3 domain-4 nodes evidence")+[gap]+
        ordered(g,"training-history step tokens peers")+[extreme]+
        ordered(g,"load mem delay clock retry restart fabric-summary topology-count ub-quality leaf-queues events logs")+
        [heading("lab","演练对照 · 以下为模拟器状态，不计入诊断")]+ordered(g,"port-observations scene scene-history"))
    host["phase"]["name"]="代表 Rank · 取数阶段耗时 ms（非全机）"
    host["ready"]["name"]="Ready=false 与等待位 · 1 表示条件成立"
    host["node-current"]["targets"].extend([
        dict(expr=q("sre_patrol_node_coverage",f'node_uid="$node",kind="{k}"'),legend=label,instant=True,refId=ref)
        for k,label,ref in [("gap","指标未决","F"),("log_gap","日志未决","G")]])
    host["node-current"]["layout"]["h"]=5
    def chip(k):
        return BY_KEY[k].official
    def cards(k):
        return q(chip(k),'node_uid="$node",vdie_id=~"[0-7]"')
    overview=[chart("all-"+k,title,("卡 {{vdie_id}}",cards(k))) for k,title in
              [("frequency_mhz","八卡主频 MHz"),("core_util","八卡 AI Core 利用率 %"),
               ("temperature","八卡温度 ℃"),("power","八卡功耗 W"),("hbm_util","八卡 HBM 使用率 %"),
               ("network_health","八卡网络健康 · 1 正常")]]
    def pod(name):
        return q(name,"")+" * on(pod_uid) group_left(node_uid) "+q("sre_patrol_binding")
    host["detail"]["custom"]["content"]="### 主机和容器"
    host["wiring"]["custom"]["content"]="### 连接摘要 · UB 在域内，RoCE 跨域，主机 eth0 走 VPC。端口表见对应网络详情。"
    host["wiring"]["layout"]["h"]=2
    evidence=table("local-events","当前节点 · 近期已判定日志",q("sre_patrol_log_count",'entity="$node"'),
                   {"stream":"来源","rule":"事件","decision":"结果","value":"去重次数"},"stream")
    boards[12]["panels"]=arrange(ordered(host,"node-current host-binding cards")+overview+
        [evidence,host["detail"],chart("load-host","负载趋势",("Load 1",q("node_load1"))),
         chart("memory-host","可用内存 GiB",("剩余",q("node_memory_MemAvailable_bytes")+" / 1073741824"))]+
        ordered(host,"psi cfs working oom k8s ready phase")+
        [chart("restart-host","Pod 重启 · 近 1 分钟",("{{pod_uid}}","increase("+q("kube_pod_container_status_restarts_total","")+"[1m]) * on(pod_uid) group_left(node_uid) "+q("sre_patrol_binding"))),
         chart("reason","容器等待原因 · 1 表示发生",("{{reason}}",pod("kube_pod_container_status_waiting_reason")))]+
        ordered(host,"host-net rw capacity network nfs busy disk-count bandwidth iops wiring"))
    boards[12]["links"].append(dict(title="本节点日志与证据",url=f"http://127.0.0.1:{admin_port}/inspection-results.html?node="+ "${node}",targetBlank=True))
    c=items(7)
    boards[7]["links"].extend([dict(title=label,url=f"/dashboards/{index}?node="+"${node}",targetBlank=False)
                               for index,label in [(4,"所属主机灵衢"),(6,"所属主机 RoCE")]])
    c["compute"]["targets"]=c["compute"]["targets"][:3]
    c["compute"]["name"]="AI Core、Cube 与 Vector 利用率 %"
    c["health"]["targets"][0]["legend"]="芯片健康"
    c["health"]["targets"][1]["legend"]="网络健康"
    def card(k):
        return q(chip(k),'node_uid="$node",vdie_id="$card"')
    for key,k in [("clock","frequency_mhz"),("temperature","temperature"),("power","power"),("compute","core_util")]:
        others=q(chip(k),'node_uid="$node",vdie_id!="$card",vdie_id=~"[0-7]"')
        median="quantile by(node_uid) (0.5, "+others+") and on(node_uid) (count by(node_uid) ("+others+")==7)"
        c[key]["targets"].append(dict(template["targets"][0],expr=median,legend="同机其余七卡中位数 · "+k,refId="Z"))
        c[key]["description"]="同机横向参考，仅七卡齐全时显示。未证明负载相同，不直接用于定责。"
    rate="rate("+card("roce_tx_total")+"[1m])"
    ratio=chart("ratio","每百发送包重传数 · 分母为零时未决",
                ("重传 / 百包","100 * rate("+card("roce_retransmit_total")+"[1m]) / ("+rate+" > 0)"))
    identity=table("card-identity","本卡物理标识与 RoCE 接入口",q("sre_patrol_port_binding",'node_uid="$node",card="$card",role="leaf_down"'),
                   {"peer":"物理卡","card":"卡号","superpod":"超节点","switch_uid":"Leaf","port":"接入端口"},"card")
    dual=[heading("die-section","双 Die · 仿真选点后采样，空白表示未采集")]
    for key,title in (("frequency_mhz","AI Core 主频 · MHz"),("hbm_util","HBM 使用率 · %"),
                      ("health","Die 健康 · 1 正常"),("temperature","Die 温度 · ℃"),
                      ("link_up","RoCE 接口 · 1 正常"),("roce_gbps","RoCE 业务流量 · Gbit/s"),
                      ("optical_tx_mw","服务器光模块发光功率 · mW"),("ub_capacity_gbs","灵衢单向模拟容量 · GB/s")):
        dual.append(chart("die-"+key,title,("Die {{die}}",q("sre_sim_die_"+key,'node_uid="$node",card="$card"'))))
    boards[7]["panels"]=arrange([identity]+dual+ordered(c,"health clock compute power temperature hbm")+
        [heading("reliability","可靠性与通信 · 额外链路指标按采样范围核对")]+ordered(c,"ecc roce packets npu-retry")+
        [ratio,chart("volume","发送活动 · 无增量时不判比例",("发送包增量","increase("+card("roce_tx_total")+"[1m])"))])
    for i in (4,6):
        b=items(i)
        binding=b["port-load"]["targets"][0]["expr"].split("group_left(node_uid) ")[1]
        prefix="sre_sim_a3_"
        def port(field,op=None):
            raw=q(prefix+field,'switch_uid="$switch",port="$port"')
            if op:
                raw=op+"("+raw+"[1m])"
            return raw+" * on(switch_uid,port) group_left(node_uid) "+binding
        def peer(direction):
            raw=q(prefix+"live_optical_"+direction+"_power_dbm","")
            # Nightingale treats regex capture references as dashboard variables.
            return ('label_join(label_join('+raw+',"peer","","switch_uid"),"peer_port","","port")'
                    +' * on(peer,peer_port) group_left(node_uid) '+binding)
        def optics(direction):
            return port("live_optical_"+direction+"_power_dbm")
        boxes=[heading("selected","指定口 · 仅以下区域随设备和端口变化"),
           table("endpoint","指定口与对端",binding,{"plane":"平面","role":"角色","switch_uid":"设备","port":"端口","peer":"物理对端","peer_port":"对端口"},"port"),
           chart("link-status","Link · 1 在线",("状态",port("live_port_link_up"))),
           chart("speed","协商速率 Gbit/s",("速率",port("live_port_link_speed_bytes_per_second")+" * 8 / 1e9")),
           b["port-load"],chart("tx","指定端口 · 发送吞吐 MiB/s",("TX",port("live_port_tx_bytes_per_second")+" / 1048576")),
           b["port-errors"],chart("fec","不可纠 FEC · 近一分钟新增",("FEC",port("trend_fec_uncorrectable_total","increase")))]
        if i==4:
            boxes.extend([chart("width","仅电口 · Lane 宽度",("Lane",port("electrical_lane_width"))),
                          chart("snr","仅电口 · HiLink SNR dB",("SNR",port("live_electrical_hilink_snr_db")))])
        else:
            boxes.extend([chart("selected-queue","本口出口队列 KiB",("队列",port("egress_queue_bytes")+" / 1024")),
                          chart("selected-ecn","本口 ECN 标记 次/s",("ECN",port("trend_ecn_marks_total","rate")))])
        boxes.extend([chart("optical-in","光口 · 本端 RX 与对端 TX dBm",("本端 RX",optics("rx")),("对端 TX",peer("tx"))),
                      chart("optical-out","光口 · 本端 TX 与对端 RX dBm",("本端 TX",optics("tx")),("对端 RX",peer("rx")))])
        for item in boxes[-2:]:
            item["description"]="电口无光功率。NPU 直连侧未采同口径 dBm 时仅显示本端；空白不代表正常。"
        boxes.insert(2,chart("usage","本口收发速率占比 · %",*[(d, "100 * ("+port("live_port_"+d+"_bytes_per_second")+") / (("+port("live_port_link_speed_bytes_per_second")+") > 0)") for d in ("rx","tx")]))
        boxes.insert(3,chart("chassis","指定设备健康位 · 板载 L1 无独立机箱",("1 正常",q(prefix+"switch_health",'switch_uid="$switch"')+" * on(switch_uid) group_left(node_uid) "+binding)))
        boxes.append(heading("context","节点关联对照 · 仅随节点变化，独立于上方端口选择"))
        if i==4:
            boxes+=ordered(b,"map-l1_down map-l1_up l1-width l1-snr l1-power l2-power l2-crc l2-fec")
        else:
            for name in ("light","crc"):
                for t in b[name]["targets"]:
                    t["expr"]=("bottomk" if name=="light" else "topk")+"(1,"+t["expr"]+")"
            b["light"]["name"]="直连下联 · 各方向最弱光功率 dBm"
            b["crc"]["name"]="直连下联 · 各类最大错误增量"
            boxes+=ordered(b,"map-leaf_down map-leaf_up link queue uplink-ecn spine crc light")
        boards[i]["panels"]=arrange(boxes)
    return boards
