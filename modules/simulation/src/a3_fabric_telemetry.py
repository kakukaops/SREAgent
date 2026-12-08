"""Simulated Atlas A3 physical inventory and paired port telemetry for replay."""
import argparse
import json
from pathlib import Path

from modules.simulation.src.a3_fabric_exporter import trend_seeds
from modules.common.json_file import save_json
from modules.simulation.src.generate_training_topology import devices, topology
from modules.observability.src.a3_metric_catalog import COUNTERS, PREFIX
from modules.topology.src.a3_fabric_dashboard import ROLE_NAMES, dashboard, detail_dashboard
from modules.topology.src.fabric_links import link_id
from modules.topology.src.n9e_server_dashboard import write_metric

SCENARIOS = ("healthy", "electrical-degrade", "lingqu-optical-degrade", "roce-congestion")



def endpoint(device, port, **attributes):
    return {"device": device, "port": port, **attributes}


def fabric_inventory():
    """Allocate logical endpoints with an explicit synthetic naming convention."""
    snapshot = topology()
    by_pod = {}
    for pod, roce, host, card in devices(snapshot):
        by_pod.setdefault(pod["id"], {}).setdefault(host["id"], (roce["id"], []))[1].append(card)
    for pod, hosts in by_pod.items():
        for host_index, (host, (roce, cards)) in enumerate(hosts.items(), 1):
            leaf_slot = (host_index - 1) % 6
            for plane in range(1, 8):
                l1 = f"{host}/l1-p{plane}"
                for index, card in enumerate(cards, 1):
                    yield {
                        "superpod": pod, "segment": "hccs_electrical", "plane": plane,
                        "left": endpoint(card["id"], f"sim-hccs-p{plane}", node_uid=host),
                        "right": endpoint(l1, f"sim-chip-{index}"),
                    }
                for chip in range(1, 17):
                    cage = (chip + 1) // 2
                    channel = "a" if chip % 2 else "b"
                    l2 = f"{pod}/l2-p{plane}-cage{cage:02}"
                    yield {
                        "superpod": pod, "segment": "hccs_optical", "plane": plane,
                        "left": endpoint(l1, f"sim-uplink-{chip:02}", cage=f"sim-p{plane}-cage{cage:02}",
                                         channel=channel),
                        "right": endpoint(l2, f"sim-down-host{host_index:02}-{channel}", chip=chip,
                                          cage=f"sim-host{host_index:02}", channel=channel),
                    }
            for offset, card in enumerate(cards, 1):
                yield {
                    "superpod": pod, "segment": "roce_access", "plane": None,
                    "left": endpoint(card["id"], "sim-roce", node_uid=host),
                    "right": endpoint(roce, f"sim-down-{leaf_slot * 8 + offset:02}"),
                }
        leaves = sorted({leaf for leaf, _ in hosts.values()})
        for index, leaf in enumerate(leaves, 1):
            for spine in ("a", "b"):
                yield {
                    "superpod": pod, "segment": "roce_uplink", "plane": None,
                    "left": endpoint(leaf, f"sim-up-{spine}"),
                    "right": endpoint(f"sim-roce-spine-{spine}", f"sim-{pod}-leaf{index:02}"),
                }


def training_links(inventory, host, leaf):
    """Select exact endpoints shared by the training replay and port metrics."""
    predicates = {
        "hccs_optical": lambda link: link["left"]["device"] == f"{host}/l1-p2" and link["right"]["chip"] == 1,
        "roce_uplink": lambda link: link["left"]["device"] == leaf and link["left"]["port"] == "sim-up-a",
    }
    return {segment: next(link for link in inventory if link["segment"] == segment and matches(link))
            for segment, matches in predicates.items()}


def replay_training_links(inventory):
    snapshot = topology()
    from modules.simulation.src.generate_training_topology import scenario
    _, evidence = scenario(snapshot, "lingqu-fault")
    rank = evidence["members"][0]
    _, leaf, host, _ = next(row for row in devices(snapshot) if row[3]["rank"] == rank)
    return training_links(inventory, host["id"], leaf["id"])


