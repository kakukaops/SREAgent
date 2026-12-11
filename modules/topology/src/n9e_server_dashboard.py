"""Publish diagnostic host states and native Nightingale v9.3 dashboard definitions."""
import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from modules.common.json_file import save_json
from modules.topology.src.presentation import devices, project
from modules.observability.src.npu_metric_catalog import BY_KEY, PREFIX as NPU_PREFIX

HOST_METRIC = "sre_sim_training_server_state"
CARD_METRIC = "sre_sim_training_card_state"
SWITCH_METRIC = "sre_sim_training_switch_state"
THRESHOLDS = [
    {"color": "#c73532", "value": 3, "type": ""},
    {"color": "#e8ab34", "value": 2, "type": ""},
    {"color": "#efb7ab", "value": 1, "type": ""},
    {"color": "#8dabb0", "value": None, "type": "base"},
]


def status_metrics(snapshot, reports):
    host_rows, card_rows, switch_rows = [], [], []
    for run, report in sorted(reports.items()):
        identity = report["identity"]
        if identity["run_id"] != run or report["source"] != "synthetic":
            raise ValueError("demo dashboard only accepts synthetic reports for the named run")
        projection = project(snapshot, report)
        suspect = set(projection["candidate_ranks"])
        affected = set(projection["affected_ranks"])
        exposed = set(projection["exposed_ranks"])
        candidates = set(projection["candidate_switches"])
        scope = {"cluster_id": identity["cluster_id"], "namespace": identity["namespace"],
                 "run_id": run, "attempt_id": identity["attempt_id"], "source": "synthetic"}
        for pod in snapshot["pods"]:
            for fabric, entries, prefix in (("roce", pod["switches"], "R"),
                                            ("lingqu", pod["lingqu_switches"], "L")):
                for switch in entries:
                    slot = switch["id"].rsplit("-", 1)[-1]
                    tags = dict(scope, superpod=pod["id"], fabric=fabric, switch=switch["id"],
                                switch_slot=f"{pod['id']}/{prefix}{slot}")
                    switch_rows.append((tags, 3 if switch["id"] in candidates else 0))
        hosts = {}
        for pod, switch, host, card in devices(snapshot):
            labels = {"cluster_id": identity["cluster_id"], "namespace": identity["namespace"],
                      "run_id": run, "attempt_id": identity["attempt_id"], "source": "synthetic",
                      "superpod": pod["id"], "node": host["id"], "roce_switch": switch["id"],
                      "lingqu_switch": switch["lingqu"]}
            rank = card["rank"]
            severity = 3 if rank in suspect else 2 if rank in affected else 1 if rank in exposed else 0
            card_rows.append((dict(labels, device=card["id"], rank=str(rank)), severity))
            _, highest = hosts.get(host["id"], (labels, 0))
            hosts[host["id"]] = (labels, max(highest, severity))
        for labels, state in hosts.values():
            leaf = labels["roce_switch"].rsplit("-", 1)[-1]
            slot = labels["node"].rsplit("-", 1)[-1]
            host_rows.append((dict(labels, server_slot=f"L{leaf}/S{slot}"), state))
    sections = []
    for name, rows in ((HOST_METRIC, host_rows), (CARD_METRIC, card_rows), (SWITCH_METRIC, switch_rows)):
        sections.append(f"# TYPE {name} gauge")
        for tags, state in rows:
            labels = ",".join(f"{key}={json.dumps(value)}" for key, value in tags.items())
            sections.append(f"{name}{{{labels}}} {state}")
    return "\n".join(sections) + "\n"


def variable(name, label, definition):
    return {"name": name, "label": label, "type": "query", "hide": False, "multi": False,
            "allOption": False, "datasource": {"cate": "prometheus", "value": "${prom}"},
            "definition": definition}


