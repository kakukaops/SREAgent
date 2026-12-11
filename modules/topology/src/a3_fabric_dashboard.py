"""Nightingale dashboards for A3 fabric ports and switches."""
from modules.observability.src.a3_metric_catalog import COUNTERS, PREFIX
from modules.topology.src.n9e_server_dashboard import panel, summary_panel, variable

ROLE_NAMES = {"l1": "灵衢 L1", "l2": "灵衢 L2", "roce": "RoCE"}
STATE_COLORS = [{"color": "#c73532", "value": 3, "type": ""},
                {"color": "#3d8b75", "value": 1, "type": ""},
                {"color": "#8dabb0", "value": None, "type": "base"}]


def common_variables():
    return [
        {"name": "prom", "label": "数据源", "type": "datasource", "hide": False, "definition": "prometheus"},
        variable("superpod", "超节点", f'label_values({PREFIX}device_state{{scenario="a3-live"}},superpod)'),
    ]


def board(name, ident, variables, panels, links=None):
    return {"name": name, "ident": ident, "tags": "SREAgent",
            "configs": {"version": "3.0.0", "var": variables, "links": links or [], "panels": panels}}


def dashboard(detail_routes=None):
    routes = detail_routes or {}
    variables = common_variables() + [variable(
        "plane", "灵衢子平面", f'label_values({PREFIX}device_state{{role="l1"}},plane)')]
    panels = []
    for index, (role, caption) in enumerate(ROLE_NAMES.items()):
        scope = f'scenario="a3-live",superpod="$superpod",role="{role}"'
        if role != "roce":
            scope += ',plane="$plane"'
        link = routes.get(role)
        if link:
            link += "&superpod=${__field.labels.superpod}&device=${__field.labels.device}"
        item = panel(f"a3-{role}-state", f"{caption} · 设备证据",
                     f'{PREFIX}device_state{{{scope}}}', "{{slot}}", 0 if index == 0 else 12,
                     0 if index < 2 else 7, width=12, height=7 if index < 2 else 4,
                     detail_url=link)
        item["options"]["thresholds"]["steps"] = STATE_COLORS
        item["description"] = "灰蓝表示仅有背景样本，绿色表示已核验，红色表示异常。"
        panels.append(item)
    return board("SREAgent A3 互联设备总览", "sreagent-a3-fabric", variables, panels)


PORT_SCOPE = 'superpod="$superpod",device="$device"'


def port_inventory(*, selected=False):
    scope = PORT_SCOPE + (',port="$port"' if selected else "")
    item = panel("a3-selected-port" if selected else "a3-port-inventory",
                 "所选端口 · 在线状态与物理对端" if selected else "资产清单 · 全端口与对端",
                 f'{PREFIX}live_port_link_up{{{scope}}}', "", 0, 4, width=24, height=4 if selected else 8)
    item.update(type="table", description="物理库存中的全部端口。1 表示在线，0 表示离线。")
    item.pop("maxPerRow")
    columns = {"port": "本端端口", "peer_device": "对端设备", "peer_port": "对端端口", "segment": "链段",
               "plane": "平面", "value": "在线"}
    item["custom"] = {"showHeader": True, "displayMode": "labelsOfSeriesToRows", "columns": list(columns),
                      "calc": "lastNotNull", "sortColumn": "port", "sortOrder": "ascend"}
    item["transformations"] = [{"id": "organize", "options": {"renameByName": columns}}]
    return item


def port_trend_query(metric, segment, divisor):
    scope = PORT_SCOPE + ',port="$port",segment=~"' + segment + '"'
    selected = f'{PREFIX}trend_{metric}{{{scope},scenario="a3-live"}}'
    if metric in COUNTERS:
        selected = f"increase({selected}[30s])"
    joined = selected
    if metric in {"port_rx_bytes_per_second", "port_tx_bytes_per_second", "port_link_up",
                  "port_link_speed_bytes_per_second", "optical_rx_power_dbm", "optical_tx_power_dbm",
                  "electrical_hilink_snr_db"}:
        joined = f'{selected} or on(superpod,device,port) {PREFIX}live_{metric}{{{scope}}}'
    return f"({joined}) / {divisor}" if divisor != 1 else joined