def sample_links(inventory):
    """Keep complete port mapping and a small observable set for each fault class."""
    selected = {}
    for segment in ("hccs_electrical", "hccs_optical", "roce_access", "roce_uplink"):
        rows = [link for link in inventory if link["segment"] == segment and link["superpod"] == "A3-02"]
        selected[segment] = rows[:2]
    return selected


def observations(link, degraded, phase, side):
    segment = link["segment"]
    impact = degraded and phase == "incident"
    electrical = segment == "hccs_electrical"
    roce = segment.startswith("roce_")
    local_impact = impact and side == ("left" if segment == "roce_uplink" else "right")
    values = {
        "port_link_up": 1,
        "port_link_speed_bytes_per_second": 50_000_000_000 if roce else 25_000_000_000,
        "port_rx_bytes_per_second": 19_000_000_000 if not impact else 8_000_000_000,
        "port_tx_bytes_per_second": 20_000_000_000 if not impact else 9_000_000_000,
        "port_rx_packets_total": 1_000_000 + (50_000 if impact else 100_000) * int(phase == "incident"),
        "port_tx_packets_total": 1_050_000 + (52_000 if impact else 102_000) * int(phase == "incident"),
        "port_discards_total": 10 + (16 if local_impact else 0),
        "crc_errors_total": 20 + (49 if local_impact and not roce else 0),
        "fec_corrected_total": 400 + (1250 if local_impact and not roce else 0),
        "fec_uncorrectable_total": 1 + (13 if local_impact and not roce else 0),
        "link_down_total": 2 + (1 if local_impact and not roce else 0),
    }
    if electrical:
        values["electrical_lane_width"] = 4 if local_impact else 8
        values["electrical_hilink_snr_db"] = 11 if local_impact else 27
    else:
        values.update(optical_temperature_celsius=48 if local_impact and not roce else 39,
                      optical_supply_voltage_volts=3.3,
                      optical_module_present=1,
                      optical_rx_alarm=int(local_impact and not roce),
                      optical_rx_power_dbm=-11 if local_impact and not roce else -2.5,
                      optical_tx_power_dbm=-1.8,
                      optical_media_snr_db=12 if local_impact and not roce else 24)
    if roce:
        values.update(ecn_marks_total=100 + (450 if local_impact else 0),
                      cnp_total=30 + (110 if impact else 0),
                      pfc_pause_total=5 + (72 if local_impact else 0),
                      retransmits_total=4 + (11 if impact else 0),
                      discards_total=1 + (18 if local_impact else 0),
                      egress_queue_bytes=1_200_000 if local_impact else 24_000)
    return values


def metric_rows(selected, training=None):
    trigger = {"electrical-degrade": "hccs_electrical",
               "lingqu-optical-degrade": "hccs_optical", "roce-congestion": "roce_uplink"}
    for scenario in SCENARIOS:
        for segment, links in selected.items():
            for index, link in enumerate(links):
                degraded = trigger.get(scenario) == segment and (index == 0 or link == (training or {}).get(segment))
                for side, peer in (("left", "right"), ("right", "left")):
                    local, remote = link[side], link[peer]
                    labels = {
                        "source": "synthetic", "scenario": scenario, "superpod": link["superpod"],
                        "segment": segment, "device": local["device"], "port": local["port"],
                        "peer_device": remote["device"], "peer_port": remote["port"],
                        "scope": f"{local['device']}:{local['port']}", "link_id": link_id(link),
                        "plane": str(link["plane"]) if link["plane"] is not None else "scale-out",
                    }
                    if local.get("channel"):
                        labels["channel"] = local["channel"]
                    for phase in ("baseline", "incident"):
                        for name, value in observations(link, degraded, phase, side).items():
                            yield name, dict(labels, phase=phase), value
                        if segment != "hccs_electrical":
                            # Four modeled RoCE lanes. UB samples expose grouped optical channels.
                            lane_count = 4 if segment.startswith("roce_") else 1
                            weak_rx = (scenario == "lingqu-optical-degrade" and segment == "hccs_optical"
                                       and degraded and phase == "incident" and side == "right")
                            for lane in range(lane_count):
                                tags = dict(labels, phase=phase, lane=str(lane))
                                yield "optical_lane_rx_power_dbm", tags, -11 if weak_rx else -2.5
                                yield "optical_lane_tx_power_dbm", tags, -1.8
                                yield "optical_lane_tx_bias_amperes", tags, .006
                                yield "optical_lane_host_snr_db", tags, 27
                                yield "optical_lane_media_snr_db", tags, 12 if weak_rx else 24


