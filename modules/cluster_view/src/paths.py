"""Physical candidates only. No ECMP or inference from injected events."""


def paths(inv, src, dst, network, plane):
    if network not in ("roce", "ub") or plane not in range(1, 8):
        raise ValueError
    if src in inv.dual.dies or dst in inv.dual.dies:
        return inv.dual.routes(inv,src,dst,network,plane)
    for obj in (src, dst):
        if obj not in inv.access and obj not in inv.hosts:
            raise KeyError(obj)
    if src == dst:
        return dict(paths=[], note="起点与终点相同，无需网络路径")
    if network == "ub" and inv.pods[src] != inv.pods[dst]:
        return dict(paths=[], note="灵衢仅在同一超节点内连接，请切换到 RoCE")
    left_node,right_node=(inv.parents.get(obj,obj) for obj in (src,dst))
    if network=="ub" and inv.logical[left_node]!=inv.logical[right_node]:
        return dict(paths=[], note="同一物理域内分属不同逻辑组，当前作业跨组使用 RoCE")
    whole = src in inv.hosts or dst in inv.hosts
    if whole:
        keys = []
        for obj in (src, dst):
            cards = [f"{inv.hosts[obj]}/npu-{i}" for i in range(8)] if obj in inv.hosts else [obj]
            keys.extend(inv.access[c] if network == "roce" else inv.electric[c, plane] for c in cards)
        access = [inv.edge(k) for k in dict.fromkeys(keys)]
        if network == "roce":
            return dict(paths=[], access=access, note="已列出接入范围，请指定两张卡查看 RoCE 路径")
        # Aggregate only when all NPUs on the selected server share this plane's L1.
        def endpoint(obj):
            if obj not in inv.hosts:
                key = inv.electric[obj, plane]
                return inv.links[key]["right"]["device"], [key]
            switches = {inv.links[inv.electric[f"{inv.hosts[obj]}/npu-{i}", plane]]["right"]["device"]
                        for i in range(8)}
            if len(switches) != 1:
                raise ValueError("ambiguous host attachment")
            return switches.pop(), []

        a, prefix = endpoint(src)
        b, suffix = endpoint(dst)
        if a == b:
            return dict(paths=[], access=access, note="同机接入同一个 L1，请选择两张不同的卡查看机内路径")
        common = sorted(inv.optical[a].keys() & inv.optical[b].keys())
        choices = [prefix + [inv.optical[a][c], inv.optical[b][c]] + suffix for c in common]
        return dict(paths=[[inv.edge(k) for k in row] for row in choices],
                    access=access, start=src if prefix else a,
                    forward=len(prefix)+1,
                    note="按同平面 L1 汇总整机接入，选卡可展开电链；实际选路未知" if choices
                    else "当前平面没有共同的 L2 芯片")
    if network == "roce":
        left, right = inv.access[src], inv.access[dst]
        branches = inv.uplinks
    else:
        left, right = inv.electric[src, plane], inv.electric[dst, plane]
        branches = inv.optical
    a, b = (inv.links[k]["right"]["device"] for k in (left, right))
    if a == b:
        choices = [[left, right]]
    else:
        common = sorted(branches[a].keys() & branches[b].keys())
        choices = [[left, branches[a][c], branches[b][c], right] for c in common]
    return dict(paths=[[inv.edge(k) for k in row] for row in choices],
                note="候选布线，未验证实际选路" if choices else "没有可验证的连续路径")
