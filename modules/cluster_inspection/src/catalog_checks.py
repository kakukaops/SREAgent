"""Per-metric library for normalized slices, including simulation-only fields.

No additional backend reads. Local changes are candidates, never device faults.
"""
from dataclasses import dataclass
import math
from statistics import median

from modules.common import step_timing

from modules.observability.src.a3_metric_catalog import PREFIX
from modules.observability.src.npu_metric_catalog import BY_KEY
from . import rules, a3_scope
from .rule_library import FREQUENCY, WRITES, TOTAL, IO_NOW, READONLY, WRITE_TIME
from modules.observability.src.metric_names import SWITCH_OPTICAL

MIN_HISTORY = 20
TAIL = 3
HCCS = BY_KEY["hccs_crc_total"].official
OPTICAL = {BY_KEY[k].official for k in ("optical_rx_mw","optical_tx_mw")}
INDEXED = {HCCS:"link", **dict.fromkeys(OPTICAL,"lane")}
DERIVED = {PREFIX+"port_state", PREFIX+"device_state"}
UTIL = BY_KEY["core_util"].official
SUPPORT = {rules.PERIODS, rules.READS, WRITES}
STEP_DURATION = "sre_training_step_duration_seconds"
LAST_STEP = "sre_training_last_step_timestamp_seconds"


@dataclass(frozen=True)
class Check:
    method: str
    text: str


CHECKS = {}


def add(names, method, text):
    for name in names:
        if name in CHECKS:
            raise ValueError("duplicate predicate: "+name)
        CHECKS[name] = Check(method, text)


def fabric(s):
    return [PREFIX+k for k in s.split()]


def chips(s):
    return [BY_KEY[k].official for k in s.split()]


add(["up"],"zero","本窗 up 出现 0，提示抓取失败。不能外推为被采设备故障")
add(fabric("live_port_link_up optical_module_present"),"fall","同一端口从 1 变为 0，复核维护、拔插与管理状态")
add(fabric("switch_health switch_fan_ok switch_psu_ok"),"zero","规范化健康位出现 0，复核机箱或部件状态")
add(fabric("optical_rx_alarm"),"one","接收告警位出现 1，查收光和对端")
add(fabric("switch_uptime_seconds"),"decrease","运行秒数发生回退，核实重启或更换")
add(fabric("live_port_link_speed_bytes_per_second electrical_lane_width"),"decrease","检测协商速率或宽度下降。有明确在用端口额定配置时，最近连续 3 点低于该值也列为候选，需核对维护和计划降速")
add(DERIVED,"derived","回放状态 3 标记已有异常，1 表示样本正常，0 未采样。只作辅助证据，不重复计票")
add([HCCS]+fabric("trend_crc_errors_total trend_fec_uncorrectable_total trend_link_down_total trend_discards_total trend_port_discards_total"),
    "increase","同链路计数无回退且本窗增量大于零，按方向核对误码、断链或丢弃")
add(fabric("trend_cnp_total trend_ecn_marks_total trend_pfc_pause_total trend_retransmits_total trend_fec_corrected_total"),
    "rate_high","按相邻采样间隔算每秒新增量，持续升高时联查同向流量。不能单凭增加判拥塞")
add(fabric("trend_port_rx_packets_total trend_port_tx_packets_total"),"rate_both","同向包速率持续下降或上升，核实业务量及端口状态")
add(fabric("live_port_rx_bytes_per_second live_port_tx_bytes_per_second switch_power_watts"),"both","同一对象的速率或功耗持续偏移，核对负载或限功率策略")
add(fabric("live_electrical_hilink_snr_db optical_media_snr_db optical_lane_host_snr_db optical_lane_media_snr_db"),
    "low","同端口或通道信噪比持续降低，核对介质和 FEC")
add(fabric("live_optical_rx_power_dbm live_optical_tx_power_dbm optical_lane_rx_power_dbm optical_lane_tx_power_dbm optical_lane_tx_bias_amperes optical_supply_voltage_volts"),
    "both","同端口同方向读数持续偏移，复核模块规格、在位和对端。dBm 可为负")
