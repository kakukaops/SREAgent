"""Scaled or sampled workers on one synthetic job, independent of production bindings."""
from collections import defaultdict
from functools import lru_cache
import json
import math

from modules.cluster_inspection.lab import a3_logs, extended_logs, metric_samples
from modules.cluster_inspection.src import log_library, rules, service
from modules.cluster_inspection.src.inspection_catalog import catalog, SCOPES
from modules.observability.src.npu_metric_catalog import BY_KEY
from . import inspection_fabric as fabric, targets as placement

CLUSTER = "synthetic-a3-1024" if fabric.FULL else "synthetic-a3-inspection"
INDEX = "sre-sim-a3-1024" if fabric.FULL else "sre-sim-a3-inspection-v1"
NODES = fabric.NODES
NAMESPACE = "sre-demo"
JOB = dict(job_uid="sim-training", run_id="sim-run", attempt_id="sim-attempt")
FIELDS = tuple(catalog())
SCENES = {
    "healthy":"健康对照", "cpu":"CPU 竞争和容器限流", "memory":"内存压力和 OOM",
    "disk":"磁盘读写变慢", "nfs":"共享 NFS 重传（两台）", "full":"挂载及 PVC 空间耗尽",
    "pod":"容器重启和退避", "schedule":"调度和挂载异常", "input":"数据加载慢",
    "checkpoint":"保存超时", "loss":"非有限损失和跳步", "card-slow":"NPU 活跃低频",
    "ecc":"HBM ECC 和设备复位", "switch-fault":"RoCE 共享上联拥塞 · 01 发往 04",
    "lingqu-fault":"灵衢 P3 · L2 单口收光衰减", "ub-shared":"灵衢 P3 · L2 多下联异常", "roce-link":"RoCE 接入链路断开", "scrape":"目标采集失败", "mixed":"主机 01 磁盘慢、02 内存压力",
    "hbm":"HBM 容量耗尽", "optics":"光模块退化", "chassis":"交换机供电与散热异常",
    "electrical":"灵衢 P3 · L1 电口降宽", "visibility":"设备清单减少", "idle":"训练进程数降低",
    "codes":"内存与交换机码表验证（多事件）"
}


def names(raw):
    return {BY_KEY[n[1:]].official if n.startswith("@") else
            "sre_sim_a3_"+n[1:] if n.startswith("/") else n for n in raw.split()}


