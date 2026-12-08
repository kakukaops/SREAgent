"""Metric names and types shared by the A3 port exporter and dashboards."""
PREFIX = "sre_sim_a3_"
COUNTERS = {
    "crc_errors_total", "fec_corrected_total", "fec_uncorrectable_total", "link_down_total",
    "ecn_marks_total", "cnp_total", "pfc_pause_total", "retransmits_total", "discards_total",
    "port_rx_packets_total", "port_tx_packets_total", "port_discards_total",
}