add(fabric("switch_temperature_celsius optical_temperature_celsius switch_cpu_utilization_ratio switch_memory_utilization_ratio egress_queue_bytes"),
    "high","同一对象的温度、占用或排队量持续偏高，复核散热、负载或流控")
add(["node_load1"],"high","一分钟负载持续偏高，联查核数、运行队列和 I/O 等待")
add([STEP_DURATION],"high","用前 20 个可用观测建立动态参考。可对齐最近完成时间时折叠重复读数。仅为窗口线索，不能按抓取次数确认慢步数")
add(["sre_training_phase_duration_seconds"],"high","完成步或阶段耗时持续升高，核实同轮次、角色、负载和保存动作")
add(["sre_training_phase_cpu_seconds"],"both","同一 Rank 和阶段 CPU 耗时持续偏移，联查阶段墙钟及等待")
add([LAST_STEP],"progress","按最近有效推进间隔的中位数和 MAD 计算动态期限，至少五个正间隔。仅提示进度延迟，不能据此判 Hang")
add(OPTICAL,"both","比较同 Lane 收发光功率的持续偏移，原始单位 mW。按模块规格复核")
add(chips("ecc_enabled optical_present"),"fall","启用或在位状态 1→0，复核预期配置与维护窗口")
add(chips("processes hbm_total_mb"),"decrease","进程数或可用总量下降，复核重启、弹性伸缩及资源重分配")
add(chips("voltage optical_vcc_mv"),"both","电压持续高于或低于窗内参考带。光模块还需同刻在位")
add(chips("optical_temp hbm_util"),"high","温度或占用率持续升高。光模块还需同刻在位")
add(chips("roce_rx_total roce_tx_total"),"rate_both","比较同一端点的相邻包速率，持续偏移时联查负载和对端")
add(chips("roce_cnp_rx_total roce_cnp_tx_total roce_pfc_rx_total roce_pfc_tx_total roce_ecn_total"),
    "rate_high","按时间归一后持续增加时复核同方向流量、队列与拥塞，不能单独定责")
add([rules.RETRIES,rules.READ_TIME,WRITE_TIME],"ratio_high",
    "同对象相邻增量相除，重传比例或每次读写耗时持续偏高。分母必须为正")
add(["node_network_receive_bytes_total","node_network_transmit_bytes_total"],"rate_both","同一网卡字节速率持续偏移，排除业务流量变化")
add([IO_NOW],"high","在途请求持续偏高，复核完成率与超时")
add(["node_memory_MemAvailable_bytes"],"low","可用内存持续偏低，复核回收和 OOM")
add([TOTAL],"decrease","总内存下降，查重启和资源变更")
add([READONLY],"rise","挂载由可写变为只读，排除计划变更")
add(chips("frequency_mhz core_util cube_util vector_util overall_util power hccs_rx hccs_tx"),
    "low","核实活跃负载后查持续下降；未证明可比性时只保留观察值")
add(chips("temperature hbm_temperature hbm_bandwidth_util"),"high","检查持续升高并核实负载及热环境")
add([SWITCH_OPTICAL],"both","同端口同 Lane 收光持续偏移，核实模块与对端。dBm 可为负")

for field_name, field in a3_scope.FIELDS.items():
    add([field_name], field.method, field.rule)
    if field_name.endswith("_X"):
        INDEXED[field_name] = "link"

FRACTIONAL = {"node_cpu_seconds_total", "container_cpu_usage_seconds_total", "node_disk_io_time_seconds_total"}
AVAILABLE = {"kubelet_volume_stats_available_bytes","kubelet_volume_stats_inodes_free","node_filesystem_files_free"}
WAIT_REASONS = {"CrashLoopBackOff","ImagePullBackOff","ErrImagePull","CreateContainerConfigError",
                "CreateContainerError","InvalidImageName","RunContainerError"}