def panel(panel_id, name, query, legend, x, y, width=12, detail_url=None, height=9):
    custom = {"textMode": "name", "calc": "lastNotNull", "valueField": "Value",
              "colorRange": ["thresholds"]}
    if detail_url:
        custom["detailUrl"] = detail_url
    return {"type": "hexbin", "id": panel_id, "name": name,
            "layout": {"h": height, "i": panel_id, "w": width, "x": x, "y": y, "isResizable": True},
            "version": "3.1.0", "datasourceCate": "prometheus", "datasourceValue": "${prom}",
            "targets": [{"expr": query, "instant": True, "legend": legend, "refId": "A"}],
            "transformations": [{"id": "organize", "options": {}}],
            "maxPerRow": 8, "custom": custom,
            "options": {"thresholds": {"steps": THRESHOLDS}, "standardOptions": {"decimals": 0}}}


def drilldown_link(route, labels):
    if not route:
        return ""
    parts = urlsplit(route)
    if parts.scheme or parts.netloc or not parts.path.startswith("/") or parts.path.startswith("//"):
        raise ValueError("detail route must be a local Nightingale path")
    fields = [urlencode(parse_qsl(parts.query))] if parts.query else []
    fields.extend(label + "=${__field.labels." + label + "}" for label in labels)
    return urlunsplit(("", "", parts.path, "&".join(fields), parts.fragment))


def evidence_table(panel_id, title, query, captions, sort_column, y, height, description):
    item = panel(panel_id, title, query, "", 0, y, width=24, height=height)
    item.pop("maxPerRow")
    item.update(type="table", description=description)
    item["custom"] = {"showHeader": True, "displayMode": "labelsOfSeriesToRows",
                      "columns": list(captions), "calc": "lastNotNull",
                      "sortColumn": sort_column, "sortOrder": "ascend", "nowrap": False}
    item["transformations"] = [{"id": "organize", "options": {"renameByName": captions}}]
    item["options"] = {"standardOptions": {"decimals": 1}}
    return item


def summary_panel(panel_id, title, signals, x, y, *, width=24, height=4, description=""):
    item = panel(panel_id, title, "", "", x, y, width=width, height=height)
    item.pop("maxPerRow")
    item.pop("transformations")
    item.update(type="stat", version="4.0.0", description=description,
                custom={"version": "4.0.0", "calc": "lastNotNull", "textMode": "valueAndName"})
    item["targets"] = [{"expr": query, "legend": label, "instant": True, "refId": chr(65 + index)}
                       for index, (label, query) in enumerate(signals)]
    item["options"] = {"standardOptions": {"unit": "none", "decimals": 0}}
    return item


def resource_counts(selector, singular):
    return [(f"已采集{singular}", f"count({selector})"),
            (f"候选{singular}", f"sum({selector} == bool 3)"),
            (f"受影响{singular}", f"sum({selector} == bool 2)")]


def verification_panels(y):
    steps = panel("replay-steps", "实时训练 Step 耗时（ms）",
                  'sre_sim_a3_live_step_duration_seconds{run_id="a3-live"} * 1000',
                  "Step 耗时", 0, y, width=24, height=7)
    steps.update(type="timeseries", version="4.0.0",
                 custom={"version": "4.0.0", "drawStyle": "lines", "lineWidth": 2, "spanNulls": False})
    steps["targets"][0].update(instant=False, kind="query", resultType="time_series")
    steps.pop("transformations")
    steps.pop("maxPerRow")
    events = evidence_table(
        "replay-events", "故障注入与恢复事件",
        'sre_sim_a3_live_event_info{run_id="a3-live"}',
        {"event_time": "事件时间", "severity": "级别", "message": "事件"}, "event_time", y + 7, 7,
        "按实际注入时间记录的模拟事件，同时投递到回放 Elasticsearch。",
    )
    events["custom"]["sortOrder"] = "descend"
    return [steps, events]


