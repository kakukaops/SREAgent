"""Project completed, bound report evidence. Never read simulator control here."""


def binding(inv, labels, fallback):
    switch = labels.get("switch_uid")
    if switch:
        port = labels.get("port")
        if port:
            return inv.endpoints.get((switch,port)) or inv.dual.endpoints.get((switch,port)), [switch,port]
        return (switch if switch in inv.by_device else None), None
    node = labels.get("node_uid",fallback)
    if node not in inv.hosts:
        return None, None
    if "vdie_id" in labels:
        die = inv.dual.by_label.get((node,str(labels["vdie_id"])))
        if die:
            return die,None
        card = inv.hosts[node]+"/npu-"+str(labels["vdie_id"])
        return (card if card in inv.access else None), None
    return node, None


def inspection(inv, data, ok, identity):
    if not data:
        return dict(title="尚无已发布的 150 秒报告",revision="none",items=[])
    result = dict(start=data["start_ms"],end=data["end_ms"],revision=str(data["end_ms"]),
                  title="后台手动巡检 · 150 秒" if ok else "历史快照 · 待刷新",items=[])
    if data.get("view_identity") != identity:
        result["title"]="报告身份或拓扑版本不符 · 仅可下载原报告"
        return result
    result.update(extra_ports=data.get("extra_ports",[]),coverage=data["coverage"], counts=data["by_node"],
                  gaps=data["joint"].get("gaps",{}))
    for optic in data.get("module_events",[]):
        result["items"].append(dict(obj=optic,kind="bad",text="400G 模块离位与双口掉线同窗",endpoint=None))
        for die in inv.dual.optics[optic]["channels"]:
            key=inv.dual.dies[die]["roce"]
            result["items"].append(dict(obj=key,kind="impact",text="共享光模块影响",endpoint=None))
    for fact in data["facts"]:
        for e in fact["evidence"]:
            labels=e.get("binding",{})
            fallback=fact["entity"] if fact["entity_type"]=="node_uid" else None
            obj,endpoint=binding(inv,labels,fallback)
            if e.get("module_impact"):
                # Both logical ports are shown below the single device marker.
                # Retain their individual observations in the original report.
                continue
            direct=e["decision"] in ("signal","active")
            result["items"].append(dict(obj=obj,endpoint=endpoint,kind="impact" if e.get("rail_role")=="migrated" else "bad" if direct else "pending",
                text=e["name"],ref=e["ref"]+" #"+str(e["position"]),decision=e["decision"],
                relation=fact["relation"],start=e["start_ms"],end=e["end_ms"],
                value=e.get("value",e.get("count")),entity=fact["entity"]))
    for node, counts in data["by_node"].items():
        if counts.get("gap") or counts.get("log_gap"):
            result["items"].append(dict(obj=node,kind="gap",text="未决指标 %d · 日志 %d" %
                (counts.get("gap",0),counts.get("log_gap",0))))
    return result