SIGNED = {n for n in CHECKS if n.endswith(("_dbm","_db","_celsius"))}
FLAGS = {n for n,s in CHECKS.items() if s.method in ("zero","one","rise","fall","waiting","condition")}
COUNTERS = {n for n,s in CHECKS.items() if s.method.startswith("rate_") or s.method in ("increase","cpu")}
RATIOS = set(fabric("switch_cpu_utilization_ratio switch_memory_utilization_ratio"))
DISCRETE = AVAILABLE | set(chips("processes")) | {IO_NOW, PREFIX+"electrical_lane_width"} | {n for n in CHECKS if n.startswith("machine_")}


PERCENT = set(chips("core_util cube_util vector_util overall_util hbm_util hbm_bandwidth_util"))


def shift(values, mode):
    """A conservative in-window change screen, not a healthy historical baseline."""
    ref = values[:MIN_HISTORY]
    center = median(ref)
    width = 3 * median(abs(v-center) for v in ref) / .6745
    upper, lower = max(max(ref), center+width), min(min(ref), center-width)
    if not math.isfinite(upper) or not math.isfinite(lower):
        raise ValueError("invalid reference")
    # Freeze the reference, then check every subsequent point. Keep the most
    # recent qualifying interval, even if the last sample has recovered.
    run, prior, found = 0, None, None
    for i in range(MIN_HISTORY, len(values)):
        v = values[i]
        side = None
        if mode != "low" and v > upper and not math.isclose(v,upper,abs_tol=1e-12):
            side = "high"
        elif mode != "high" and v < lower and not math.isclose(v,lower,abs_tol=1e-12):
            side = "low"
        run = (run + 1 if side == prior else 1) if side else 0
        prior = side
        if run >= TAIL:
            found = side, upper if side == "high" else lower, i-run+1, i
    return found


# Optional temporal comparisons for metrics whose default is a physical boundary.
REFERENCE_METHODS = {**dict.fromkeys(rules.PRESSURE,"rate_high"),rules.CFS:"ratio_high",
                     "node_filesystem_avail_bytes":"low"}


def step_window(points, completions):
    """Duration gauges describe a window. Even paired samples cannot prove Step IDs."""
    separate = []
    previous = None
    if completions is not None and len(points)!=len(completions):
        return dict(status="unknown", reason="unaligned_step_clock")
    for i,point in enumerate(points):
        ts,value = point["timestamp_ms"],point["value"]
        if value <= 0:
            return dict(status="unknown", reason="invalid_step_duration")
        if completions is not None:
            stamp = completions[i]["value"]
            if (completions[i]["timestamp_ms"]!=ts or not math.isfinite(stamp)
                    or not 0 < stamp <= ts/1000 or (previous is not None and stamp < previous)):
                return dict(status="unknown", reason="unaligned_step_clock")
            if stamp==previous:
                if value!=separate[-1]["value"]:
                    return dict(status="unknown", reason="conflicting_step_duration")
                continue
            previous = stamp
        separate.append(point)
    info = dict(observations=len(separate), basis="completion_window" if completions is not None else "sample_window")
    if len(separate)<=MIN_HISTORY:
        return dict(info, status="unknown",reason="insufficient_window_reference")
    detector = step_timing.StepHistory([p["value"] for p in separate[:MIN_HISTORY]])
    strongest = None
    priority = {"sustained":4,"intermittent":3,"spike":2,"drift":1}
    for i in range(MIN_HISTORY,len(separate)):
        v = separate[i]["value"]
        timing = detector.observe(i,v)
        pattern = timing["pattern"]
        if timing["drift"] and pattern in ("isolated","short"):
            pattern = "drift"
        if pattern not in priority or (strongest and priority[strongest["pattern"]]>priority[pattern]):
            continue
        first = {"sustained":timing["first"],"intermittent":next(iter(timing["hits"]),i),
                 "drift":i-step_timing.SHORT+1,"spike":i}[pattern]
        if pattern=="drift":
            v, limit = timing["short_center"], timing["drift_limit"]
        else:
            limit = timing["limit"]
        strongest = dict(info,status="candidate",reason="step_window_"+pattern,pattern=pattern,
                         value=v,start_ms=separate[first]["timestamp_ms"],end_ms=separate[i]["timestamp_ms"],
                         reference_limit=limit,reference_count=timing["history_count"],
                         expected_seconds=timing["center"])
    if strongest:
        return strongest
    if len(separate)<MIN_HISTORY+TAIL:
        return dict(info,status="unknown",reason="insufficient_window_reference")
    return dict(info,status="not_met",reason="condition_not_met")