AFFECTED = {
    "cpu":names("node_load1 node_cpu_seconds_total node_pressure_cpu_waiting_seconds_total container_cpu_cfs_throttled_periods_total container_cpu_usage_seconds_total sre_training_phase_cpu_seconds"),
    "memory":names("node_memory_MemAvailable_bytes node_pressure_memory_waiting_seconds_total node_vmstat_oom_kill container_memory_working_set_bytes container_oom_events_total"),
    "disk":names("node_disk_read_time_seconds_total node_disk_write_time_seconds_total node_disk_read_bytes_total node_disk_written_bytes_total node_disk_io_now node_disk_io_time_seconds_total node_pressure_io_waiting_seconds_total"),
    "nfs":names("node_nfs_rpc_retransmissions_total node_pressure_io_waiting_seconds_total"),
    "full":names("node_filesystem_avail_bytes node_filesystem_files_free node_filesystem_readonly kubelet_volume_stats_available_bytes kubelet_volume_stats_inodes_free kubelet_volume_stats_used_bytes"),
    "pod":names("kube_pod_container_status_restarts_total kube_pod_container_status_waiting_reason kube_pod_container_status_ready kube_pod_status_ready"),
    "schedule":names("kube_node_spec_unschedulable kube_node_status_condition kube_pod_status_scheduled"),
    "input":names("sre_training_data_wait_seconds"),
    "checkpoint":names("sre_training_checkpoint_seconds"),
    "loss":names("sre_training_skipped_steps_total"),
    "card-slow":names("@frequency_mhz @temperature @power @hbm_temperature @core_util @cube_util @vector_util @overall_util"),
    "ecc":names("@health @error_code @ecc_single_total @ecc_double_total @ecc_single_current @ecc_double_current @ecc_single_pages @ecc_double_pages machine_healthy_npu_nums machine_unhealthy_npu_nums"),
    "switch-fault":names("@roce_cnp_rx_total @roce_pfc_rx_total @roce_retransmit_total @roce_tx_total /trend_ecn_marks_total /trend_discards_total /egress_queue_bytes /live_port_tx_bytes_per_second /trend_port_tx_packets_total /port_state npu_chip_info_bandwidth_tx"),
    "lingqu-fault":names("@hccs_tx npu_chip_info_hccs_bandwidth_info_tx_X npu_chip_info_hccs_statistic_info_tx_cnt_X /optical_rx_alarm /optical_lane_rx_power_dbm /live_optical_rx_power_dbm /optical_media_snr_db /trend_crc_errors_total /trend_fec_uncorrectable_total /trend_fec_corrected_total /port_state sre_a3_switch_optical_rx_power_dbm"),
    "roce-link":names("@network_health npu_chip_info_link_status npu_chip_info_bandwidth_rx npu_chip_info_bandwidth_tx @roce_rx_total @roce_tx_total /live_port_link_up /trend_link_down_total /live_port_rx_bytes_per_second /live_port_tx_bytes_per_second /trend_port_rx_packets_total /trend_port_tx_packets_total /port_state"),
    "hbm":names("@hbm_used_mb @hbm_util @hbm_bandwidth_util @hbm_temperature"),
    "optics":names("@optical_temp @optical_tx_mw @optical_vcc_mv /live_optical_tx_power_dbm /optical_lane_tx_power_dbm /optical_lane_tx_bias_amperes /optical_lane_host_snr_db /optical_lane_media_snr_db /optical_media_snr_db /optical_supply_voltage_volts /optical_temperature_celsius /trend_fec_corrected_total"),
    "chassis":names("/switch_cpu_utilization_ratio /switch_memory_utilization_ratio /switch_fan_ok /switch_health /switch_psu_ok /switch_power_watts /switch_temperature_celsius /device_state"),
    "electrical":names("@hccs_crc_total @hccs_rx npu_chip_info_hccs_bandwidth_info_rx_X /live_electrical_hilink_snr_db /electrical_lane_width /live_port_link_speed_bytes_per_second /trend_crc_errors_total /port_state"),
    "visibility":names("machine_card_nums machine_npu_nums machine_healthy_npu_nums @hbm_total_mb"),
    "idle":names("@processes @core_util @overall_util"),
    "scrape":names("up machine_unknown_npu_nums machine_healthy_npu_nums node_filesystem_device_error"),
}
AFFECTED["ub-shared"]=AFFECTED["lingqu-fault"].copy()
# Data runs from node 01 to 04. CNP travels in the reverse direction.
RECEIVER=names("@roce_cnp_tx_total @roce_ecn_total @roce_rx_total npu_chip_info_bandwidth_rx")
for key in ("disk","nfs"):
    AFFECTED[key].add("sre_training_data_wait_seconds")
for key,metrics in AFFECTED.items():
    if key!="scrape":
        metrics.update(names("sre_training_phase_duration_seconds sre_training_step_duration_seconds sre_training_tokens_per_second"))

EVENTS = {
    "electrical":"switch.active-F10509",
    "memory":"oom", "disk":"block-io-error io-retry storage-read-retry", "nfs":"storage-timeout nfs-unresponsive io-retry",
    "full":"filesystem-readonly no-space", "pod":"restart Unhealthy BackOff data-worker-exit",
    "schedule":"scheduling FailedMount FailedAttachVolume Evicted NodeNotReady",
    "input":"data-retry data-read-retry", "checkpoint":"checkpoint-failure",
    "loss":"skipped-update nonfinite-loss", "ecc":"device-reset runtime-code",
    "switch-fault":"network-retry hccl-retry communication", "roce-link":"port-down switch.active-8130059",
    "lingqu-fault":"communication switch.active-8130059", "ub-shared":"communication switch.active-8130059",
    "codes":"memory-ecc " + " ".join(family+"-"+code for family,(_,_,codes) in log_library.FAMILIES.items() for code in codes),
}


def local(fault,i):
    if fault=="ub-shared" and i<3:
        return fault
    if fault=="mixed":
        return ("disk","memory")[i] if i<2 else "healthy"
    return fault if i==0 or (fault=="nfs" and i==1) else "healthy"


