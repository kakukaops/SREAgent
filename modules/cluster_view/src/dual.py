"""Synthetic chip wiring under the stable card inventory. No additional ranks."""
from collections import defaultdict
from modules.topology.src.a3_wiring import endpoint
from modules.topology.src.fabric_links import link_id


class Dual:
    def __init__(self, inv, policy):
        if policy not in ("same", "paired"):
            raise ValueError("SRE_SIM_DIE_LEAF must be same or paired")
        self.dies, self.links, self.endpoints = {}, {}, {}
        self.by_card, self.by_switch = defaultdict(list), defaultdict(list)
        self.by_label = {}
        self.optics, self.by_ip = {}, {}
        host_index = {node:i for i,node in enumerate(inv.hosts,1)}
        self.policy = policy
        for card, aggregate in inv.access.items():
            node = inv.parents[card]
            leaf = inv.leaves[node]
            down = inv.links[aggregate]["right"]["port"]
            slot = int(card.rsplit("-", 1)[1])
            optic=card+"/optic"
            # Addresses are synthetic. Two /16 networks, stable across Leaf policies.
            module=self.optics[optic]=dict(id=optic,card=card,node=node,slot=slot,
                serial=f"SIM-{host_index[node]:03}-M{slot}",gbps=400,channels=[])
            for side in (0, 1):
                obj = f"{card}/die-{side}"
                switch = leaf
                if policy == "paired" and side:
                    neighbor = leaf[:-2] + f"{((int(leaf[-2:])-1)^1)+1:02}"
                    if neighbor not in inv.uplinks:
                        raise ValueError("paired Leaf absent from inventory")
                    switch = neighbor
                phy = slot * 2 + side
                ip=f"10.{200+side}.{host_index[node]}.{slot+1}"
                self.by_ip[ip]=obj
                module["channels"].append(obj)
                self.by_card[card].append(obj)
                self.by_label[node, f"d{phy}"] = obj
                info = self.dies[obj] = dict(id=obj, card=card, node=node, index=side, phy=phy,
                    leaf=switch, optic=optic, parameter_ip=ip, gbps=200, backup=f"{card}/die-{1-side}", ub={})
                info["roce"] = self.add(inv, obj, "roce_access", None,
                    endpoint(obj, "roce", optic=optic, parameter_ip=ip, logical_port=side, gbps=200),
                    endpoint(switch, f"{down}-d{side}"))
                for plane in range(1, 8):
                    l1 = inv.links[inv.electric[card,plane]]["right"]["device"]
                    info["ub"][plane] = self.add(inv, obj, "hccs_electrical", plane,
                        endpoint(obj,f"ub-{plane}"), endpoint(l1,f"sim-phy-{phy:02}"))
            a,b = self.by_card[card]
            key = self.add(inv, a, "sio", None, endpoint(a,"sio"),endpoint(b,"sio"))
            self.dies[a]["sio"] = self.dies[b]["sio"] = key
        self.peers = {}
        # Fixed communication pair for the demo only, never used to classify inspection results.
        for node,host in inv.hosts.items():
            self.peers[node] = next((h for n,h in inv.hosts.items() if inv.pods[n]!=inv.pods[node]),None)

    def add(self, inv, obj, segment, plane, left, right):
        row = dict(segment=segment,plane=plane,left=left,right=right,
                   superpod=inv.pods[self.dies[obj]["card"]])
        key = link_id(row)
        for ep in (left,right):
            pair = ep["device"],ep["port"]
            if pair in self.endpoints or pair in inv.endpoints:
                raise ValueError("duplicate Die endpoint")
            self.endpoints[pair] = key
        self.links[key] = row
        if segment!="sio":
            self.by_switch[right["device"]].append(key)
        return key

    def peer(self, obj):
        host = self.peers[self.dies[obj]["node"]]
        return host + "/" + obj.split("/",1)[1] if host else None

    def keys(self, obj):
        d = self.dies[obj]
        return [d["roce"],d["sio"],*d["ub"].values()]

    def routes(self, inv, src, dst, network, plane):
        if src not in self.dies or dst not in self.dies:
            return dict(paths=[],note="请为通信双方都选择 Die")
        a,b = self.dies[src], self.dies[dst]
        if src==dst:
            return dict(paths=[],note="同一 Die")
        if a["card"]==b["card"]:
            return dict(paths=[[inv.edge(a["sio"])]],forward=1 if a["index"]==0 else 0,
                        note="同模组 SIO 直连，不经过外部交换机")
        if network=="ub":
            if inv.logical[a["node"]]!=inv.logical[b["node"]]:
                return dict(paths=[], note="跨逻辑组，请切换到 RoCE")
            left,right = a["ub"][plane],b["ub"][plane]
            branches = inv.optical
            note = "单平面 28 GB/s · 单 Die 七平面合计上限 196 GB/s"
        else:
            left,right = a["roce"],b["roce"]
            branches = inv.uplinks
            note = "单 Die 上限 200 Gbit/s（25 GB/s）"
        x,y = (self.links[k]["right"]["device"] for k in (left,right))
        choices = [[left,right]] if x==y else [
            [left,branches[x][c],branches[y][c],right] for c in sorted(branches[x].keys() & branches[y].keys())]
        return dict(paths=[[inv.edge(k) for k in row] for row in choices],
                    note=note+" · 单向理论值，未验证实际选路")
