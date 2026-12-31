"""Read-only index of the demo wiring. No simulator control or inspection state."""
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
import json
import os

from modules.simulation.src import inspection_fabric as fabric
from modules.topology.src.fabric_links import link_id


class Inventory:
    def __init__(self, links, ports, nodes, hosts, logical_hosts=32):
        self.hosts = dict(zip(nodes, hosts, strict=True))
        self.nodes = {h: n for n, h in self.hosts.items()}
        if len(self.nodes) != len(nodes) or len(self.hosts) != len(nodes):
            raise ValueError("duplicate node binding")
        self.links, self.endpoints, self.access = {}, {}, {}
        self.by_device = defaultdict(list)
        self.sample = {p.identity for p in ports}
        self.pods, self.parents = {}, {}
        self.uplinks = defaultdict(dict)
        self.electric, self.optical = {}, defaultdict(dict)
        self.leaves = {}
        self.chips = {}
        self.planes = {}
        self.bundles = defaultdict(list)
        for edge in links:
            key = link_id(edge)
            a, b = edge["left"], edge["right"]
            src, dst = a["device"], b["device"]
            plane, segment = edge["plane"], edge["segment"]
            for ep in (a, b):
                pair = ep["device"], ep["port"]
                if pair in self.endpoints:
                    raise ValueError("duplicate endpoint")
                self.endpoints[pair] = key
                self.by_device[pair[0]].append(key)
            self.links[key] = edge
            pod = edge["superpod"]
            self.pods[src] = pod
            if segment != "roce_uplink":
                self.pods[dst] = pod
            if segment == "roce_access":
                host = a["node_uid"]
                node = self.nodes[host]
                self.access[src] = key
                self.parents[src] = node
                self.pods[node] = pod
                if self.leaves.setdefault(node, dst) != dst:
                    raise ValueError("ambiguous Leaf")
            elif segment == "roce_uplink":
                self.uplinks[src][dst] = key
                self.bundles[pod, dst].append(key)
            elif segment == "hccs_electrical":
                self.planes[dst] = plane
                self.electric[src, plane] = key
                self.parents[dst] = self.nodes[a["node_uid"]]
            elif segment == "hccs_optical":
                # An address for a switch chip is a view over existing ports.
                # Never change the edge ID used by reports and time series.
                chip = self.chip_id(b)
                self.chips[chip] = dict(id=chip, pod=pod, plane=plane, group=dst, index=b["chip"]-1)
                self.pods[chip] = pod
                self.planes[chip] = self.planes[dst] = plane
                self.by_device[chip].append(key)
                self.optical[src][dst, b["chip"]] = key
        if not self.sample <= self.endpoints.keys() or set(self.access) != {
                f"{h}/npu-{i}" for h in hosts for i in range(8)}:
            raise ValueError("incomplete inventory")
        # Logical group membership is a job property. Never change physical wiring.
        if logical_hosts not in (2,4,8,16,32):
            raise ValueError("logical group must span 2, 4, 8, 16 or 32 physical hosts")
        self.logical = {}
        for n,h in self.hosts.items():
            position = fabric.ALL.index(h) % 32
            self.logical[n] = f"{self.pods[n]}/group-{position//logical_hosts+1:02}"
        from .dual import Dual
        self.dual = Dual(self, os.getenv("SRE_SIM_DIE_LEAF","same"))
        identity = [self.hosts, self.links, sorted(self.sample), "shared-400g-v1", self.dual.by_ip]
        if logical_hosts != 32:
            identity.append(self.logical)
        if self.dual.policy != "same":
            identity.append(self.dual.policy)
        self.version = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:20]
        self.overview = dict(nodes=[dict(id=n, host=h, leaf=self.leaves[n], pod=self.pods[n],
                                       logical=self.logical[n],rank_start=fabric.demo_rank(h,0))
                                  for n, h in self.hosts.items()],
                             spines=sorted({s for group in self.uplinks.values() for s in group}),
                             logical_hosts=logical_hosts, chips=list(self.chips.values()),
                             uplinks={k:self.edge(k) for keys in self.bundles.values() for k in keys},
                             bundles=[dict(pod=pod, spine=spine, keys=keys)
                                      for (pod,spine),keys in self.bundles.items()],
                             dual=dict(optics=len(self.dual.optics),parameter_ips=len(self.dual.by_ip),dies=len(self.dual.dies),sio=len(self.dual.by_card),
                                       links=len(self.dual.links),policy=self.dual.policy),
                             links=len(self.links), sampled=len(self.sample))

    @staticmethod
    def chip_id(endpoint):
        return f'{endpoint["device"]}/chip-{endpoint["chip"]}'

    def edge(self, key):
        item = self.links.get(key) or self.dual.links[key]
        def side(name):
            ep = item[name]
            return dict(ep, sampled=(ep["device"], ep["port"]) in self.sample,
                        target=self.chip_id(ep) if "chip" in ep else ep["device"])
        return dict(id=key, segment=item["segment"], pod=item["superpod"], plane=item["plane"],
                    left=side("left"), right=side("right"))

    def locate(self, obj):
        if obj in self.dual.optics:
            module=self.dual.optics[obj]
            return dict(pod=self.pods[module["card"]],node=module["node"],
                        devices=[obj,*module["channels"]],plane=None)
        if obj in self.dual.links:
            edge = self.dual.links[obj]
            die = edge["left"]["device"]
            return dict(pod=edge["superpod"],node=self.dual.dies[die]["node"],
                        devices=[die,edge["right"]["device"]],plane=edge["plane"])
        if obj in self.dual.dies:
            die = self.dual.dies[obj]
            return dict(pod=self.pods[die["card"]], node=die["node"], devices=[obj],plane=None)
        if obj in self.links:
            edge = self.links[obj]
            a, b = edge["left"]["device"], edge["right"]["device"]
            return dict(pod=edge["superpod"], node=self.parents.get(a), devices=[a,b],
                        plane=edge["plane"])
        if obj not in self.by_device and obj not in self.hosts:
            raise KeyError(obj)
        return dict(pod=self.pods.get(obj), node=self.parents.get(obj, obj if obj in self.hosts else None),
                    devices=[obj], plane=self.planes.get(obj))


@lru_cache(maxsize=1)
def inventory():
    return Inventory(fabric.links(), fabric.ports(), fabric.NODES, fabric.HOSTS,
                     int(os.getenv("SRE_SIM_LOGICAL_HOSTS","32")))
