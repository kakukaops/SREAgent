"""Project four 256-card domains or a six-host test sample from the existing CloudMatrix-style wiring."""
import os
from dataclasses import dataclass
from functools import lru_cache

from modules.topology.src.fabric_links import link_id
from modules.topology.src.a3_wiring import fabric_inventory, SAMPLE_HOSTS, DEMO_HOSTS, PHYSICAL_HOSTS, demo_rank

# Three hosts share a Leaf. A second SuperPoD makes cross-domain RoCE meaningful.
SAMPLE = SAMPLE_HOSTS
SCALE = os.environ.get("SRE_SIM_SCALE","sample")
if SCALE not in ("sample","1024"):
    raise ValueError("SRE_SIM_SCALE must be 1024 or sample")
FULL = SCALE=="1024"
ALL = PHYSICAL_HOSTS
HOSTS = DEMO_HOSTS if FULL else SAMPLE
NODES = tuple(f"sim-node-{i:02}" for i in range(1,len(HOSTS)+1))
PLANES = range(1,8)  # inventory 1..7 is P0..P6 in the diagrams
FAULT_PLANE = 4
CHIP = 6  # zero-based L2[5] in inside.svg


@dataclass(frozen=True)
class Port:
    node: int
    role: str
    device: str
    port: str
    peer: str
    remote: str
    plane: int | None
    card: int | None

    @property
    def identity(self):
        return self.device,self.port

    @property
    def electrical(self):
        return self.role=="l1_down"

    @property
    def shared(self):
        return self.role in ("leaf_up","spine_down")


@lru_cache(maxsize=1)
def links():
    result=[]
    for link in fabric_inventory(4):
        left=link["left"]
        host=left.get("node_uid",left["device"].split("/")[0])
        if host in HOSTS or (link["segment"]=="roce_uplink" and
                             any(h.startswith(host+"-host-") for h in HOSTS)):
            result.append(link)
    return tuple(result)


@lru_cache(maxsize=1)
def ports():
    # All access ports; one electrical NPU and one optical A/Z pair per UB plane.
    # Keep shared RoCE uplinks once even though they are visible from several nodes.
    result=[]
    for link in links():
        seg=link["segment"]
        a,b=link["left"],link["right"]
        card=None
        if seg=="roce_uplink":
            i=next(j for j,h in enumerate(HOSTS) if h.startswith(a["device"]+"-host-"))
            sides=(("leaf_up",a,b),("spine_down",b,a))
        elif seg=="hccs_optical":
            if b["chip"]!=CHIP:
                continue
            i=HOSTS.index(a["device"].split("/")[0])
            sides=(("l1_up",a,b),("l2_down",b,a))
        else:
            i=HOSTS.index(a["node_uid"])
            card=int(a["device"].split("/npu-")[1])
            if seg=="hccs_electrical" and card!=0:
                continue
            sides=(("l1_down" if seg=="hccs_electrical" else "leaf_down",b,a),)
        for role,here,peer in sides:
            result.append(Port(i,role,here["device"],here["port"],peer["device"],peer["port"],link["plane"],card))
    if len({p.identity for p in result})!=len(result):
        raise ValueError("ambiguous physical port")
    return tuple(result)


@lru_cache(maxsize=1)
def access():
    return {(p.node,p.card):p for p in ports() if p.role=="leaf_down"}


def bindings():
    for (i,card),p in access().items():
        chip=dict(device=p.peer,port=p.remote,node_uid=NODES[i])
        leaf=dict(device=p.device,device_uid=p.device,port=p.port)
        link=dict(left=chip,right=leaf,segment="roce_access",source="synthetic",
                  source_ref="a3-fabric-inventory-v1",valid_from="2025-01-01T00:00:00Z")
        link["link_id"]=link_id(link)
        yield dict(node_uid=NODES[i],exporter_vdie_id=str(card),physical_npu=p.peer,
                   switch=p.device,switch_uid=p.device,port=p.port,physical_links=[link])


def detailed(i):
    return i<6 or HOSTS[i] in ("A3-03-leaf-01-host-01","A3-04-leaf-01-host-01")


def visible(p,i):
    if not p.shared:
        return p.node==i
    leaf=p.device if p.role=="leaf_up" else p.peer
    return access()[i,0].device==leaf


def hit(p,scene):
    """Fault locality is a port property; shared resources do not implicate all clients."""
    if scene=="ub-shared":
        return p.role=="l2_down" and p.node<3 and p.plane==FAULT_PLANE
    if p.node!=0:
        return False
    if scene=="electrical":
        return p.electrical and p.plane==FAULT_PLANE
    if scene=="lingqu-fault":
        return p.role=="l2_down" and p.plane==FAULT_PLANE
    if scene=="switch-fault":
        return p.role=="leaf_up" and p.port=="sim-up-a"
    if scene=="chassis":
        return p.role=="leaf_down"
    if scene in ("optics","roce-link","codes"):
        return p.role=="leaf_down" and p.card==0
    return False


def supports(p,field):
    if field.name.endswith("egress_queue_bytes"):
        return p.plane is None
    if field.scope=="电端口":
        return p.electrical
    if field.scope in ("光端口","交换光道"):
        return not p.electrical
    if field.scope=="RoCE端口":
        return p.plane is None
    return True


@lru_cache(maxsize=1)
def event_ports():
    return tuple(p for p in ports() if detailed(p.node) and ((p.role=="leaf_down" and p.card==0) or
                 (p.role in ("l1_down","l2_down") and p.plane==FAULT_PLANE)))


@lru_cache(maxsize=1)
def topology_metrics(line):
    rows=[]
    for i,node in enumerate(NODES):
        host=HOSTS[i]
        rows.append(line("host_info",1,node_uid=node,host=host,superpod=host[:5],
                         leaf=access()[i,0].device,host_nic="eth0 / VPC"))
        for p in ports():
            if not visible(p,i):
                continue
            rows.append(port_binding(line,p,i))
    return "".join(rows)


def port_binding(line,p,i):
    detail={}
    if p.role=="leaf_down":
        from modules.cluster_view.src.inventory import inventory
        dual=inventory().dual
        if p.peer in dual.dies:
            channel=dual.dies[p.peer]
            detail.update(die=str(channel["index"]),optic=channel["optic"],parameter_ip=channel["parameter_ip"])
        elif p.peer in dual.by_card:
            a,b=(dual.dies[obj] for obj in dual.by_card[p.peer])
            detail.update(optic=a["optic"],module_sn=dual.optics[a["optic"]]["serial"],
                          ip0=a["parameter_ip"],ip1=b["parameter_ip"])
    elif "/die-" in p.peer:
        detail["die"]=p.peer.rsplit("-",1)[1]
    return line("port_binding",1,node_uid=NODES[i],role=p.role,switch_uid=p.device,**detail,
                port=p.port,peer=p.peer,peer_port=p.remote,superpod=HOSTS[i][:5],
                plane=f"P{p.plane-1}" if p.plane else "RoCE",
                card=str(p.card) if p.card is not None else "shared" if p.shared else "UB")