BASE_CARD = names("@health @network_health @frequency_mhz @temperature @hbm_temperature @core_util @cube_util @vector_util @hbm_util @power @ecc_single_total @ecc_double_total @roce_retransmit_total @roce_tx_total @roce_pfc_rx_total @roce_cnp_rx_total @roce_ecn_total")
BASE_PORT = names("/live_port_link_up /port_state /live_electrical_hilink_snr_db /electrical_lane_width /live_optical_rx_power_dbm /live_optical_tx_power_dbm /trend_crc_errors_total /trend_fec_uncorrectable_total /egress_queue_bytes /trend_ecn_marks_total /live_port_rx_bytes_per_second")


def objects(field, focus=None):
    keys=SCOPES[field.scope][1].split(",")
    if "switch_uid" in keys:
        emitted=set()
        if focus and focus.chassis and "port" not in keys:
            yield 0,dict(switch_uid=focus.chassis),None
            return
        for port in (focus.ports if focus else fabric.ports()):
            if not focus and "port" in keys and not fabric.detailed(port.node) and field.name not in BASE_PORT:
                continue
            if "port" not in keys:
                if focus:
                    continue
                if port.role not in ("l2_down","leaf_down","spine_down") or port.device in emitted:
                    continue
                emitted.add(port.device)
            elif not fabric.supports(port,field):
                continue
            tags=dict(switch_uid=port.device,port=port.port,lane="1")
            yield port.node,{k:tags[k] for k in keys},port
        return
    job_level=field.scope in ("作业","训练尝试")
    indexes=range(1 if job_level else len(NODES))
    if focus:
        indexes=(0,) if job_level else focus.nodes
    for i in indexes:
        if not focus and "vdie_id" in keys and not fabric.detailed(i) and field.name not in BASE_CARD:
            continue
        vals=dict(node_uid=NODES[i],lane="1",job="inspection-probe",instance=NODES[i],
                  namespace=NAMESPACE,rank=str(i*8),phase="data_load",run_id=JOB["run_id"],
                  attempt_id=JOB["attempt_id"],pod_uid=f"sim-pod-{i+1}",container="worker",
                  id="worker",cpu="0",mode="steal",device="eth0" if field.scope=="网卡" else "nvme0n1",
                  mountpoint="/training",persistentvolumeclaim="train-data",reason="CrashLoopBackOff",
                  condition="Ready" if field.name=="kube_node_status_condition" else "false",status="false")
        cards=range(8 if "vdie_id" in keys else 1)
        if focus and "vdie_id" in keys:
            if focus.card is None:
                continue
            cards=(focus.card,)
        for card in cards:
            for plane in fabric.PLANES if "link" in keys else (None,):
                vals.update(vdie_id=focus.label if focus and focus.die else str(card),link=str(plane))
                yield i,{k:vals[k] for k in keys},None


def applies(name,i,tags,port,scene):
    if port:
        if scene in ("lingqu-fault","ub-shared") and name.endswith(("port_tx_bytes_per_second","port_tx_packets_total")):
            return port.role=="l1_up" and port.plane==fabric.FAULT_PLANE and port.node<(3 if scene=="ub-shared" else 1)
        if scene in ("lingqu-fault","ub-shared") and name.endswith(("port_rx_bytes_per_second","port_rx_packets_total")):
            return fabric.hit(port,scene)
        if scene=="switch-fault" and name.endswith(("port_tx_bytes_per_second","port_tx_packets_total")):
            return (fabric.hit(port,scene) or
                    (port.role=="spine_down" and port.node==3 and port.device=="sim-roce-spine-a") or
                    (port.role=="leaf_down" and port.node==3 and port.card==0))
        if scene=="switch-fault" and name.endswith(("port_rx_bytes_per_second","port_rx_packets_total")):
            return ((port.role=="leaf_up" and port.node==3 and port.port=="sim-up-a") or
                    (port.role=="spine_down" and port.node==0 and port.device=="sim-roce-spine-a") or
                    (port.role=="leaf_down" and port.node==0 and port.card==0))
        if scene=="electrical" and name.endswith(("port_rx_bytes_per_second","port_tx_bytes_per_second","port_rx_packets_total","port_tx_packets_total")):
            return fabric.hit(port,scene)
        if scene=="switch-fault" and name.endswith("pfc_pause_total"):
            return port.node==0 and port.role=="leaf_down" and port.card==0
        return name in AFFECTED.get(scene,()) and fabric.hit(port,scene)
    if tags.get("vdie_id","0")!="0" or tags.get("link",str(fabric.FAULT_PLANE))!=str(fabric.FAULT_PLANE):
        return False
    if scene=="switch-fault" and i==3:
        return name in RECEIVER
    return name in AFFECTED.get(local(scene,i),())


