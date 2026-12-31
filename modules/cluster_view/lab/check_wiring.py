"""Read-only check of synthetic connections. Run from repo root with SRE_SIM_SCALE=1024."""
from collections import Counter
from itertools import combinations

from modules.cluster_view.src.inventory import inventory
from modules.cluster_view.src.paths import paths
from modules.simulation.src import inspection_data as sim, inspection_fabric as fabric
from modules.topology.src.a3_wiring import topology
from modules.topology.src.presentation import devices


def validate(routes, src, dst, count, plane):
    assert len(routes["paths"]) == count
    branches = set()
    for edges in routes["paths"]:
        current = src
        for i, edge in enumerate(edges):
            start, end = ("left", "right") if i < len(edges)//2 else ("right", "left")
            assert current == edge[start]["target"] and edge["plane"] == plane
            current = edge[end]["target"]
        assert current == dst
        if len(edges) == 4:
            branches.add(edges[1]["right"]["target"])
    if count > 1:
        assert len(branches) == count


def audit():
    if not fabric.FULL or not __debug__:
        raise RuntimeError("Use SRE_SIM_SCALE=1024 and enable Python assertions")
    inv = inventory()
    assert len(inv.links) == 22592 and len(inv.endpoints) == 45184
    assert Counter(inv.pods[n] for n in inv.hosts) == {f"A3-{i:02}":32 for i in range(1,5)}
    assert len(inv.access)==1024 and len(inv.optical)==896 and len(inv.chips)==448
    assert len(inv.uplinks)==32 and len(inv.overview["spines"])==2
    assert all(len(v)==2 for v in inv.uplinks.values())
    assert all(len(v)==32 for k,v in inv.by_device.items() if k in inv.chips)
    assert all(len(v)==16 for v in inv.optical.values())
    cover = Counter()
    for key in inv.links:
        edge = inv.edge(key)
        a,b=edge["left"],edge["right"]
        cover[edge["segment"],int(a["sampled"])+int(b["sampled"])]+=1
        if edge["segment"]=="hccs_optical":
            assert a["channel"]==b["channel"] and int(a["port"].split("-")[-1])==b["chip"]
            assert inv.chips[b["target"]]["index"]==b["chip"]-1
    for port in fabric.ports():
        row=inv.links[inv.endpoints[port.identity]]
        assert {(v["device"],v["port"]) for v in (row["left"],row["right"])} == {
            port.identity,(port.peer,port.remote)}
    print("Edges by segment and sampled ends",dict(cover))
    counts=Counter()
    for src,dst in combinations(inv.hosts,2):
        a,b=inv.hosts[src]+"/npu-2",inv.hosts[dst]+"/npu-7"
        same=inv.pods[src]==inv.pods[dst]
        same_leaf=inv.leaves[src]==inv.leaves[dst]
        validate(paths(inv,a,b,"roce",4),a,b,1 if same_leaf else 2,None)
        counts["same_leaf" if same_leaf else "different_leaf"]+=1
        for p in fabric.PLANES:
            validate(paths(inv,a,b,"ub",p),a,b,16 if same else 0,p)
            counts["same_domain" if same else "different_domain"]+=1
    for host in inv.nodes:
        for i,j in combinations(range(8),2):
            a,b=f"{host}/npu-{i}",f"{host}/npu-{j}"
            for p in fabric.PLANES:
                validate(paths(inv,a,b,"ub",p),a,b,1,p)
                counts["on_host"]+=1
    print("Route checks",dict(counts))
    plan=sim.registry(1800000000000)["plans"][0]
    members=plan["workload"]["segments"][0]["members"]
    for m in members:
        assert inv.hosts[m["node_uid"]]+"/npu-"+m["vdie_id"]==m["physical_npu"]
    base=topology(4)
    ref={card["rank"]:card["id"] for *_,card in devices(base)}
    actual={m["rank"]:m["physical_npu"] for m in members}
    assert set(ref)==set(actual)==set(range(1024))
    assert set(ref.values())==set(actual.values())==set(inv.access)
    diff=[i for i in sorted(ref) if ref[i]!=actual[i]]
    print("Rank assignment differences",len(diff),"including different domains",
          sum(inv.pods[ref[i]]!=inv.pods[actual[i]] for i in diff))
    assert not diff, diff[:8]
    assert base["spines"]==inv.overview["spines"]
    print("Spine identifiers",base["spines"],inv.overview["spines"])
    for pod in base["pods"]:
        assert pod["ub_planes"] == [dict(plane=p, chips=16) for p in fabric.PLANES]
    summaries = [k for name, _, k, scenes in sim.layout()
                 if name.endswith("device_state") and "ub-shared" in scenes]
    assert not summaries, summaries[:8]
    print("Multi-port scene device summaries", summaries)


if __name__=="__main__":
    audit()