def definitions(detail_route="", card_route="", include_verification=False, rank_route=""):
    source = {"name": "prom", "label": "数据源", "type": "datasource",
              "hide": False, "definition": "prometheus"}
    node = variable("node", "服务器", f'label_values({HOST_METRIC}{{run_id="a3-live"}},node)')
    link = drilldown_link(detail_route, ("node",))
    card_link = drilldown_link(card_route, ("node", "device"))
    switch_panels = [
        panel("switch-roce", "RoCE 交换机 · 候选故障域",
              f'{SWITCH_METRIC}{{run_id="a3-live",fabric="roce"}}', "{{switch_slot}}", 0, 0, height=6),
        panel("switch-lingqu", "灵衢交换机 · 候选故障域",
              f'{SWITCH_METRIC}{{run_id="a3-live",fabric="lingqu"}}', "{{switch_slot}}", 12, 0, height=6),
    ]
    overview = {
        "name": "SREAgent 服务器故障全景", "ident": "sreagent-server-fleet", "tags": "SREAgent",
        "configs": {"version": "3.0.0", "var": [source], "links": [],
                    "panels": switch_panels + [panel(f"server-pod-{index}", f"超节点 A3-{index:02d}",
                                     f'{HOST_METRIC}{{run_id="a3-live",superpod="A3-{index:02d}"}}',
                                     "{{server_slot}}", ((index - 1) % 2) * 12, 6 + ((index - 1) // 2) * 9,
                                     detail_url=link) for index in range(1, 5)]},
    }
    if include_verification:
        host = f'{HOST_METRIC}{{run_id="a3-live"}}'
        switch = f'{SWITCH_METRIC}{{run_id="a3-live"}}'
        headline = summary_panel(
            "fleet-conclusion", "当前排查范围 · 服务器与候选故障域",
            [*resource_counts(host, "服务器"), ("候选交换机", f"sum({switch} == bool 3)")],
            0, 0, description="设备状态来自现有诊断映射。未标记候选不代表设备已核验健康。")
        # The role-specific device maps carry port-detail links. Keep the coarse
        # switch maps only in the standalone overview without these drilldowns.
        for item in overview["configs"]["panels"]:
            item["layout"]["y"] += 22
        candidate_switches = evidence_table(
            "fleet-switch-candidates", "候选交换机 · 诊断映射", f"{switch} == 3",
            {"fabric": "网络类型", "switch": "交换机", "superpod": "超节点"}, "switch", 4, 4,
            "只有现有诊断标记的候选才出现。未命中时仍可按设备进入端口证据。")
        overview["configs"]["panels"] = [headline, candidate_switches, *verification_panels(8),
                                         *overview["configs"]["panels"]]
    if rank_route:
        overview["configs"]["links"].append({"title": "查看慢 Step 拖尾筛查", "url": rank_route,
                                              "targetBlank": False})
    detail = {
        "name": "SREAgent 服务器 NPU 详情", "ident": "sreagent-server-detail", "tags": "SREAgent",
        "configs": {"version": "3.0.0", "var": [source, node], "links": [],
                    "panels": [
                        panel("server-cards", "8 张 NPU 的诊断状态",
                              f'{CARD_METRIC}{{run_id="a3-live",node="$node"}}', "rank {{rank}}", 0, 0, 24, detail_url=card_link),
                    ]},
    }
    if include_verification:
        cards = f'{CARD_METRIC}{{run_id="a3-live",node="$node"}}'
        detail["configs"]["panels"][0]["layout"]["y"] = 4
        detail["configs"]["panels"].insert(0, summary_panel(
            "server-conclusion", "当前服务器 · NPU 候选与影响范围",
            resource_counts(cards, " NPU"), 0, 0,
            description="按图中的 rank 下钻到单卡。没有候选时，仍可核对训练拖尾证据。"))
        if rank_route:
            detail["configs"]["links"].append({"title": "查看慢 Step 拖尾筛查", "url": rank_route,
                                                "targetBlank": False})
    return overview, detail



CARD_SECTIONS = (
    ("芯片与网络健康", (
        ("芯片健康", "stat", "health"),
        ("网络健康", "stat", "network_health"),
        ("HBM ECC 启用", "stat", "ecc_enabled"),
        ("占用进程数", "stat", "processes"),
        ("演示故障码", "stat", "error_code"),
    )),
    ("计算与运行环境", (
        ("AI Core 频率（MHz）", "lines", "frequency_mhz"),
        ("计算利用率（%）", "lines", "core_util", "cube_util", "vector_util", "overall_util"),
        ("芯片温度（°C）", "lines", "temperature"),
        ("芯片功耗（W）", "lines", "power"),
        ("芯片电压（V）", "lines", "voltage"),
    )),
    ("HBM 显存与 ECC", (
        ("HBM 容量（MB）", "lines", "hbm_used_mb", "hbm_total_mb"),
        ("HBM 利用率（%）", "lines", "hbm_util", "hbm_bandwidth_util"),
        ("HBM 温度（°C）", "lines", "hbm_temperature"),
        ("HBM ECC 当前错误计数", "lines", "ecc_single_current", "ecc_double_current"),
        ("HBM ECC 近 30 秒新增", "bars", "ecc_single_total", "ecc_double_total"),
        ("HBM 隔离页数", "lines", "ecc_single_pages", "ecc_double_pages"),
    )),
    ("HCCS 与 SIO", (
        ("HCCS 收发带宽（GB/s）", "lines", "hccs_rx", "hccs_tx"),
        ("HCCS CRC 近 30 秒新增（flit）", "bars", "hccs_crc_total"),
        ("SIO CRC 近 30 秒新增", "bars", "sio_rx_total", "sio_tx_total"),
    )),
    ("RoCE 与光模块", (
        ("RoCE 收发速率（包/s）", "rate", "roce_rx_total", "roce_tx_total"),
        ("RoCE 错误与重传近 30 秒新增", "bars", "roce_rx_error_total", "roce_tx_error_total",
         "roce_retransmit_total", "roce_fcs_total"),
        ("RoCE ECN 与 CNP 近 30 秒新增", "bars", "roce_ecn_total", "roce_cnp_rx_total", "roce_cnp_tx_total"),
        ("RoCE PFC 近 30 秒新增", "bars", "roce_pfc_rx_total", "roce_pfc_tx_total"),
        ("光模块在位", "stat", "optical_present"),
        ("光功率（mW）", "lines", "optical_rx_mw", "optical_tx_mw"),
        ("光模块温度（°C）", "lines", "optical_temp"),
        ("光模块电压（mV）", "lines", "optical_vcc_mv"),
    )),
)


def npu_query(metric, mode):
    device_scope = 'node="$node",device="$device"'
    trend = f'{NPU_PREFIX}trend_{metric}{{{device_scope},run_id="a3-live"}}'
    baseline = f'{NPU_PREFIX}{metric}{{{device_scope}}}'
    if metric == "error_code":
        return trend
    if mode == "rate":
        return f"rate({trend}[30s])"
    if mode == "bars":
        trend = f"increase({trend}[30s])"
        baseline = f"(0 * {baseline})"
    return f"{trend} or on(node,device) {baseline}"


def card_dashboard(server_route=""):
    _, server = definitions()
    variables = server["configs"]["var"] + [
        variable("device", "NPU", f'label_values({CARD_METRIC}{{run_id="a3-live",node="$node"}},device)'),
    ]
    scope = 'run_id="a3-live",node="$node",device="$device"'
    panels = [panel("card-state", "单卡诊断状态", f'{CARD_METRIC}{{{scope}}}', "rank {{rank}}", 0, 0, 24, height=4)]
    y = 4
    # Put directly diagnostic signals before general inventory and secondary telemetry.
    health = CARD_SECTIONS[0][1]
    compute = CARD_SECTIONS[1][1]
    memory = CARD_SECTIONS[2][1]
    sections = [
        ("当前健康与计算证据", (*health[:2], health[-1], *compute[:3])),
        ("计算与运行环境", (*compute[3:], health[3])),
        (CARD_SECTIONS[2][0], (health[2], *memory)),
        *CARD_SECTIONS[3:],
    ]
    for section_index, (section, charts) in enumerate(sections):
        row_id = f"npu-section-{section_index}"
        panels.append({"type": "text", "version": "4.0.0", "id": row_id, "name": "",
                       "custom": {"version": "4.0.0", "content": f"### {section}", "justifyContent": "left"},
                       "layout": {"i": row_id, "x": 0, "y": y, "h": 2, "w": 24}})
        y += 2
        for index, (title, mode, *keys) in enumerate(charts):
            if section_index == 0 and mode == "stat":
                x, top, width, height = index * 8, y, 8, 3
            elif section_index == 0:
                trend_index = index - 3
                x, top, width, height = (trend_index % 2) * 12, y + 3 + (trend_index // 2) * 8, 12, 8
            else:
                x, top, width, height = (index % 2) * 12, y + (index // 2) * 8, 12, 8
            item = panel(f"card-{keys[0]}", title, "", "", x, top, width=width, height=height)
            item.pop("maxPerRow")
            item.pop("transformations")
            item.update(type="stat" if mode == "stat" else "timeseries", version="4.0.0")
            if keys[0] == "roce_rx_total":
                item["description"] = "仅动态回放采样卡提供收发包速率。"
            if keys[0] == "error_code":
                item["description"] = "演示码用于验证展示流程，现场请按设备故障码文档解释。"
            item["targets"] = [
                {"expr": npu_query(key, mode), "legend": BY_KEY[key].label, "refId": chr(65 + i),
                 "instant": mode == "stat", "kind": "query", "resultType": "time_series"}
                for i, key in enumerate(keys)
            ]
            item["options"] = {"standardOptions": {"util": "none", "decimals": 2},
                               "legend": {"displayMode": "list", "placement": "bottom"}}
            if mode == "stat":
                item["custom"] = {"version": "4.0.0", "calc": "lastNotNull", "textMode": "value"}
                if keys[0] not in {"processes", "error_code"}:
                    labels = (("健康", "异常") if keys[0] in {"health", "network_health"} else
                              ("启用", "未启用") if keys[0] == "ecc_enabled" else ("在位", "不在位"))
                    item["options"]["valueMappings"] = [
                        {"type": "special", "match": {"special": value}, "result": {"text": label}}
                        for value, label in ((1, labels[0]), (0, labels[1]), (-1, "未知"))
                    ]
            else:
                item["custom"] = {"version": "4.0.0", "drawStyle": "bars" if mode == "bars" else "lines",
                                  "fillOpacity": .65 if mode == "bars" else 0, "lineWidth": 2,
                                  "stack": "off", "spanNulls": False}
            panels.append(item)
        y = max(p["layout"]["y"] + p["layout"]["h"] for p in panels)
    links = [{"title": "返回服务器详情", "url": server_route, "targetBlank": False}] if server_route else []
    return {"name": "SREAgent 单卡 NPU 详情", "ident": "sreagent-npu-detail", "tags": "SREAgent",
            "configs": {"version": "3.0.0", "var": variables, "links": links, "panels": panels}}


def write_metric(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
        file.write(text)
    temp = Path(file.name)
    try:
        temp.chmod(0o644)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("reports", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--detail-route", default="")
    parser.add_argument("--card-route", default="")
    parser.add_argument("--exposition", type=Path, help="Optional existing Prometheus exporter file")
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text())
    from modules.simulation.src.generate_training_topology import CASES

    reports = {case: json.loads((args.reports / case / "diagnosis-report.json").read_text()) for case in CASES}
    status = status_metrics(snapshot, reports)
    overview, detail = definitions(args.detail_route, args.card_route)
    save_json(args.output / "server-overview.json", overview)
    save_json(args.output / "server-detail.json", detail)
    save_json(args.output / "npu-detail.json", card_dashboard(args.detail_route))
    write_metric(args.output / "server-status.prom", status)
    if args.exposition:
        write_metric(args.exposition, status)
    print(args.output)


if __name__ == "__main__":
    main()