def evaluate(name, points, end, gap, *, support=(), active=False, step_limit=None, normalize=False, completions=None):
    method = REFERENCE_METHODS[name] if normalize and name in REFERENCE_METHODS else CHECKS[name].method
    def unknown(reason):
        return dict(status="unknown",reason=reason)
    if not points:
        return unknown("missing_samples")
    ts = [p["timestamp_ms"] for p in points]
    values = [p["value"] for p in points]
    if not gap or ts[-1] > end or end-ts[-1] > gap or any(
            not 0 < b-a <= gap for a,b in zip(ts,ts[1:])):
        return unknown("stale_or_discontinuous")
    if any(not math.isfinite(v) or (name not in SIGNED and v < 0)
           or (name in FLAGS and v not in (0,1)) or (name in RATIOS and v > 1)
           or (name in DISCRETE and int(v)!=v) or (name in COUNTERS and name not in FRACTIONAL and (int(v)!=v or v>=2**53))
           for v in values):
        return unknown("invalid_value")
    if name==rules.CFS and any(int(v)!=v or v>=2**53 for v in values):
        return unknown("invalid_count_precision")
    if name in PERCENT and max(values)>100:
        return unknown("invalid_percentage")
    if name in {rules.HBM_TOTAL,TOTAL} and min(values)<=0:
        return unknown("invalid_capacity")
    if method=="derived":
        if any(v not in (1,3) for v in values):
            return unknown("missing_or_invalid_replay")
        return dict(status="support",reason="derived_abnormal" if 3 in values else "derived_normal")
    if name in rules.OPTICAL or method=="ratio_high":
        if not support or ts != [p["timestamp_ms"] for p in support]:
            return unknown("missing_or_unaligned_support")
        if name in rules.OPTICAL and any(p["value"]!=1 for p in support):
            return unknown("module_not_confirmed_present")
    def hit(reason, start, last, value, basis):
        return dict(status="candidate",reason=reason,start_ms=start,end_ms=last,value=value,basis=basis)
    ok = dict(status="not_met",reason="condition_not_met")
    labels = points[-1].get("labels", {})
    if not normalize and name in AVAILABLE and values[-1] == 0:
        return hit("capacity_exhausted",ts[-1],ts[-1],0,"remaining")
    if method=="positive":
        if max(values)>0:
            idx=max(i for i,v in enumerate(values) if v>0)
            reason="health_collection_gap" if name=="machine_unknown_npu_nums" else "unhealthy_chip_count"
            return hit(reason,ts[idx],ts[idx],values[idx],"count")
        return ok
    if method=="condition":
        if name=="kube_node_status_condition":
            condition=labels.get("condition")
            wanted={"Ready":"false","MemoryPressure":"true","DiskPressure":"true",
                    "PIDPressure":"true","NetworkUnavailable":"true"}.get(condition)
            if not wanted or labels.get("status")!=wanted:
                return unknown("unsupported_condition_series")
        elif labels.get("condition")!="false":
            return unknown("unsupported_condition_series")
        if len(values)<TAIL:
            return unknown("insufficient_points")
        active_at = None
        run = 0
        for i,v in enumerate(values):
            run = run+1 if v==1 else 0
            if run >= TAIL:
                active_at = i-run+1, i
        if active_at:
            return hit("persistent_condition",ts[active_at[0]],ts[active_at[1]],1,"condition")
        return ok
    if method=="waiting":
        if labels.get("reason") not in WAIT_REASONS:
            return unknown("unclassified_waiting_reason")
        method="one"
    if method in ("zero","one"):
        expected = int(method=="one")
        for t,v in reversed(list(zip(ts,values))):
            if v == expected:
                return hit("scrape_failed" if name=="up" else "state_alarm",t,t,v,"state")
        return ok
    if len(ts)<2:
        return unknown("insufficient_points")
    diffs = [b-a for a,b in zip(values,values[1:])]
    if method in ("rise","fall","decrease"):
        for i in reversed(range(len(diffs))):
            if (diffs[i]>0 if method=="rise" else diffs[i]<0):
                return hit("state_change" if name in FLAGS else "decrease",ts[i],ts[i+1],diffs[i],"change")
        if name in FLAGS and values[-1] == int(method=="rise"):
            return unknown("expected_state_required")
        return ok
    if min(diffs)<0 and (name in COUNTERS or name in rules.PRESSURE or method in ("progress","ratio_high")):
        return unknown("counter_decreased")
    if method=="increase":
        if max(diffs)>0:
            i=max(i for i,d in enumerate(diffs) if d>0)
            return hit("counter_increase",ts[i]+1,ts[i+1],diffs[i],"delta")
        return ok
    if method=="progress":
        # Legacy step_limit is accepted for plan compatibility, never used as a duration.
        if any(not 0 < v <= t/1000 for t,v in zip(ts,values)):
            return unknown("invalid_completion_time")
        intervals=[d*1000 for d in diffs if d>0]
        if len(intervals)<step_timing.MIN_HEALTHY:
            return unknown("insufficient_progress_history")
        age=end-values[-1]*1000
        limit=step_timing.progress_limit(intervals)
        result=hit("progress_delayed",max(ts[0],round(values[-1]*1000)),end,age,"age_ms") if age>limit else ok
        return dict(result,reference_limit=limit,reference_count=min(len(intervals),step_timing.HISTORY))
    if name==STEP_DURATION and not normalize:
        return step_window(points,completions)
    if name==FREQUENCY and (not active or min(values)<=0):
        return unknown("load_unverified")
    if method=="cpu":
        mode=labels.get("mode")
        if mode not in ("idle","iowait","steal"):
            return unknown("unsupported_cpu_mode")
        method="rate_low" if mode=="idle" else "rate_high"
    if method.startswith("rate_"):
        values=[1000*d/(b-a) for d,a,b in zip(diffs,ts,ts[1:])]
    if name=="node_cpu_seconds_total" and any(v>1 for v in values):
        return unknown("invalid_cpu_fraction")
    if method=="ratio_high":
        counts = [p["value"] for p in support]
        if any(not math.isfinite(v) or v<0 or v>=2**53 or int(v)!=v for v in counts):
            return unknown("invalid_denominator")
        divisors = [b-a for a,b in zip(counts,counts[1:])]
        if min(divisors)<=0:
            return unknown("invalid_denominator")
        values=[n/d for n,d in zip(diffs,divisors)]
    if not all(math.isfinite(v) for v in values):
        return unknown("invalid_rate")
    if normalize:
        if (name in rules.PRESSURE or name==rules.CFS) and any(not 0<=v<=1 for v in values):
            return unknown("invalid_fraction")
        return dict(normalized=values)
    if len(values)<MIN_HISTORY+TAIL:
        return unknown("insufficient_window_reference")
    try:
        found = shift(values,method.split("_")[-1])
    except ValueError:
        return unknown("invalid_window_reference")
    if found:
        side,limit,first,last = found
        interval = int(len(diffs)==len(values))
        result=hit("window_shift_"+side,ts[first],ts[last+interval],values[last],method)
        result.update(reference_limit=limit,reference_count=MIN_HISTORY)
        return result
    return ok