def trend_panel(index, title, segment, metrics, unit, divisor=1, bars=False):
    x, y = (index % 2) * 12, 11 + (index // 2) * 8
    item = panel(f"a3-trend-{index}", title, "", "", x, y, height=8)
    item.pop("maxPerRow")
    item.pop("transformations")
    item["type"] = "timeseries"
    item["version"] = "4.0.0"
    item["targets"] = [
        {"expr": port_trend_query(metric, segment, divisor), "legend": label + " {{port}}",
         "instant": False, "kind": "query", "resultType": "time_series", "refId": chr(65 + i)}
        for i, (label, metric) in enumerate(metrics)
    ]
    item["custom"] = {"version": "4.0.0", "drawStyle": "bars" if bars else "lines",
                      "lineInterpolation": "linear", "fillOpacity": 0.65 if bars else 0,
                      "lineWidth": 2, "stack": "off", "spanNulls": False}
    item["options"] = {"standardOptions": {"unit": unit, "decimals": 2},
                       "legend": {"displayMode": "list", "placement": "bottom"},
                       "tooltip": {"mode": "all", "sort": "none"}}
    return item


def switch_system_panel(y):
    fields = [("设备健康", "health"),
              ("风扇正常", "fan_ok"), ("电源正常", "psu_ok"), ("运行时长（秒）", "uptime_seconds")]
    item = panel("a3-system-status", "风扇、电源与设备状态", "", "", 0, y, width=24, height=6)
    item.update(type="table", custom={"showHeader": True, "displayMode": "labelValuesToRows",
                                     "aggrDimension": "device", "calc": "lastNotNull"})
    item.pop("maxPerRow")
    scope = 'superpod="$superpod",device="$device"'
    item["targets"] = [
        {"expr": f"{PREFIX}switch_{metric}{{{scope}}}" + (" * 100" if metric.endswith("_ratio") else ""),
         "legend": label, "instant": True, "refId": chr(65 + i)}
        for i, (label, metric) in enumerate(fields)
    ]
    item["options"] = {"standardOptions": {"decimals": 2}}
    return item


def detail_dashboard(role, overview_route=""):
    device = variable("device", "设备",
                      f'label_values({PREFIX}device_state{{superpod="$superpod",role="{role}"}},device)')
    port = variable("port", "趋势端口", f'label_values({PREFIX}live_port_link_up{{{PORT_SCOPE}}},port)')
    variables = common_variables() + [device, port]
    ports = f'{PREFIX}live_port_link_up{{{PORT_SCOPE}}}'
    sampled = f'{PREFIX}trend_crc_errors_total{{{PORT_SCOPE},scenario="a3-live"}}'
    sampled_inventory = f"{sampled} and on(port) {ports}"
    crc = port_trend_query("crc_errors_total", ".*", 1)
    count = summary_panel(
        "a3-port-count", "当前设备 · 在线状态与 CRC 采样覆盖",
        [("有在线状态的端口", f"count({ports})"),
         ("离线端口", f"sum({ports} == bool 0)"),
         ("有 CRC 采样的端口", f"count(count by (port) ({sampled_inventory})) or 0 * count({ports})"),
         ("所选端口 CRC 增量（近 30 秒）", crc)],
        0, 0, description="在线状态覆盖资产清单，动态 CRC 仅覆盖已采样端口。所选端口 CRC 空值表示近 30 秒样本不足。")
    panels = [count, port_inventory(selected=True)]
    optical = "roce_.*" if role == "roce" else "hccs_optical"
    sections = [
        ("端口吞吐（GB/s）", ".*", [("RX", "port_rx_bytes_per_second"),
                                  ("TX", "port_tx_bytes_per_second")], "none", 1e9),
        ("收发光功率（dBm）", optical, [("RX", "optical_rx_power_dbm"),
                                       ("TX", "optical_tx_power_dbm")], "none"),
        ("光链路 Media SNR（dB）", optical, [("Media SNR", "optical_media_snr_db")], "none"),
        ("光模块温度（°C）", optical, [("温度", "optical_temperature_celsius")], "celsius"),
    ]
    if role == "l1":
        sections.insert(1, ("电链路 HiLink SNR（dB）", "hccs_electrical",
                            [("HiLink SNR", "electrical_hilink_snr_db")], "none"))
    if role == "roce":
        sections.insert(1, ("出口队列占用（KiB）", "roce_.*",
                            [("队列", "egress_queue_bytes")], "none", 1024))
    trend = []
    for index, section in enumerate(sections):
        item = trend_panel(index, *section)
        if "Media SNR" in item["name"] or "温度" in item["name"] or "队列" in item["name"]:
            item["description"] = "详细时序只在采样端口提供。未采样端口保留空值。"
        trend.append(item)
    counters = [
        ("CRC、FEC 不可纠与掉线（近 30 秒新增）", ".*", [
            ("CRC", "crc_errors_total"), ("FEC 不可纠", "fec_uncorrectable_total"),
            ("掉线", "link_down_total")]),
    ]
    if role == "roce":
        counters += [
            ("拥塞反馈（近 30 秒新增）", "roce_.*",
             [("ECN", "ecn_marks_total"), ("CNP", "cnp_total"), ("PFC", "pfc_pause_total")]),
            ("重传与丢弃（近 30 秒新增）", "roce_.*",
             [("重传", "retransmits_total"), ("丢弃", "discards_total")]),
        ]
    else:
        counters.append(("FEC 已纠（近 30 秒新增）", ".*", [("FEC 已纠", "fec_corrected_total")]))
    counter_panels = [trend_panel(len(trend) + index, title, segment, metrics, "none", bars=True)
                      for index, (title, segment, metrics) in enumerate(counters)]
    # Put error and congestion evidence before traffic, optics and temperature.
    evidence = [*counter_panels, *trend]
    for index, item in enumerate(evidence):
        item["layout"].update(x=(index % 2) * 12, y=8 + (index // 2) * 8)
    panels.extend(evidence)
    tail = 8 + ((len(evidence) + 1) // 2) * 8
    panels.append(switch_system_panel(tail))
    tail += 6
    for index, (title, unit, fields) in enumerate((
        ("交换机温度（°C）", "celsius", (("温度", "temperature_celsius"),)),
        ("交换机功耗（W）", "watt", (("功耗", "power_watts"),)),
        ("交换机 CPU 与内存利用率（%）", "none", (("CPU", "cpu_utilization_ratio"),
                                               ("内存", "memory_utilization_ratio"))),
    )):
        item = trend_panel(20 + index, title, ".*", fields, unit)
        item["layout"]["y"] = tail + (index // 2) * 8
        for target, (_, metric) in zip(item["targets"], fields):
            target["expr"] = f"{PREFIX}switch_{metric}{{{PORT_SCOPE}}}" + (" * 100" if metric.endswith("_ratio") else "")
            target["legend"] = target["legend"].replace(" {{port}}", "")
        panels.append(item)
    inventory = port_inventory()
    inventory["layout"]["y"] = tail + 16
    panels.append(inventory)
    links = [{"title": "返回互联设备总览", "url": overview_route, "targetBlank": False}] if overview_route else []
    return board(f"SREAgent A3 {ROLE_NAMES[role]} 设备端口详情", f"sreagent-a3-fabric-{role}",
                 variables, panels, links)