def wire_key(wire,tags):
    tags=tags.copy()
    if wire.endswith("_X"):
        wire=wire[:-1]+tags.pop("link" if "link" in tags else "lane")
    if wire=="up":
        wire="sre_inspection_probe_up"
    tags.update(cluster_id=CLUSTER,source="synthetic")
    return wire+"{"+",".join(f"{k}={json.dumps(v)}" for k,v in tags.items())+"}"


@lru_cache(maxsize=1)
def layout():
    rows=[]
    for field in FIELDS:
        for i,tags,port in objects(field):
            scenarios=tuple(f for f in SCENES if applies(field.name,i,tags,port,f))
            key=wire_key(field.name,tags)
            rows.append((field.name,i,key,scenarios))
    return rows


@lru_cache(maxsize=1)
def display_layout():
    # Supplement the physical-port view without adding queries to the inspection plan.
    rows=[]
    if fabric.FULL:
        for field in FIELDS:
            if field.name not in names("/live_port_tx_bytes_per_second /live_port_link_speed_bytes_per_second"):
                continue
            for port in fabric.ports():
                if fabric.detailed(port.node):
                    continue
                tags=dict(switch_uid=port.device,port=port.port,cluster_id=CLUSTER,source="synthetic")
                key=field.name+"{"+",".join(f"{k}={json.dumps(v)}" for k,v in tags.items())+"}"
                scenes=tuple(f for f in SCENES if applies(field.name,port.node,tags,port,f))
                rows.append((field.name,port.node,key,scenes))
    return rows


@lru_cache(maxsize=1)
def static_keys():
    return {row[2] for row in layout()+display_layout()}


@lru_cache(maxsize=128)
def selected(obj):
    """Small per-object supplement. No all-port expansion or duplicate series."""
    focus=placement.resolve(obj)
    rows={}
    changed=set().union(*(AFFECTED[k] for k in focus.scenes))
    for field in FIELDS:
        name=field.name
        for i,tags,port in objects(field,focus):
            if "vdie_id" not in tags and "switch_uid" not in tags and name not in changed:
                continue
            if "link" in tags and (not focus.ports or tags["link"]!=str(focus.ports[0].plane)):
                continue
            hits=[]
            for scene in focus.scenes:
                affected=name in AFFECTED[scene]
                if port:
                    affected=affected and port in focus.affected
                    if scene in ("lingqu-fault","ub-shared","switch-fault"):
                        if name.endswith(("port_tx_bytes_per_second","port_tx_packets_total")):
                            affected=port.role in ("l1_up","leaf_up")
                        if name.endswith(("port_rx_bytes_per_second","port_rx_packets_total")):
                            affected=port.role in ("l2_down","spine_down")
                if affected:
                    hits.append(placement.token(scene,obj))
            rows[wire_key(name,tags)]=(name,i,tags,tuple(hits))
    return rows


@lru_cache(maxsize=2)
def target_index(tokens):
    result=defaultdict(list)
    for token in tokens:
        _,obj=token.split(placement.SEP,1)
        for key,(_,_,_,hits) in selected(obj).items():
            if token in hits:
                result[key].append(token)
    return {k:tuple(v) for k,v in result.items()}


