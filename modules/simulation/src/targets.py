"""Validated opt-in demo placements. Never used by the inspection algorithms."""
from dataclasses import dataclass
from functools import lru_cache
from . import inspection_fabric as f

TITLES = {"electrical":"L1 电口降宽","lingqu-fault":"L2 下联收光衰减",
          "ub-shared":"同一 L2 芯片三口收光衰减","switch-fault":"Leaf 出口队列拥塞",
          "chassis":"交换机供电与散热异常","roce-link":"RoCE 接入断链","optics":"光模块退化"}
LINK_SCENES = {"hccs_electrical":("electrical",),"hccs_optical":("lingqu-fault",),
               "roce_access":("roce-link","optics"),"roce_uplink":("switch-fault",)}
NODE_SCENES = ("cpu","memory","disk","full","scrape")
CARD_SCENES = ("card-slow","ecc","hbm","idle")
EXTRA = {"module-down":"400G 光模块离位 · 两口中断，无法同卡借轨",
         "sio-crc":"SIO 单向 CRC · Die 0 发往 Die 1",
         "fiber-loss":"正向光纤衰减 · 交换侧收光低",
         "rx-low":"反向收光低 · 服务器接收端"}
SEP = "@"


@dataclass(frozen=True)
class Focus:
    obj: str
    scenes: tuple
    nodes: tuple = ()
    card: int | None = None
    ports: tuple = ()
    edges: tuple = ()
    chassis: str | None = None
    die: str | None = None
    rail: tuple = ()
    module: str | None = None

    @property
    def observed_dies(self):
        if not self.die:
            return ()
        if self.module or "sio-crc" in self.scenes:
            return (self.die, self.die[:-1]+"1")
        if self.rail:
            return self.rail
        if self.ports and self.ports[0].role=="leaf_down":
            return self.die,self.die[:-1]+str(1-int(self.die[-1]))
        return (self.die,)

    @property
    def label(self):
        return "d"+str(self.card*2+int(self.die[-1])) if self.die else str(self.card)

    @property
    def affected(self):
        return tuple(p for p in self.ports if p.role in ("l1_down","l2_down","leaf_up","leaf_down"))


def token(scene, obj):
    return scene+SEP+obj if obj and scene!="healthy" else scene


def title(scene, obj, scenes):
    if scene=="optics" and obj and "/die-" in obj:
        return "单通道发光弱"
    if scene.startswith("rank-"):
        from .live_rank_replay import SCENARIOS
        return SCENARIOS[scene]
    if scene in EXTRA:
        return EXTRA[scene]
    if obj and scene=="roce-link" and obj.endswith(("/die-0","/die-1")):
        return "RoCE 断链与双端借轨（假定具备重执行条件）"
    return TITLES.get(scene,scenes[scene]) if obj else scenes[scene]


def ports_for(edge):
    a,b=edge["left"],edge["right"]
    kind=edge["segment"]
    if kind=="roce_uplink":
        # Shared traffic cannot be pinned to any particular sender or receiver.
        index=next(i for i,h in enumerate(f.HOSTS) if h.startswith(a["device"]+"-host-"))
        return (f.Port(index,"leaf_up",a["device"],a["port"],b["device"],b["port"],None,None),
                f.Port(index,"spine_down",b["device"],b["port"],a["device"],a["port"],None,None))
    host=a["device"].split("/")[0]
    index=f.HOSTS.index(host)
    if kind=="hccs_optical":
        return (f.Port(index,"l1_up",a["device"],a["port"],b["device"],b["port"],edge["plane"],None),
                f.Port(index,"l2_down",b["device"],b["port"],a["device"],a["port"],edge["plane"],None))
    card=int(a["device"].split("/npu-")[1])
    return (f.Port(index,"l1_down" if kind=="hccs_electrical" else "leaf_down",
                   b["device"],b["port"],a["device"],a["port"],edge["plane"],card),)


@lru_cache(maxsize=256)
def resolve(obj):
    from modules.cluster_view.src.inventory import inventory
    inv=inventory()
    dual=inv.dual
    if obj in dual.optics:
        a,b=dual.optics[obj]["channels"]
        edges=tuple(dual.dies[x]["roce"] for x in (a,b))
        left,right=map(resolve,edges)
        return Focus(obj,("module-down",),left.nodes,left.card,left.ports+right.ports,
                     die=a,module=obj)
    die=obj if obj in dual.dies else None
    if obj in dual.links:
        edge=dual.links[obj]
        if edge["segment"]=="sio":
            source=edge["left"]["device"]
            d=dual.dies[source]
            return Focus(obj,("sio-crc",),(f.NODES.index(d["node"]),),d["phy"]//2,die=source)
        die=edge["left"]["device"]
    if die:
        d=dual.dies[die]
        i=f.NODES.index(d["node"])
        card=d["phy"]//2
        key=d["roce"] if die==obj else obj
        link=dual.links[key]
        a,b=link["left"],link["right"]
        role="leaf_down" if link["segment"]=="roce_access" else "l1_down"
        port=f.Port(i,role,b["device"],b["port"],die,a["port"],link["plane"],card)
        rail=()
        scenes=LINK_SCENES[link["segment"]]
        if role=="leaf_down":
            scenes+=("fiber-loss","rx-low")
        if die==obj:
            scenes=CARD_SCENES+("optics",)
            peer=dual.peer(die)
            if peer:
                scenes+=("roce-link",)
                rail=(die,d["backup"],peer,dual.dies[peer]["backup"])
        return Focus(obj,scenes,(i,),card,(port,),() if die==obj else (key,),die=die,rail=rail)
    if obj in inv.hosts:
        return Focus(obj,NODE_SCENES,(f.NODES.index(obj),))
    if obj in inv.access:
        return Focus(obj,CARD_SCENES,(f.NODES.index(inv.parents[obj]),),int(obj.split("/npu-")[1]))
    if obj in inv.uplinks or obj in inv.overview["spines"]:
        return Focus(obj,("chassis",),chassis=obj)
    if obj in inv.chips:
        keys=tuple(sorted(inv.by_device[obj])[:3])
        if len(keys)!=3:
            raise ValueError("该芯片没有三个独立下联")
        scenes=("ub-shared",)
    elif obj in inv.links:
        keys=(obj,)
        scenes=LINK_SCENES[inv.links[obj]["segment"]]
    else:
        raise ValueError("请先选择服务器、卡、Leaf、Spine、L2 芯片或具体链路")
    ports=tuple(p for k in keys for p in ports_for(inv.links[k]))
    nodes=tuple(dict.fromkeys(p.node for p in ports if not p.shared))
    return Focus(obj,scenes,nodes,ports[0].card,ports,keys)


def validate(obj,scene,version):
    from modules.cluster_view.src.inventory import inventory
    if version!=inventory().version:
        raise ValueError("拓扑已变更，请刷新后重新选择")
    if not isinstance(obj,str) or len(obj)>256 or not obj:
        raise ValueError("无效模拟对象")
    focus=resolve(obj)
    if scene!="healthy" and scene not in focus.scenes:
        raise ValueError("该模拟对象不支持此故障")
    return focus
