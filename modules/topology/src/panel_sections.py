"""Scope-specific sections for the native 1024-card inspection boards."""
from copy import deepcopy
from .n9e_server_dashboard import evidence_table,summary_panel,panel,drilldown_link,variable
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

    def stats(key,title,*pairs):
        item=summary_panel(key,title,pairs,0,0)
        item.update(datasourceValue=source)
        item["custom"].update(colorMode="value",graphMode="none",orientation="auto",colSpan=0)
        return item

    def drill(key,title,query,legend,route,fields):
        url=drilldown_link(route,fields).replace("?node_uid=","?node=").replace("&switch_uid=","&switch=")
        item=panel(key,title,query,legend,0,0,width=24,height=4,detail_url=url)
        item.update(datasourceValue=source)
        item["options"]["thresholds"]["steps"]=[dict(value=None,color="#356b97",type="base")]
        return item

    def die_counter(key,title,filters):
        # Raw counters keep the same labels used by the inspection engine.
        def counter(metric):
            raw=q(BY_KEY[metric].official,'node_uid="$node",vdie_id=~"d[0-9]+"')
            window=raw+"[3m]"
            return ("(increase("+window+") unless (resets("+window+") > 0))"
                    +" * on(node_uid,vdie_id) group_left(card,die) "+q("sre_patrol_die_binding",filters))
        return chart(key,title+" · 近 3 分钟增量",
                     *((caption+" · 卡 {{card}} Die {{die}}",counter(metric)) for caption,metric in
                       ([("RX","sio_rx_total"),("TX","sio_tx_total")] if "sio" in key else
                        [("单比特","ecc_single_total"),("多比特","ecc_double_total")])))

    cadence=q("sre_patrol_scrape_interval_seconds","")
    fast="(max("+cadence+") == 5)"

    def sampling():
        up='up{job="a3-inspection"}'
        active=q("sre_patrol_sample_seconds","")
        ago='time() - max(max_over_time('+q("sre_patrol_sample_seconds","")+'[24h]))'
        return stats("sampling","数据时效 · 暂停后仍可查看历史曲线，空白不表示健康",
                     ("采集周期 · 秒","max("+cadence+")"),
                     ("统计窗口 · 分钟","(max("+cadence+") == bool 60) * 2 + 1"),
                     ("有当前采样 1",f"min(max({up}) and (count({active}) > 0)) or vector(0)"),
                     ("无样本或暂停 1",f"max(absent({active})) or vector(0)"),
                     ("抓取失败 1",f"max({up} == bool 0) or vector(0)"),
                     ("距最近采样秒 · 24h 内",ago))

    def ordered(b,keys):
        return [b[k] for k in keys.split()]

    def items(i):
        return {p["id"]:p for p in boards[i]["panels"]}

    host=items(12)
    template=host["network"]
    g=items(11)
    end=q("sre_patrol_saved_window_end_seconds","")
    age="(time() - max("+end+"))"
    fresh="("+age+" >= 0 and "+age+" <= 150)"
    report=stats("report-status","最近手动报告 · 任务卡或后台 150 秒报告，超过 150 秒仅供回看",
                 ("尚无报告 1","absent("+end+") or on() vector(0)"),
                 ("{{origin}} · {{finished}}",q("sre_patrol_saved_report","")),
                 ("报告窗口秒",q("sre_patrol_saved_span_seconds","")),
                 ("距结束秒",age),("已过期 1",age+" > bool 150"))
    for i in range(1,5):
        p=g[f"domain-{i}"]
        hosts=q("sre_patrol_host_info",f'superpod="A3-{i:02}"')
        observed="count by(node_uid) ("+q("node_load1","")+")"
        states=q("sre_patrol_saved_node_state","")
        p["targets"][0]["expr"]=(
            f"((({states} and on() {fresh}) or on(node_uid) (5 * {observed}))"
            f" and on(node_uid) {observed}) * on(node_uid) group_left(superpod) {hosts}"
            f" or on(node_uid) (0 * {hosts})")
        p["description"]="浅蓝有采样但无有效报告，深蓝仅迁移影响，灰色缺证，绿色已查未命中，橙色独立候选，红色直接信号。命中优先，覆盖缺口另列。"
        p["options"]["thresholds"]["steps"]=[dict(value=v,color=c,type="" if v else "base")
            for v,c in [(5,"#60bddd"),(4,"#356b97"),(3,"#c63837"),(2,"#cf7717"),(1,"#188472"),(None,"#758898")]]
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
    for target in [*g["clock"]["targets"],*g["retry"]["targets"],*host["node-current"]["targets"]]:
        if "npu_chip_" in target["expr"]:
            # The following host_info join has no card label.
            for k in ("frequency_mhz","roce_retransmit_total"):
                selector=BY_KEY[k].official+"{"+scope
                target["expr"]=target["expr"].replace(selector,selector+',vdie_id=~"[0-7]"')
    g["quality"]["name"]="最近报告 · 数据完整性"
    g["quality"]["description"]="最近一次已完成的手动报告。历史证据不可作为当前故障。"
    g["training"]["name"]="全作业 · 选定时刻的训练读数"
    g["outcome"]["name"]="最近报告 · 原始证据含影响，注意上方时效"
    g["outcome"]["targets"][0]["legend"]="关联节点含影响"
    g["outcome"]["targets"][2]["legend"]="原始指标候选"
    g["nodes"]["description"]="仅迁移不计入复核清单，独立异常仍计入。"
    def result_count(label):
        return q("sre_patrol_result",f'kind="{label}"')
    totals=stats("node-outcomes","最近报告节点定界 · 各类互斥，缺证见下表",
                 ("直接信号",result_count("direct_nodes")),("独立候选",result_count("candidate_nodes")),
                 ("仅迁移影响",result_count("impact_only_nodes")))
    coverage=stats("die-coverage","报告内 Die 覆盖 · 旧版未记录时留空，基础模拟不计入",
                   *((title,q("sre_patrol_die_scope",f'kind="{key}"')) for key,title in
                     [("expected","库存"),("registered","已登记"),("observed","至少一项有值"),("complete","登记项均已判或辅助")]))
    physical=q("sre_patrol_port_binding",'role="leaf_down",die="",optic!=""')
    modules=stats("modules","服务器侧 RoCE · 物理库存与逻辑端点",
                  ("400G 光模块","count(count by(optic) ("+physical+"))"),
                  ("200G 逻辑口","2 * count(count by(optic) ("+physical+"))"),
                  ("参数面 IP","count(count by(ip0) ("+physical+")) + count(count by(ip1) ("+physical+"))"),
                  ("最近报告 · 离位且双口掉线",result_count("module_down")))
    def module_table(filters):
        return table("shared-module","每卡一个 400G 光模块 · 两个 200G 参数面 IP（模拟）",
                     q("sre_patrol_port_binding",filters+',role="leaf_down",die="",optic!=""'),
                     {"card":"卡","module_sn":"共享模块 SN","ip0":"Die 0 参数面 IP",
                      "ip1":"Die 1 参数面 IP"},"card")
    def losses(filters):
        return table("module-loss","最近报告 · 仅列模块离位且两个逻辑口同时掉线",
                     q("sre_patrol_optic_event",filters),
                     {"node_uid":"服务器","card":"卡","module_sn":"模块 SN"},"module_sn")
    extrema=[]
    for k in ("load","mem","delay","clock","retry","restart"):
        expr=g[k]["targets"][0]["expr"]
        op="bottomk" if expr.startswith("min") else "topk"
        pick=op+" by(superpod) (1, "+expr.split("by(superpod) (",1)[1]
        extrema.append('label_replace(('+pick+'),"measure","'+g[k]["name"].split(" · ",1)[-1]+'","node_uid",".*")')
    extreme=table("extreme","各域当前极值来源 · 同值取一项"," or ".join(extrema),
                  {"superpod":"域","node_uid":"主机","measure":"指标","value":"当前值"},"superpod")
    boards[11]["panels"]=arrange(ordered(g,"training topology-count")+[report,
        heading("legend","实时节点 · 浅蓝已采样待巡检 / 灰缺证 / 绿已查未命中 / 橙候选 / 红直接信号 / 深蓝仅迁移影响")]+
        ordered(g,"domain-1 domain-2 domain-3 domain-4")+
        [heading("saved","最近报告 · 无报告时留空，过期仅供回看。线索表仅列命中，未决项见覆盖缺口。")]+
        ordered(g,"outcome")+[totals,coverage]+ordered(g,"quality coverage delivery nodes evidence")+[gap]+
        ordered(g,"training-history step tokens peers")+[extreme]+
        ordered(g,"load mem delay clock retry restart fabric-summary")+[modules,losses("")]+ordered(g,"ub-quality leaf-queues events logs")+
        [heading("lab","演练对照 · 以下为模拟器状态，不计入诊断")]+ordered(g,"port-observations scene scene-history"))
    host["phase"]["name"]="代表 Rank · 取数阶段耗时 ms（非全机）"
    host["ready"]["name"]="Ready=false 与等待位 · 1 表示条件成立"
    host["node-current"]["targets"].extend([
        dict(expr=q("sre_patrol_node_coverage",f'node_uid="$node",kind="{k}"'),legend=label,instant=True,refId=ref)
        for k,label,ref in [("gap","指标未决","F"),("log_gap","日志未决","G")]])
    host["node-current"]["description"]="主机和卡为当前读数，证据组、未决项取自最近手动报告。"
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
    host["cards"]["name"]="卡级健康位 · 独立 Die 见下方，1 不代表两侧均正常"
    host["node-current"]["name"]="主机与八卡汇总 · 逐 Die 不参与卡级最低值"
    die_fields={"card":"卡号","die":"Die","status":"角色或判定","value":"证据数"}
    def findings(filters):
        return table("die-findings","最近报告 · 仅列有异常或迁移影响的 Die",
                     q("sre_patrol_die_finding",filters),die_fields,"card")
    def port_drill(net,role):
        flt='node_uid="$node",card="$card",die="$die",die=~"[01]",role="'+role+'"'
        return drill(net+"-jump","已采样的 "+net+" 直连口 · 点击查看双端",
                     q("sre_patrol_port_binding",flt),"{{switch_uid}} · {{port}}",
                     "/dashboards/"+("6" if role=="leaf_down" else "4"),["node_uid","switch_uid","port"])
    by_die=drill("die-jump","本机逐 Die 采样入口 · 蓝色表示有绑定，点击下钻",
                 q("sre_base_die_binding"),"卡 {{card}} · Die {{die}}","/dashboards/7",["node_uid","card","die"])
    live_die=chart("die-network","按需网口状态 · 1 在线，0 断开",
                   ("卡 {{card}} Die {{die}}",q("sre_sim_die_link_up")))
    live_clock=chart("die-clock","按需 Die 主频 · MHz",("卡 {{card}} Die {{die}}",q("sre_sim_die_frequency_mhz")))
    boards[12]["panels"]=arrange(ordered(host,"node-current host-binding cards")+
        [module_table('node_uid="$node"'),by_die,live_clock,live_die,findings('node_uid="$node"')]+overview+
        [evidence,host["detail"],chart("load-host","负载趋势",("Load 1",q("node_load1"))),
         chart("memory-host","可用内存 GiB",("剩余",q("node_memory_MemAvailable_bytes")+" / 1073741824"))]+
        ordered(host,"psi cfs working oom k8s ready phase")+
        [chart("restart-host","Pod 重启 · 近 1 分钟",("{{pod_uid}}","increase("+q("kube_pod_container_status_restarts_total","")+"[1m]) * on(pod_uid) group_left(node_uid) "+q("sre_patrol_binding"))),
         chart("reason","容器等待原因 · 1 表示发生",("{{reason}}",pod("kube_pod_container_status_waiting_reason")))]+
        ordered(host,"host-net rw capacity network nfs busy disk-count bandwidth iops wiring"))
    boards[12]["links"].append(dict(title="本节点日志与证据",url=f"http://127.0.0.1:{admin_port}/inspection-results.html?node="+ "${node}",targetBlank=True))
    die=variable("die","下钻 Die",'label_values('+q("sre_base_die_binding",'node_uid="$node",card="$card"')+',die)')
    die["datasource"]["value"]=source
    boards[7]["var"].append(die)
    c=items(7)
    boards[7]["links"].extend([dict(title=label,url=f"/dashboards/{index}?node="+"${node}",targetBlank=False)
                               for index,label in [(4,"所属主机灵衢"),(6,"所属主机 RoCE")]])
    c["compute"]["targets"]=c["compute"]["targets"][:3]
    c["compute"]["name"]="AI Core、Cube 与 Vector 利用率 %"
    c["health"]["name"]="卡级参考 · 不覆盖独立 Die 的告警"
    c["health"]["targets"][0]["legend"]="卡级计算健康"
    c["health"]["targets"][1]["legend"]="卡级网络健康"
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
    identity=table("card-identity","卡级物理接入 · 400G，共享两路 200G",q("sre_patrol_port_binding",'node_uid="$node",card="$card",role="leaf_down",die=""'),
                   {"peer":"物理卡","card":"卡号","superpod":"超节点","switch_uid":"Leaf","port":"接入端口"},"card")
    both='node_uid="$node",card="$card"'
    dual=[heading("die-section","双 Die · 基础模拟每分钟采集，选点数据优先。直连、光功率、ECC 和 SIO 明细需选点采样"),
          port_drill("RoCE","leaf_down"),port_drill("L1","l1_down"),findings(both)]
    for key,title in (("frequency_mhz","AI Core 主频 · MHz"),("hbm_util","HBM 使用率 · %"),
                      ("health","Die 健康 · 1 正常"),("temperature","Die 温度 · ℃"),
                      ("link_up","RoCE 接口 · 1 正常"),("roce_gbps","RoCE 业务流量 · Gbit/s"),
                      ("optical_tx_mw","服务器光模块发光功率 · mW"),("optical_rx_mw","服务器光模块收光功率 · mW"),("ub_capacity_gbs","灵衢单向模拟容量 · GB/s")):
        dual.append(chart("die-"+key,title,("Die {{die}}",q("sre_sim_die_"+key,'node_uid="$node",card="$card"'))))
    dual.append(chart("die-usage","逐 Die 发送占比 · %（模拟接口 200 Gbit/s）",
                      ("Die {{die}}","100 * "+q("sre_sim_die_roce_gbps",both)+" / ("+q("sre_sim_die_roce_capacity_gbps",both)+" > 0)")))
    dual.extend([die_counter("die-ecc","逐 Die ECC",both),die_counter("die-sio","模组内 SIO CRC",both),
                 heading("card-section","卡级汇总 · 与逐 Die 独立展示，未采到的端点不能判健康")])
    shared_stats=chart("optic-traffic","400G 模块 · 合计流量与可用容量 Gbit/s",
                       ("发送流量",q("sre_sim_roce_module_traffic_gbps",both)),
                       ("可用容量",q("sre_sim_roce_module_available_gbps",both)))
    def sensor(k):
        return q(chip(k),'node_uid="$node",vdie_id="$card"')
    shared=[module_table(both),identity,heading("shared-heading","物理层 · 两口共用模块，模块离位后同卡借轨不可用"),
            chart("optic-present","模块在位 · 1 在位，0 离位",("在位",sensor("optical_present"))),shared_stats,
            chart("optic-temp","共享模块温度 · ℃",("温度",sensor("optical_temp"))),
            chart("optic-vcc","共享模块供电 · mV",("电压",sensor("optical_vcc_mv")))]
    boards[7]["panels"]=arrange(shared+dual+ordered(c,"health clock compute power temperature hbm")+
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
            fabric=('label_join(label_join('+raw+',"peer","","switch_uid"),"peer_port","","port")'
                    +' * on(peer,peer_port) group_left(node_uid) '+binding)
            if i==4:
                return fabric
            # Join only the selected direct link. Both sides are single simulated Lane 1.
            mw=q("sre_sim_die_optical_"+direction+"_mw",'node_uid="$node"')
            access=binding[:-1]+',die=~"[01]"}'
            direct="10 * log10("+mw+" > 0) * on(node_uid,card,die) group_left(switch_uid,port) "+access
            return "("+fabric+") or ("+direct+")"
        def optics(direction):
            return port("live_optical_"+direction+"_power_dbm")
        boxes=[heading("selected","指定口 · 仅以下区域随设备和端口变化"),
           table("endpoint","指定口与对端",binding,{"plane":"平面","role":"角色","card":"卡号","die":"Die","parameter_ip":"参数面 IP","optic":"共享模块","switch_uid":"设备","port":"端口","peer":"物理对端","peer_port":"对端口"},"port"),
           chart("link-status","Link · 1 在线",("状态",port("live_port_link_up"))),
           chart("speed","协商速率 Gbit/s",("速率",port("live_port_link_speed_bytes_per_second")+" * 8 / 1e9")),
           b["port-load"],chart("tx","指定端口 · 发送吞吐 MiB/s",("TX",port("live_port_tx_bytes_per_second")+" / 1048576")),
           b["port-errors"],chart("fec","不可纠 FEC · 近一分钟新增",("FEC",port("trend_fec_uncorrectable_total","increase")))]
        if i==4:
            nominal=q("sre_patrol_electrical_nominal_lanes","")
            width=port("electrical_lane_width")
            rated="(0 * ("+width+") + on() group_left() "+nominal+")"
            normal="("+width+") >= "+rated
            boxes.extend([chart("width","电口 · Lane 宽度",("当前",width),("额定",rated)),
                          chart("reduced","电口 · 连续观测降宽秒数，恢复后归零",
                                ("秒","("+port("reduced_width_seconds")+") or (0 * ("+normal+"))")),
                          chart("snr","仅电口 · HiLink SNR dB",("SNR",port("live_electrical_hilink_snr_db")))])
        else:
            boxes.extend([chart("selected-queue","本口出口队列 KiB",("队列",port("egress_queue_bytes")+" / 1024")),
                          chart("selected-ecn","本口 ECN 标记 次/s",("ECN",port("trend_ecn_marks_total","rate")))])
        boxes.extend([chart("optical-in","光口 · 本端 RX 与对端 TX dBm",("本端 RX",optics("rx")),("对端 TX",peer("tx"))),
                      chart("optical-out","光口 · 本端 TX 与对端 RX dBm",("本端 TX",optics("tx")),("对端 RX",peer("rx")))])
        for item in boxes[-2:]:
            item["description"]="按同一物理方向比较。Die 直连使用绑定通道的正值 mW 转 dBm。电口无光功率，缺端点或无效值留空。"
        boxes.insert(2,chart("usage","本口收发速率占比 · %",*[(d, "100 * ("+port("live_port_"+d+"_bytes_per_second")+") / (("+port("live_port_link_speed_bytes_per_second")+") > 0)") for d in ("rx","tx")]))
        boxes.insert(3,chart("chassis","指定设备健康位 · 板载 L1 无独立机箱",("1 正常",q(prefix+"switch_health",'switch_uid="$switch"')+" * on(switch_uid) group_left(node_uid) "+binding)))
        boxes.insert(0,heading("port-guide",
            "L1 电下联看宽度与 SNR，光上联及 L2 看光功率。板载 L1 无机箱健康位，不适用项留空。"
            if i==4 else "Leaf 与 Spine · 双端光功率需有对端读数。卡侧通道需选点采样，未采不代表正常。"))
        boxes.append(heading("context","节点关联对照 · 仅随节点变化，独立于上方端口选择"))
        if i==4:
            for key in ("l1-width","l1-snr"):
                for t in b[key]["targets"]:
                    t["legend"]+=" · {{port}}"
            boxes.append(die_counter("host-sio","节点内 SIO CRC",'node_uid="$node"'))
            boxes+=ordered(b,"map-l1_down map-l1_up l1-width l1-snr l1-power l2-power l2-crc l2-fec")
        else:
            for name in ("light","crc"):
                for t in b[name]["targets"]:
                    t["expr"]=("bottomk" if name=="light" else "topk")+"(1,"+t["expr"]+")"
            b["light"]["name"]="直连下联 · 各方向最弱光功率 dBm"
            b["crc"]["name"]="直连下联 · 各类最大错误增量"
            boxes+=ordered(b,"map-leaf_down map-leaf_up link queue uplink-ecn spine crc light")
        if i==6:
            boxes.extend([module_table('node_uid="$node"'),losses('node_uid="$node"'),
                          chart("module-capacity","本机各模块可用容量 · Gbit/s",
                                ("卡 {{card}}",q("sre_sim_roce_module_available_gbps"))),
                          chart("module-traffic","本机各模块发送流量 · Gbit/s",
                                ("卡 {{card}}",q("sre_sim_roce_module_traffic_gbps"))),
                          chart("host-rails","按需主备口流量 · Gbit/s",
                                ("卡 {{card}} Die {{die}}",q("sre_sim_die_roce_gbps"))),
                          chart("host-link","按需网口状态 · 1 在线，0 断开",
                                ("卡 {{card}} Die {{die}}",q("sre_sim_die_link_up"))),
                          findings('node_uid="$node"')])
        boards[i]["panels"]=boxes
    # Keep the saved report namespace separate from both raw metrics and live node colors.
    saved_fields=("result","coverage","node_coverage","node_findings","die_scope","die_finding",
                  "log_count","evidence","optic_event","window_end_seconds","last_run_ok")
    import re
    saved_pattern=re.compile(r"sre_patrol_("+("|".join(saved_fields))+r")\{")
    for bid,board in boards.items():
        if bid==11:
            next(p for p in board["panels"] if p["id"]=="delivery")["name"]="最近报告日志检查与当前投递状态"
        if bid in (6,7,12):
            board["panels"].insert(0,deepcopy(report))
        if bid==4:
            board["panels"].insert(0,heading("sio-note","SIO CRC 仅在选点采样且统计窗内有足够样本时展示"))
        for item in board["panels"]:
            if item["id"]=="quality":
                item["targets"][-1]["legend"]="已存报告 1"
            for t in item.get("targets",()):
                t["expr"]=saved_pattern.sub(r"sre_patrol_saved_\1{",t["expr"])
                if item["id"] in ("die-clock","die-network","host-rails","host-link","module-capacity",
                                  "module-traffic","optic-traffic","die-usage","die-frequency_mhz","die-hbm_util",
                                  "die-health","die-temperature","die-link_up","die-roce_gbps","die-ub_capacity_gbs"):
                    expr=t["expr"]
                    keys="node_uid,card" if "sre_sim_roce_module_" in expr else "node_uid,card,die"
                    t["expr"]=f"({expr}) or on({keys}) ("+expr.replace("sre_sim_","sre_base_")+")"
                    item["name"]=item["name"].replace("按需","基础与选点")
                    item["description"]="60 秒基础合成值，选点采样优先。基础值不参与巡检。"
                if item["id"] in ("module-loss","local-events","logs","port-observations"):
                    item["description"]="仅列命中事件。请先确认采样及报告时效，空表不表示健康。"
        for link in board["links"]:
            if link["url"].endswith("/api/sim-latest-report"):
                link["title"]="下载后台报告（任务卡报告请回原会话）"
            if link["url"].endswith("node=sim-node-01"):
                link["title"]="示例主机 · sim-node-01"
        board["links"].append(dict(title="静态拓扑与通信路径",url=f"http://127.0.0.1:{admin_port}/cluster-view.html",targetBlank=True))
        for item in board["panels"]:
            # Evaluate each series at the sampling mode of that timestamp.
            # Old samples without cadence metadata retain their former 3m window.
            for t in item.get("targets",()):
                expr=t.get("expr","")
                if "[1m]" not in expr and "[3m]" not in expr:
                    continue
                demo=expr.replace("[3m]","[1m]")
                daily=expr.replace("[1m]","[3m]")
                t["expr"]=f"(({demo}) and on() {fast}) or (({daily}) unless on() {fast})"
                for label in ("近 1 分钟","近 3 分钟","近一分钟","每分钟"):
                    item["name"]=item["name"].replace(label,"统计窗")
                    t["legend"]=t.get("legend","").replace(label,"统计窗")
                item["description"]="统计窗随采集切换，5 秒用 1 分钟，60 秒用 3 分钟。样本不足时留空。"
        board["panels"]=arrange([sampling()]+board["panels"])
    return boards
