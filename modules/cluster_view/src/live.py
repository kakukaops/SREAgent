"""Read preset positions only on the live side of the view."""
from modules.simulation.src import inspection_data as sim, inspection_fabric as fabric


def live(inv, control):
    with control.locked():
        state = control.read()
    scene = state.get("fault", "healthy")
    last = (state.get("events") or [{}])[-1]
    title = sim.SCENES[scene]
    items = []

    def mark(obj, kind, text, endpoint=None):
        items.append(dict(obj=obj, kind=kind, text=text, endpoint=endpoint))

    if scene in {"switch-fault","lingqu-fault","ub-shared","electrical","roce-link","optics","codes"}:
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
    return dict(scene=scene, title=title, running=state["running"], since=last.get("@timestamp"),
                revision=str(last.get("event_id","initial"))+"-"+str(state["running"]), items=items)
