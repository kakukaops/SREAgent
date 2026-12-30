"""Deterministic, unit-aware counter and gauge scenarios, independent of detector thresholds."""
from itertools import accumulate
from math import sin

from modules.observability.src.npu_metric_catalog import BY_KEY

STEP = 10000
END = 1767225900000
POINTS = 30
SHAPES = {}


def sample(names, unit, normal, incident, shape="gauge"):
    for name in names.split():
        if name.startswith("@"):
            name = BY_KEY[name[1:]].official
        if name.startswith("/"):
            name = "sre_sim_a3_"+name[1:]
        if name in SHAPES:
            raise ValueError(name)
        SHAPES[name] = (unit, normal, incident, shape)


# Magnitudes are examples for testing the direction and unit, not machine specifications.
sample("@health @network_health @ecc_enabled @optical_present /live_port_link_up /switch_health /switch_fan_ok /switch_psu_ok /optical_module_present up npu_chip_info_link_status kube_pod_container_status_ready", "0/1",1,0,"bit")
sample("/optical_rx_alarm node_filesystem_readonly node_filesystem_device_error kube_node_spec_unschedulable kube_node_status_condition kube_pod_status_ready kube_pod_status_scheduled kube_pod_container_status_waiting_reason","0/1",0,1,"bit")
sample("/port_state /device_state","回放枚举",1,3,"bit")
sample("@error_code","码值",0,900001,"code")
sample("@frequency_mhz","MHz",1600,1180)
sample("@processes","进程",8,6,"bit")
sample("@core_util @cube_util @overall_util","%",84,38)
sample("@vector_util","%",38,13)
sample("@temperature","℃",62,87)
sample("@hbm_temperature","℃",54,73)
sample("@power","W",282,202)
sample("@voltage","V",.86,.77)
sample("@hbm_total_mb","MB",65536,49152,"bit")
sample("@hbm_used_mb","MB",46080,65536,"bit")
sample("@hbm_util","%",70.3125,96)
sample("@hbm_bandwidth_util","%",57,91)
sample("@hccs_rx @hccs_tx","GB/s",42,15)
sample("npu_chip_info_hccs_bandwidth_info_rx_X npu_chip_info_hccs_bandwidth_info_tx_X","GB/s",6,1.8)
sample("@optical_rx_mw @optical_tx_mw","mW",.66,.12)
sample("@optical_temp /optical_temperature_celsius","℃",42,58)
sample("@optical_vcc_mv","mV",3300,3070)
sample("@ecc_single_current @ecc_double_current @ecc_single_pages @ecc_double_pages","个",1,2,"bit")
sample("machine_card_nums","模组",4,3,"bit")
sample("machine_npu_nums machine_healthy_npu_nums","NPU",8,7,"bit")
sample("machine_unhealthy_npu_nums machine_unknown_npu_nums","NPU",0,1,"bit")
sample("npu_chip_info_bandwidth_rx npu_chip_info_bandwidth_tx","MB/s",13000,2900)
sample("npu_chip_link_speed","MB/s",50000,25000,"bit")
sample("/live_port_link_speed_bytes_per_second","B/s",50e9,25e9,"bit")
sample("/live_port_rx_bytes_per_second /live_port_tx_bytes_per_second","B/s",18e9,7e9)
sample("/live_electrical_hilink_snr_db /optical_media_snr_db /optical_lane_host_snr_db /optical_lane_media_snr_db","dB",25,14)
sample("/live_optical_rx_power_dbm /live_optical_tx_power_dbm /optical_lane_rx_power_dbm /optical_lane_tx_power_dbm sre_a3_switch_optical_rx_power_dbm","dBm",-2.5,-10.8)
sample("/switch_temperature_celsius","℃",46,69)
sample("/switch_power_watts","W",320,385)
sample("/switch_cpu_utilization_ratio /switch_memory_utilization_ratio","比例",.31,.92)
sample("/switch_uptime_seconds","秒",86400,0,"uptime")
sample("/electrical_lane_width","Lane",8,4,"bit")
sample("/optical_supply_voltage_volts","V",3.3,3.05)
sample("/optical_lane_tx_bias_amperes","A",.007,.011)
sample("/egress_queue_bytes","B",24000,1200000)
sample("sre_training_step_duration_seconds","秒/步",1.2,2.1)
sample("sre_training_phase_duration_seconds","秒",.42,.81)
sample("sre_training_phase_cpu_seconds","CPU 秒",.21,.38)
sample("sre_training_last_step_timestamp_seconds","Unix 秒",0,0,"progress")
sample("sre_training_tokens_per_second","tokens/s",32000,17500)
sample("sre_training_data_wait_seconds","秒",.013,.22)
sample("sre_training_checkpoint_seconds","秒",1.5,6.5)
sample("node_load1","负载",28,91)
sample("node_memory_MemAvailable_bytes","B",192<<30,9<<30)
sample("node_memory_MemTotal_bytes","B",512<<30,448<<30,"bit")
sample("container_memory_working_set_bytes","B",8<<30,24<<30)
sample("node_disk_io_now","个",3,31,"integer")
sample("node_filesystem_avail_bytes","B",80<<30,0,"bit")
sample("node_filesystem_files_free kubelet_volume_stats_inodes_free","inode",240000,1200,"integer")
sample("kubelet_volume_stats_available_bytes","B",256<<30,12<<30,"integer")
sample("kubelet_volume_stats_used_bytes","B",768<<30,1012<<30)
# Counter parameters are increments per 10-second interval. Never ramp total counts down.
sample("@ecc_single_total @ecc_double_total @hccs_crc_total @roce_rx_error_total @roce_tx_error_total @roce_fcs_total @sio_rx_total @sio_tx_total","新增",0,2,"event")
sample("npu_chip_link_up_num npu_chip_mac_rx_bad_pkt_num npu_chip_mac_tx_bad_pkt_num npu_chip_roce_out_of_order_num npu_chip_roce_verification_err_num npu_chip_roce_qp_status_err_num","新增",0,3,"event")
sample("npu_chip_mac_rx_bad_oct_num npu_chip_mac_tx_bad_oct_num","新增 B",0,4500,"event")
sample("node_vmstat_oom_kill container_oom_events_total kube_pod_container_status_restarts_total sre_training_skipped_steps_total","新增",0,1,"event")
sample("node_nfs_rpc_retransmissions_total node_network_receive_errs_total node_network_transmit_errs_total node_network_receive_drop_total node_network_transmit_drop_total sre_a3_switch_interface_rx_discards_total","新增",0,6,"event")
sample("/trend_crc_errors_total /trend_discards_total /trend_fec_uncorrectable_total /trend_link_down_total /trend_port_discards_total","新增",0,1,"event")
sample("@roce_tx_total @roce_rx_total /trend_port_rx_packets_total /trend_port_tx_packets_total","包/间隔",2000000,850000,"delta")
sample("npu_chip_info_hccs_statistic_info_tx_cnt_X npu_chip_info_hccs_statistic_info_rx_cnt_X","flit/间隔",8000000,2200000,"delta")
sample("@roce_retransmit_total","重传包/间隔",20,20000,"delta")
sample("@roce_cnp_rx_total @roce_cnp_tx_total @roce_ecn_total @roce_pfc_rx_total @roce_pfc_tx_total npu_chip_mac_rx_pause_num npu_chip_mac_tx_pause_num /trend_cnp_total /trend_ecn_marks_total /trend_fec_corrected_total /trend_pfc_pause_total /trend_retransmits_total","新增/间隔",3,160,"delta")
sample("node_network_receive_bytes_total node_network_transmit_bytes_total","B/间隔",12000000000,3000000000,"delta")
sample("node_disk_read_bytes_total node_disk_written_bytes_total","B/间隔",52428800,10485760,"delta")
sample("node_disk_io_time_seconds_total","秒/间隔",1,9,"delta")
sample("node_cpu_seconds_total","秒/间隔",.1,3,"delta")
sample("container_cpu_usage_seconds_total","CPU 秒/间隔",32,15,"delta")
sample("node_disk_read_time_seconds_total node_disk_write_time_seconds_total","秒/间隔",.2,5,"delta")
sample("node_pressure_cpu_waiting_seconds_total node_pressure_io_waiting_seconds_total node_pressure_memory_waiting_seconds_total","秒/间隔",.12,10,"window")
sample("container_cpu_cfs_throttled_periods_total","周期/间隔",2,100,"window")
sample("container_cpu_cfs_periods_total node_disk_reads_completed_total node_disk_writes_completed_total","次数/间隔",100,0,"window")