def render(elapsed,fault,durations,occurrences,stamp,target=None):
    lines=[]
    current=placement.token(fault,target)
    tagged=tuple(k for k in dict.fromkeys([*durations,*occurrences,current]) if placement.SEP in k)
    index=target_index(tagged)
    rows=layout()+display_layout()
    if target:
        rows.extend((name,i,k,()) for k,(name,i,_,_) in selected(target).items() if k not in static_keys())
    displayed = {}
    chart_fields = {BY_KEY[k].official:k for k in
                    ("frequency_mhz","hbm_util","health","temperature","optical_tx_mw")}
    for name,i,key,scenes in rows:
        if key in index:
            scenes=scenes+index[key]
        unit,normal,bad,mode=metric_samples.SHAPES[name]
        active=current in scenes
        if "switch_uid=" in key:
            if name.endswith("link_speed_bytes_per_second") and "sim-phy-" in key:
                normal,bad=28e9,14e9
            elif name.endswith("link_speed_bytes_per_second") and "/l" in key:
                normal,bad=25e9,12.5e9
            if name.startswith("sre_sim_a3_trend_port_") and name.endswith("_packets_total"):
                normal,bad=18e9*10/4096,7e9*10/4096
        if name in (BY_KEY["roce_tx_total"].official,BY_KEY["roce_rx_total"].official):
            normal,bad=18e9*10/4096,7e9*10/4096
        if name in ("npu_chip_info_bandwidth_rx","npu_chip_info_bandwidth_tx"):
            normal,bad=18000,7000
        if name in (BY_KEY["hccs_rx"].official,BY_KEY["hccs_tx"].official):
            bad=normal-6+1.8
        value=bad if active else normal
        if mode in ("delta","window"):
            value=100+normal*elapsed/10
            for f in scenes:
                interval=0 if f.partition(placement.SEP)[0]=="roce-link" else bad
                value+=(interval-normal)*durations.get(f,0)/10
            if not unit.startswith(("秒","CPU 秒")):
                value=int(round(value,6))
        elif mode=="event":
            value=bad*sum(occurrences.get(f,0) for f in scenes)
        elif mode=="progress":
            value=stamp//1000
        elif mode=="uptime":
            value=normal+int(elapsed)
        elif mode in ("gauge","integer"):
            if not name.startswith(("kubelet_volume_stats_","npu_chip_info_bandwidth_")) and "bytes_per_second" not in name:
                value*=1+.006*math.sin(elapsed/7+i)
            if mode=="integer" or unit=="B":
                value=round(value)
        if name=="npu_chip_link_up_num":
            keys=[v for v in scenes if v.partition(placement.SEP)[0]=="roce-link"]
            value=max(0,sum(occurrences.get(v,0) for v in keys)-int(current in keys))
        if active and fault=="roce-link" and ("bandwidth" in name or "bytes_per_second" in name):
            value=0
        if active and name.endswith(("port_rx_bytes_per_second","port_tx_bytes_per_second")) and fault=="electrical":
            value=7e9
        if target and "/die-" in target and active and fault=="electrical" and name.endswith("link_speed_bytes_per_second"):
            value=14e9
        if active and name==BY_KEY["hbm_util"].official:
            value=100
        if active and name in ("node_filesystem_files_free","kubelet_volume_stats_available_bytes","kubelet_volume_stats_inodes_free"):
            value=0
        if active and name=="kubelet_volume_stats_used_bytes":
            value=1024<<30
        if target and name in chart_fields and 'vdie_id="d' in key:
            displayed[chart_fields[name]]=value
        lines.append(f"{key} {value}")
    if target:
        focus=placement.resolve(target)
        if focus.die:
            lines.extend(rail_metrics(focus,fault,displayed))
    return "\n".join(lines)+"\n"