def switch_role(device):
    if "/l1-" in device:
        return "l1"
    if "/l2-" in device:
        return "l2"
    if device.startswith("sim-roce-spine-") or ("-leaf-" in device and "-host-" not in device):
        return "roce"
    return None


def state_rows(inventory, rows):
    inventory_devices = set()
    for link in inventory:
        plane = str(link["plane"]) if link["plane"] is not None else "scale-out"
        for endpoint_side in ("left", "right"):
            name = link[endpoint_side]["device"]
            if role := switch_role(name):
                inventory_devices.add((link["superpod"], plane, name, role))

    measurements = {}
    for metric, labels, value in rows:
        if not switch_role(labels["device"]) or "lane" in labels:
            continue
        key = tuple(labels[name] for name in ("scenario", "superpod", "plane", "device", "port"))
        measurements.setdefault(key, {}).setdefault(labels["phase"], {})[metric] = value

    device_states = {}
    for (scenario, pod, plane, device, port), data in sorted(measurements.items()):
        baseline, incident = data["baseline"], data["incident"]
        crc = incident["crc_errors_total"] - baseline["crc_errors_total"]
        fec = incident["fec_uncorrectable_total"] - baseline["fec_uncorrectable_total"]
        ecn = incident.get("ecn_marks_total", 0) - baseline.get("ecn_marks_total", 0)
        pfc = incident.get("pfc_pause_total", 0) - baseline.get("pfc_pause_total", 0)
        # A counter rise on a peer is not sufficient to label that peer the origin.
        unhealthy = (incident["port_link_up"] == 0 or crc > 0 or fec > 0
                     or ecn > 0 or pfc > 0)
        severity = 3 if unhealthy else 1
        key = scenario, pod, plane, device
        device_states[key] = max(device_states.get(key, 0), severity)
        yield "port_state", {"scenario": scenario, "superpod": pod, "plane": plane, "source": "synthetic",
                             "device": device, "port": port, "role": switch_role(device)}, severity
    for scenario in SCENARIOS:
        for pod, plane, device, role in sorted(inventory_devices):
            if role == "l1":
                label = "S" + device.split("-host-")[-1].split("/")[0] + "/" + device.split("-leaf-")[-1].split("-")[0]
            elif role == "l2":
                label = "L2-" + device.split("cage")[-1]
            else:
                label = device.rsplit("-", 1)[-1]
                label = ("Spine " if "spine" in device else "Leaf ") + label
            yield "device_state", {"scenario": scenario, "superpod": pod, "plane": plane, "source": "synthetic",
                                   "role": role, "device": device, "slot": label}, device_states.get(
                                       (scenario, pod, plane, device), 0)


def representative_rows(inventory):
    """Provide one normal simulated port per switch and relevant link segment."""
    selected = set()
    for link in inventory:
        segment = link["segment"]
        for side, peer in (("left", "right"), ("right", "left")):
            local, remote = link[side], link[peer]
            device = local["device"]
            key = (link["superpod"], device, segment)
            if key in selected or not switch_role(device):
                continue
            selected.add(key)
            tags = {"source": "synthetic", "scenario": "background", "phase": "incident",
                    "superpod": link["superpod"], "segment": segment, "device": device,
                    "port": local["port"], "peer_device": remote["device"], "peer_port": remote["port"],
                    "plane": str(link["plane"]) if link["plane"] is not None else "scale-out",
                    "scope": f"{device}:{local['port']}"}
            for metric, value in observations(link, False, "incident", side).items():
                if metric in COUNTERS:
                    yield metric.removesuffix("_total") + "_delta", tags, 0
                else:
                    yield metric, tags, value



