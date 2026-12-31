"""Read preset positions only on the live side of the view."""
from modules.simulation.src import inspection_data as sim, inspection_fabric as fabric, targets


def live(inv, control):
    with control.locked():
        state = control.read()
    scene = state.get("fault", "healthy")
    last = (state.get("events") or [{}])[-1]
    target=state.get("target")
    focus=targets.resolve(target) if target else None
    title=targets.title(scene,target,sim.SCENES)
    items = []

    def mark(obj, kind, text, endpoint=None):
        items.append(dict(obj=obj, kind=kind, text=text, endpoint=endpoint))

    if focus:
        if scene!="healthy":
            if focus.module:
                mark(focus.module,"bad",title)
                for die,p in zip(focus.observed_dies,focus.ports,strict=True):
                    mark(inv.dual.dies[die]["roce"],"impact","共享模块不可用 · 200G 逻辑口中断",list(p.identity))
            elif focus.rail and scene=="roce-link":
                source,backup,peer,peer_backup=focus.rail
                mark(inv.dual.dies[source]["roce"],"bad","本端 RoCE 断链",list(focus.ports[0].identity))
                mark(backup,"impact","本端备用口承载两路流量")
                mark(peer,"impact","对端原口健康，通信同步迁移")
                mark(peer_backup,"impact","对端备用口承载两路流量")
            elif focus.edges:
                for key,port in zip(focus.edges,focus.affected,strict=True):
                    mark(key,"bad",title,list(port.identity))
                    if scene=="ub-shared":
                        mark(fabric.NODES[port.node],"impact","预设受影响的下联主机")
            else:
                mark(target,{"scrape":"gap","idle":"pending"}.get(scene,"bad"),title)
    elif scene in {"switch-fault","lingqu-fault","ub-shared","electrical","roce-link","optics","codes"}:
        for port in fabric.ports():
            if not fabric.hit(port,scene):
                continue
            key = inv.endpoints[port.identity]
            mark(key, "bad", title, list(port.identity))
            if scene == "ub-shared":
                mark(fabric.NODES[port.node],"impact","预设受影响的下联主机")
        if scene == "switch-fault":
            mark(fabric.NODES[0],"impact","模拟发送端 · NPU 0")
            mark(fabric.NODES[3],"impact","模拟接收端 · NPU 0")
        if scene == "codes":
            mark(fabric.NODES[0],"bad","内存 ECC 事件 · 码表验证")
    elif scene == "chassis":
        mark(inv.leaves[fabric.NODES[0]],"bad",title)
    elif scene.startswith("rank-"):
        if scene in ("rank-mild","rank-concurrent","rank-intermittent"):
            mark(inv.hosts[fabric.NODES[0]]+"/npu-0","bad",title)
            if scene=="rank-concurrent":
                mark(inv.hosts[fabric.NODES[-1]]+"/npu-7","bad",title)
        elif scene=="rank-shared-node":
            mark(fabric.NODES[0],"bad",title)
        else:
            mark(None,"gap" if scene=="rank-sparse" else "pending",title)
    elif scene in {"input","checkpoint","loss","schedule","pod"}:
        mark(None,"pending",title+" · 工作负载证据，不能归因到硬件")
    elif scene != "healthy":
        for i,node in enumerate(fabric.NODES):
            local = sim.local(scene,i)
            if local == "healthy":
                continue
            if local in {"card-slow","ecc","hbm","idle"}:
                mark(inv.hosts[node]+"/npu-0", "pending" if local=="idle" else "bad", title)
            elif local in {"visibility","scrape"}:
                mark(node,"gap",title)
            elif local == "nfs":
                mark(node,"impact",title)
            else:
                mark(node,"bad",sim.SCENES[local])
    return dict(scene=scene, title=title,target=target,
                extra_ports=[list(p.identity) for p in focus.ports] if focus else [], running=state["running"], since=last.get("@timestamp"),
                revision=str(last.get("event_id","initial"))+"-"+str(state["running"]), items=items)