def rail_metrics(focus, fault, displayed):
    """Offered traffic on a synthetic pair. No actual routing or fault labels."""
    from modules.cluster_view.src.inventory import inventory
    dual=inventory().dual
    switched=bool(focus.rail and fault=="roce-link")
    for idx,obj in enumerate(focus.rail or (focus.die,)):
        d=dual.dies[obj]
        failed=idx==0 and fault=="roce-link"
        rate=(0 if idx%2==0 else 22) if switched else (0 if failed else 18)
        labels=dict(node_uid=d["node"],card=str(d["phy"]//2),die=str(d["index"]))
        values=dict(roce_gbps=rate*8,link_up=int(not failed),
                    ub_capacity_gbs=182 if idx==0 and fault=="electrical" else 196)
        if idx==0:
            values.update(displayed)
        for name,value in values.items():
            yield wire_key("sre_sim_die_"+name,labels)+f" {value}"


@lru_cache(maxsize=1)
def sources(target=None):
    focus=placement.resolve(target) if target else None
    result=[]
    for template in (a3_logs.config,extended_logs.config):
        for src in template()["plans"][0]["log_scan"]["sources"]:
            targets=[]
            for i,node in enumerate(NODES):
                if not fabric.detailed(i) and not (focus and i in focus.nodes) and src["name"] not in ("kernel","device","kubernetes"):
                    continue
                t=dict(src["targets"][0],uid=node)
                if src["scope"]=="pod":
                    t["pod_uid"]=f"sim-pod-{i+1}"
                targets.append(t)
            if src["scope"]=="port":
                targets=[dict(src["targets"][0],uid=p.device,port=p.port) for p in fabric.event_ports()]
                if focus:
                    seen={(t["uid"],t["port"]) for t in targets}
                    targets.extend(dict(src["targets"][0],uid=p.device,port=p.port)
                                   for p in focus.affected if p.identity not in seen)
            src=dict(log_library.expand(src),targets=targets,index=INDEX)
            for rule in src["rules"]:
                rule.pop("alerts",None)
                if "rate" in rule:
                    rule["rate"].update(min_requests=5)
            result.append(src)
    return result


def registry(end,seconds=150,prom=2,es=4,user="root",target=None):
    # Register four windows so historical pod membership can be validated.
    span=seconds*1000+1
    scope=dict(cluster_id=CLUSTER,source="synthetic",end_ms=end,start_ms=end-4*span+1)
    profiles=defaultdict(list)
    assets={}
    for field in FIELDS:
        for _,tags,_ in objects(field):
            key=tuple(sorted(tags.items()))
            profile=assets.setdefault(key,"p"+str(len(assets)))
            profiles[profile].append(field.name)
    if target:
        for name,_,tags,_ in selected(target).values():
            key=tuple(sorted(tags.items()))
            profile=assets.setdefault(key,"p"+str(len(assets)))
            if name not in profiles[profile]:
                profiles[profile].append(name)
    groups=defaultdict(list)
    for key,profile in assets.items():
        groups[tuple(profiles[profile])].append(dict(key))
    # Lab-only thresholds make pressure and throttling visible in a partially affected window.
    policy=dict(revision="inspection-lab-1",thresholds={
        n:dict(op="gt",limit=.15,consecutive=1) for n in sorted(rules.PRESSURE|{rules.CFS})})
    plan=dict(scope,inspection_id="a3-inspection",max_gap_ms=12000,policy=policy,
              groups=[dict(metrics=list(k),inventory=v) for k,v in groups.items()])
    plan["network_inventory"]=dict(source="synthetic",cluster_id=CLUSTER,revision="fabric-v2",
                                   bindings=list(fabric.bindings()))
    snapshot=dict(scope,revision="sim-v2",capabilities=dict(profiles),
                  assets=[dict(labels=dict(k),profile=v) for k,v in assets.items()])
    job=dict(JOB,cluster_id=CLUSTER,namespace=NAMESPACE,source="synthetic",inventory_revision="sim-v2",
             revision="binding-v2",world_size=len(NODES)*8,segments=[
                 dict(JOB,start_ms=scope["start_ms"],end_ms=end,source_ref="sim-placement",
                      members=[dict(rank=fabric.demo_rank(fabric.HOSTS[i],c),node_uid=n,vdie_id=str(c),physical_npu=fabric.access()[i,c].peer,pod_uid=f"sim-pod-{i+1}")
                               for i,n in enumerate(NODES) for c in range(8)])])
    fields={"cluster_id","namespace","source","kind","@timestamp","node_uid","switch_uid"}
    keys={"cluster_id","source"}|{k for key in assets for k,_ in key}
    site=dict(revision="sim-v1",labels={k:k for k in sorted(keys)},
              metrics={f.name:dict(name="sre_inspection_probe_up" if f.name=="up" else f.name,
                                    **({"healthy":1} if f.name in rules.HEALTH else {})) for f in FIELDS},
              logs=dict(index=INDEX,keyword_suffix="",fields={k:k for k in sorted(fields)}))
    logs=[dict(src,history_offsets_ms=[i*span for i in range(1,4)]) if "history_offsets_ms" in src else src
          for src in sources(target)]
    item=dict(plan=plan,snapshot=snapshot,site_mapping=site,workload=job,users=[user],verified_prom=True,
              nightingale=dict(prom=prom,es=es),budget=dict(prom_requests=2304 if target else 2048,es_requests=64,seconds=60),
              workflow=dict(job_name=JOB["job_uid"],window_seconds=seconds,max_steps=2,token_budget=4096),
              log_scan=dict(revision="sim-v1",sources=logs))
    config=dict(namespace=NAMESPACE,plans=[item])
    service.validate_registry(config,NAMESPACE)
    return config
