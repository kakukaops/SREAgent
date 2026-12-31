"""Run every native inspection target via Nightingale, read-only. No injection or direct backend reads."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sqlite3

from modules.cluster_inspection.src import nightingale
from modules.simulation.src.inspection_fabric import NODES, ports, visible
from .n9e_inspection_dashboard import DETAIL, IDENT, SCOPE


def verify(config, fetch):
    counts=Counter()
    empty=[]
    for panel in config["panels"]:
        key=panel["id"]
        for target in panel.get("targets",[]):
            template=target["expr"]
            if SCOPE not in template:
                raise ValueError(f"{key}: missing simulation scope")
            for node in NODES if "$node" in template else ("",):
                expr=template.replace("$node",node)
                reply=fetch("prom","/api/v1/query",{"query":expr},10)
                if reply.get("status")!="success" or reply.get("warnings") or reply.get("isPartial"):
                    raise ValueError(f"{key}: incomplete query")
                result=reply["data"]["result"]
                if not result:
                    if key not in ("logs","evidence","port-observations"):
                        raise ValueError(f"{key}: no data for {node or 'group'}")
                    empty.append(key)
                if node and any(row["metric"].get("node_uid")!=node for row in result):
                    raise ValueError(f"{key}: wrong selected node {node}")
                if node and "sre_patrol_port_binding" in template:
                    expected={(p.device,p.port) for p in ports() if visible(p,NODES.index(node))
                              and f'role="{p.role}"' in template}
                    actual={(r["metric"]["switch_uid"],r["metric"]["port"]) for r in result}
                    if not expected or actual!=expected or len(result)!=len(expected):
                        raise ValueError(f"{key}: incorrect port list on {node}")
                elif node and key in {"compute","temperature","power","ecc","npu-retry"}:
                    if {r["metric"]["vdie_id"] for r in result}!=set("01234567") or len(result)!=8:
                        raise ValueError(f"{key}: missing or repeated NPU on {node}")
                elif node and len(result)!=1:
                    raise ValueError(f"{key}: duplicate selected node")
                if key in {"load","mem","delay","clock","retry","restart","nodes"}:
                    if {r["metric"].get("node_uid") for r in result}!=set(NODES) or len(result)!=len(NODES):
                        raise ValueError(f"{key}: expected one series per representative")
                counts[key]+=1
    return dict(panels=len(config["panels"]),queries=sum(counts.values()),empty=empty)


def verify_scale(configs, source, fetch, *, warm=True):
    """Exercise all dashboard expressions, including conditional and manual windows."""
    from .n9e_scale import NAMES, SCOPE as cluster
    from modules.simulation.src.inspection_fabric import SAMPLE
    from .a3_wiring import devices, topology
    if set(configs)!=set(NAMES):
        raise ValueError("expected six A3 dashboards")
    hosts=list(dict.fromkeys([*SAMPLE,*(h["id"] for _,_,h,_ in devices(topology(4)))]))
    counts=Counter()
    empty=[]
    def query(expr):
        reply=fetch("prom","/api/v1/query",dict(query=expr),10)
        if reply.get("status")!="success" or reply.get("warnings") or reply.get("partial") or reply.get("isPartial"):
            raise ValueError("incomplete dashboard response")
        return reply["data"]["result"]
    rank_ready=bool(query('sre_sim_rank_evidence_current{cluster_id="synthetic-a3-1024"}'))
    report=bool(query("sre_patrol_saved_window_end_seconds{"+cluster+"}"))
    required={
        11:"training topology-count scene modules",
        12:"node-current cards die-jump die-clock die-network host-binding",
        7:"card-identity clock health die-frequency_mhz die-temperature die-health die-link_up die-usage optic-traffic",
        4:"endpoint width map-l1_down map-l1_up",
        6:"endpoint chassis map-leaf_down module-capacity module-traffic host-rails host-link",
        8:"rank-state rank-coverage rank-conclusion rank-heat rank-step" if rank_ready else ""}
    if report:
        required[11]+=" outcome node-outcomes quality coverage"
    if warm:
        required[11]+=" retry delay extreme"
    for bid,board in configs.items():
        needed=set(required[bid].split())
        if bid!=8:
            needed.add("sampling")
        seen=set()
        for p in board["panels"]:
            key=p["id"]
            for t in p.get("targets",[]):
                template=t["expr"]
                scrape=key=="sampling" and template=='max(up{job="a3-inspection"} == bool 0) or vector(0)'
                if (not scrape and 'cluster_id="synthetic-a3-1024"' not in template) or p["datasourceValue"]!=source:
                    raise ValueError((bid,key,"foreign scope or data source"))
                slots=(0,3,74,127) if warm and "$node" in template else (0,)
                for slot in slots:
                    node=f"sim-node-{slot+1:02d}"
                    switch=hosts[slot]+"/l1-p1" if bid==4 else hosts[slot].split("-host")[0]
                    port="sim-chip-1" if bid==4 else f"sim-down-{(int(hosts[slot][-2:])-1)*8+1:02d}"
                    expr=(template.replace("$node",node).replace("$card","0").replace("$die","0")
                          .replace("$switch",switch).replace("$port",port)
                          .replace("${scope}","all").replace("${rank}","auto"))
                    rows=query(expr)
                    counts[bid]+=1
                    if rows:
                        seen.add(key)
                    else:
                        empty.append((bid,key,t["refId"]))
                    if key.startswith("domain-"):
                        expected={f"sim-node-{j+1:02d}" for j,h in enumerate(hosts) if h.startswith(f"A3-0{key[-1]}-")}
                        if len(rows)!=32 or {r["metric"]["node_uid"] for r in rows}!=expected:
                            raise ValueError((key,"domain membership mismatch"))
                    if key=="cards" and {r["metric"]["vdie_id"] for r in rows}!=set("01234567"):
                        raise ValueError("missing cards")
                    if key in ("die-clock","die-jump","die-frequency_mhz","die-health"):
                        expected=16 if bid==12 else 2
                        if len(rows)!=expected or len({(r["metric"]["card"],r["metric"]["die"]) for r in rows})!=expected:
                            raise ValueError((key,"missing or duplicate Die"))
                    if "$node" in template and any(r["metric"].get("node_uid",node)!=node for r in rows):
                        raise ValueError((bid,key,"cross-node data"))
                    if "$switch" in template and key!="chassis" and not t["legend"].startswith("对端") and any(
                            (r["metric"].get("switch_uid"),r["metric"].get("port"))!=(switch,port) for r in rows):
                        raise ValueError((bid,key,"wrong physical port"))
        if bid==11:
            needed.update(f"domain-{n}" for n in range(1,5))
        if needed-seen:
            raise ValueError((bid,"missing core panels",sorted(needed-seen)))
    return dict(queries=dict(counts),empty=empty,report=report,rank_window=rank_ready)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database",type=Path)
    args=parser.parse_args()
    with sqlite3.connect(args.database.resolve().as_uri()+"?mode=ro",uri=True) as db:
        boards=dict(db.execute("SELECT ident,payload FROM board_payload p JOIN board b ON p.id=b.id WHERE b.ident IN (?,?)",(IDENT,DETAIL)))
        ids=dict(db.execute("SELECT identifier,id FROM datasource"))
    prom=ids["sre-demo-prometheus"]
    os.environ.setdefault("SRE_INSPECTION_QUERY_URL","http://127.0.0.1:17086")
    fetch=nightingale.reader(dict(nightingale=dict(prom=prom,es=ids["sre-demo-elasticsearch"])))
    if "synthetic-a3-1024" in boards[IDENT]:
        with sqlite3.connect(args.database.resolve().as_uri()+"?mode=ro",uri=True) as db:
            configs={i:json.loads(v) for i,v in db.execute("select id,payload from board_payload where id in (4,6,7,8,11,12)")}
        if len(configs)!=6:
            raise ValueError("missing operational board")
        print(json.dumps(verify_scale(configs,prom,fetch)))
        return
    for ident in (IDENT,DETAIL):
        data=json.loads(boards[ident])
        if any(p["datasourceValue"]!=prom for p in data["panels"] if p.get("targets")):
            raise ValueError("wrong dashboard datasource")
        if [v["name"] for v in data["var"]] != (["node"] if ident==DETAIL else []):
            raise ValueError("unexpected dashboard selectors")
        for panel in data["panels"]:
            if panel["type"]=="stat" and panel["custom"].get("colorMode")!="value":
                raise ValueError("missing numeric text color mode")
            if any(("$node" in t["expr"])!=(ident==DETAIL) for t in panel.get("targets",[])):
                raise ValueError("mixed dashboard scope")
        print(json.dumps(dict(ident=ident,**verify(data,fetch))))


if __name__=="__main__":
    main()