def sustained_link(spec, name, points, verdict):
    """Only explicit in-service profiles qualify. Keep the original transition rule."""
    field = {"sre_sim_a3_electrical_lane_width":"width",
             "sre_sim_a3_live_port_link_speed_bytes_per_second":"speed"}.get(name)
    if not field or not spec or verdict["status"]!="not_met":
        return verdict
    limit = spec[field]
    if points[-1]["value"] >= limit:
        return verdict
    if len(points)<TAIL or not all(p["value"]<limit for p in points[-TAIL:]):
        return dict(status="unknown",reason="insufficient_rated_samples")
    return dict(status="candidate",reason="below_registered_capacity",basis="rated",
                value=points[-1]["value"],reference_limit=limit,
                start_ms=points[-TAIL]["timestamp_ms"],end_ms=points[-1]["timestamp_ms"])


def apply(plan, reports, samples, history=None):
    """Evaluate only the current slice. Site thresholds and registered baselines take priority."""
    for name, entry in reports.items():
        if name not in CHECKS or name in plan.get("baseline_metrics", ()):
            continue
        if name == rules.TX_PACKETS and rules.RETRIES in reports:
            continue
        for row in entry["resources"]:
            if "threshold" in row or "faultdiag" in row or row["status"] != "observed":
                continue
            labels = row["labels"]
            key = tuple(sorted(labels.items()))
            dependency = rules.RATIOS[name][0] if name in rules.RATIOS else None
            if name in rules.OPTICAL:
                dependency = rules.PRESENT
            support = samples.get(dependency, {}).get(key, ())
            if entry["query_status"] != "complete" or (dependency and
                    reports.get(dependency,{}).get("query_status")!="complete"):
                row["review"] = dict(status="unknown",reason="incomplete_input")
                continue
            base = row.get("rule", {})
            if base.get("status") == "unknown":
                row["review"] = dict(status="unknown",reason=base["reason"])
                continue
            identity = labels.get("node_uid"), labels.get("vdie_id")
            active = identity in plan.get("_active", ())
            if name == FREQUENCY:
                # Never interpret a switch to idle as a clock fault.
                util = samples.get(UTIL, {}).get(key, ())
                if UTIL in reports:
                    active = (reports[UTIL]["query_status"] == "complete" and
                              len(util) == len(samples[name][key]) and
                              all(a["timestamp_ms"] == b["timestamp_ms"] and 1 <= b["value"] <= 100
                                  for a,b in zip(samples[name][key], util)))
                active = active and identity not in plan.get("_excluded", ())
            completions = None
            if name==STEP_DURATION and LAST_STEP in reports:
                if reports[LAST_STEP]["query_status"]!="complete":
                    row["review"]=dict(status="unknown",reason="incomplete_step_clock")
                    continue
                completions=samples.get(LAST_STEP,{}).get(key,())
            try:
                points = samples[name][key]
                verdict = evaluate(name, points, plan["end_ms"], plan.get("max_gap_ms"),
                                   support=support, active=active, completions=completions)
                if (verdict.get("reason")=="insufficient_window_reference" and history
                        and TAIL<=len(points)<MIN_HISTORY+TAIL):
                    prior = history.get((name,key), [])[-MIN_HISTORY:]
                    if len(prior)==MIN_HISTORY:
                        # Freeze only the reference. Never emit a pre-window finding.
                        extended = evaluate(name, prior+points, plan["end_ms"], plan.get("max_gap_ms"))
                        if extended["status"]!="unknown":
                            verdict = dict(extended,reference_start_ms=prior[0]["timestamp_ms"])
                profiles = plan.get("network_inventory",{}).get("expected_electrical",{})
                spec = profiles.get(labels.get("switch_uid"),{}).get(labels.get("port"))
                row["review"] = sustained_link(spec, name, points, verdict)
            except (RuntimeError, ArithmeticError):
                row["review"] = dict(status="unknown", reason="rule_error")


def describe(name):
    spec = CHECKS[name]
    if name in DERIVED:
        return "辅助证据", spec.text
    if spec.method in ("low","high","both","ratio_high","rate_both","rate_high","cpu"):
        return "窗内变化", spec.text
    return "状态与变化", spec.text