def switch_system_rows(inventory):
    """Synthetic chassis fields, collected once per scope rather than once per port."""
    identities = {(link["superpod"], link[end]["device"]) for link in inventory for end in ("left", "right")
                  if switch_role(link[end]["device"])}
    for pod, device in sorted(identities):
        role = switch_role(device)
        tags = {"source": "synthetic", "superpod": pod, "device": device, "role": role}
        for name, value in {
            "switch_health": 1, "switch_temperature_celsius": 48 if role == "l1" else 39,
            "switch_power_watts": 90 if role == "l1" else 320,
            "switch_cpu_utilization_ratio": .18, "switch_memory_utilization_ratio": .31,
            "switch_fan_ok": 1, "switch_psu_ok": 1, "switch_uptime_seconds": 86400,
        }.items():
            yield name, tags, value


def live_port_inventory(inventory):
    for link in inventory:
        for side, peer in (("left", "right"), ("right", "left")):
            local, remote = link[side], link[peer]
            if role := switch_role(local["device"]):
                yield {"source": "synthetic", "superpod": link["superpod"], "device": local["device"],
                       "port": local["port"], "peer_device": remote["device"], "peer_port": remote["port"],
                       "link_id": link_id(link), "role": role, "segment": link["segment"],
                       "plane": str(link["plane"]) if link["plane"] is not None else "scale-out"}

def exposition(rows):
    metrics = {}
    for name, labels, value in rows:
        tagset = ",".join(f"{key}={json.dumps(item)}" for key, item in labels.items())
        metrics.setdefault(name, []).append(f"{PREFIX}{name}{{{tagset}}} {value}")
    text = []
    for name, values in sorted(metrics.items()):
        kind = "counter" if name.removeprefix("trend_") in COUNTERS else "gauge"
        text.extend([f"# TYPE {PREFIX}{name} {kind}", *values])
    return "\n".join(text) + "\n"


def generate(output):
    output.mkdir(parents=True)
    inventory = list(fabric_inventory())
    selected = sample_links(inventory)
    training = replay_training_links(inventory)
    for segment, link in training.items():
        if link not in selected[segment]:
            selected[segment].append(link)
    raw_rows = list(metric_rows(selected, training))
    representative = list(representative_rows(inventory))
    system = list(switch_system_rows(inventory))
    rows = raw_rows + list(state_rows(inventory, raw_rows)) + representative + system
    save_json(output / "a3-fabric-trends.json", trend_seeds(raw_rows, COUNTERS))
    save_json(output / "a3-live-ports.json", list(live_port_inventory(inventory)))
    with (output / "links.ndjson").open("w") as stream:
        for link in inventory:
            stream.write(json.dumps(dict(link, source="synthetic", link_id=link_id(link))) + "\n")
    write_metric(output / "a3-fabric.prom", exposition(rows))
    save_json(output / "selected-links.json", selected)
    save_json(output / "dashboard.json", dashboard())
    for role in ROLE_NAMES:
        save_json(output / f"dashboard-{role}.json", detail_dashboard(role))
    save_json(output / "manifest.json", {"source": "synthetic", "cases": list(SCENARIOS),
              "physical_labels": "simulated, not customer cable labels", "logical_links": len(inventory),
              "focused_links": sum(map(len, selected.values())),
              "representative_endpoint_rows": len(representative), "switch_system_rows": len(system), "sample_rows": len(rows)})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    generate(args.output)
    print(args.output / "manifest.json")
