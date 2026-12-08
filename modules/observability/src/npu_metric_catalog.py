"""Single-device Atlas A3 replay catalog mapped to MindCluster NPU Exporter metrics."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Metric:
    key: str
    official: str
    label: str
    baseline: float | None
    counter: bool = False


# All magnitudes are synthetic. The dashboard uses the official units for these samples.
METRICS = (
    Metric("health", "npu_chip_info_health_status", "芯片健康", 1),
    Metric("error_code", "npu_chip_info_error_code", "模拟故障码", None),
    Metric("network_health", "npu_chip_info_network_status", "网络健康", 1),
    Metric("ecc_enabled", "npu_chip_info_hbm_ecc_enable_flag", "HBM ECC 已启用", 1),
    Metric("processes", "npu_chip_info_process_info_num", "占用进程数", 1),
    Metric("frequency_mhz", "npu_chip_info_aicore_current_freq", "AI Core", 1600),
    Metric("core_util", "npu_chip_info_utilization", "AI Core", 82),
    Metric("cube_util", "npu_chip_info_cube_utilization", "AI Cube", 76),
    Metric("vector_util", "npu_chip_info_vector_utilization", "AI Vector", 49),
    Metric("overall_util", "npu_chip_info_overall_utilization", "整体", 84),
    Metric("temperature", "npu_chip_info_temperature", "芯片", 62),
    Metric("power", "npu_chip_info_power", "芯片", 285),
    Metric("voltage", "npu_chip_info_voltage", "芯片", .86),
    Metric("hbm_total_mb", "npu_chip_info_hbm_total_memory", "总量", 65536),
    Metric("hbm_used_mb", "npu_chip_info_hbm_used_memory", "已用", 46080),
    Metric("hbm_util", "npu_chip_info_hbm_utilization", "容量利用率", 70.3125),
    Metric("hbm_bandwidth_util", "npu_chip_info_hbm_bandwidth_utilization", "带宽利用率", 57),
    Metric("hbm_temperature", "npu_chip_info_hbm_temperature", "HBM", 57),
    Metric("ecc_single_total", "npu_chip_info_hbm_ecc_total_single_bit_error_cnt", "单比特", 0, True),
    Metric("ecc_double_total", "npu_chip_info_hbm_ecc_total_double_bit_error_cnt", "多比特", 0, True),
    Metric("ecc_single_current", "npu_chip_info_hbm_ecc_single_bit_error_cnt", "单比特", 0),
    Metric("ecc_double_current", "npu_chip_info_hbm_ecc_double_bit_error_cnt", "多比特", 0),
    Metric("ecc_single_pages", "npu_chip_info_hbm_ecc_single_bit_isolated_pages_cnt", "单比特", 0),
    Metric("ecc_double_pages", "npu_chip_info_hbm_ecc_double_bit_isolated_pages_cnt", "多比特", 0),
    Metric("hccs_rx", "npu_chip_info_hccs_bandwidth_info_total_rx", "接收", 42),
    Metric("hccs_tx", "npu_chip_info_hccs_bandwidth_info_total_tx", "发送", 44),
    Metric("hccs_crc_total", "npu_chip_info_hccs_statistic_info_crc_err_cnt_X", "模拟链路 2", 0, True),
    Metric("roce_rx_total", "npu_chip_roce_rx_all_pkt_num", "接收", 0, True),
    Metric("roce_tx_total", "npu_chip_roce_tx_all_pkt_num", "发送", 0, True),
    Metric("roce_rx_error_total", "npu_chip_roce_rx_err_pkt_num", "接收错误", 0, True),
    Metric("roce_tx_error_total", "npu_chip_roce_tx_err_pkt_num", "发送错误", 0, True),
    Metric("roce_retransmit_total", "npu_chip_roce_new_pkt_rty_num", "重传", 0, True),
    Metric("roce_cnp_rx_total", "npu_chip_roce_rx_cnp_pkt_num", "接收 CNP", 0, True),
    Metric("roce_cnp_tx_total", "npu_chip_roce_tx_cnp_pkt_num", "发送 CNP", 0, True),
    Metric("roce_pfc_rx_total", "npu_chip_mac_rx_pfc_pkt_num", "接收 PFC", 0, True),
    Metric("roce_ecn_total", "npu_chip_info_rx_ecn_num", "接收 ECN", 0, True),
    Metric("roce_fcs_total", "npu_chip_info_rx_fcs_num", "接收 FCS", 0, True),
    Metric("sio_rx_total", "npu_chip_info_sio_crc_rx_err_cnt", "接收", 0, True),
    Metric("sio_tx_total", "npu_chip_info_sio_crc_tx_err_cnt", "发送", 0, True),
    Metric("optical_present", "npu_chip_optical_state", "光模块在位", 1),
    Metric("optical_rx_mw", "npu_chip_optical_rx_power_X", "接收 Lane 0", .56),
    Metric("optical_tx_mw", "npu_chip_optical_tx_power_X", "发送 Lane 0", .66),
    Metric("optical_temp", "npu_chip_optical_temp", "光模块", 42),
    Metric("optical_vcc_mv", "npu_chip_optical_vcc", "光模块", 3300),
    Metric("roce_pfc_tx_total", "npu_chip_mac_tx_pfc_pkt_num", "发送 PFC", 0, True),
)
BY_KEY = {metric.key: metric for metric in METRICS}
PREFIX = "sre_sim_npu_a3_"
