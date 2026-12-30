"""Shared synthetic A3 inventory. Does not import either diagnosis engine."""
from modules.topology.src.presentation import devices

SNAPSHOT = "2026-01-01T00:00:16+00:00"


def topology(hosts_per_leaf=6):
    if hosts_per_leaf not in (4,6):
        raise ValueError("expected 256 or 384 cards per domain")
    pods = []
    rank = 0
    for pod_index in range(1, 5):
        pod = {"id": f"A3-{pod_index:02}", "switches": []}
        pod["lingqu_switches"] = [
            {"id": f"{pod['id']}-lingqu-{index:02}", "path": f"lingqu/{pod['id']}/{index:02}",
             "fabric": "灵衢", "switch_ids": []}
            for index in range(1, 5)
        ]
        for switch_index in range(1, 9):
            switch = f"{pod['id']}-leaf-{switch_index:02}"
            lingqu = pod["lingqu_switches"][(switch_index - 1) // 2]
            lingqu["switch_ids"].append(switch)
            hosts = []
            for host_index in range(1, hosts_per_leaf+1):
                host = f"{switch}-host-{host_index:02}"
                devices = []
                for card in range(8):
                    devices.append({"id": f"{host}/npu-{card}", "rank": rank})
                    rank += 1
                hosts.append({"id": host, "devices": devices})
            pod["switches"].append({"id": switch, "path": f"roce/{switch}", "fabric": "RoCE",
                                    "lingqu": lingqu["id"], "hosts": hosts,
                                    "uplinks": ["sim-spine-a", "sim-spine-b"]})
        pods.append(pod)
    return {"version": "synthetic-a3-four-pods-v2" if hosts_per_leaf==6 else "synthetic-a3-4x256-v1", "source": "synthetic", "captured_at": SNAPSHOT,
            "spines": ["sim-spine-a", "sim-spine-b"], "pods": pods}


def endpoint(device, port, **attributes):
    return {"device": device, "port": port, **attributes}


def fabric_inventory(hosts_per_leaf=6):
    """Allocate logical endpoints with an explicit synthetic naming convention."""
    snapshot = topology(hosts_per_leaf)
    by_pod = {}
    for pod, roce, host, card in devices(snapshot):
        by_pod.setdefault(pod["id"], {}).setdefault(host["id"], (roce["id"], []))[1].append(card)
    for pod, hosts in by_pod.items():
        for host_index, (host, (roce, cards)) in enumerate(hosts.items(), 1):
            leaf_slot = (host_index - 1) % hosts_per_leaf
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