def series(name, trigger, target):
    unit, base, changed, mode = SHAPES[name]
    if name != target:
        trigger = False
    if mode == "progress":
        ticks = [(END-(POINTS-1-i)*STEP)//1000 for i in range(POINTS)]
        return [min(t,ticks[-10]) for t in ticks] if trigger else ticks
    if mode == "code":
        return [0,changed,0] if trigger else [0,0,0]
    if mode == "uptime":
        return [changed+(i-26)*10 if trigger and i>=26 else base+i*10 for i in range(POINTS)]
    if mode in ("delta","window","event"):
        increments = [changed if trigger and (mode=="window" or (mode=="event" and i==26)
                                              or (mode=="delta" and i>=26)) else base
                      for i in range(1,POINTS)]
        return list(accumulate(increments,initial=100))
    if mode=="bit":
        return [changed if trigger and i>=26 else base for i in range(POINTS)]
    # Deterministic sensor variation. Neither counters nor state bits use this branch.
    values = [v + abs(v)*.012*sin(i*1.7) for i in range(POINTS)
              for v in [changed if trigger and i>=26 else base]]
    return [round(x) for x in values] if mode=="integer" or unit=="B" else values


def identity_for(field, tag):
    labels = {"namespace":"training","link":"2","lane":"1","rank":"0","mode":"iowait",
              "reason":"CrashLoopBackOff","condition":"false","status":"false"}
    if field.name=="kube_node_status_condition":
        labels["condition"]="Ready"
    return {k:labels.get(k,tag) for k in field_keys(field)}


def field_keys(field):
    from ..src.inspection_catalog import SCOPES
    return SCOPES[field.scope][1].split(",")
