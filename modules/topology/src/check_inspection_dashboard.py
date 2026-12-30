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


def verify_scale(configs, source, fetch):
    from .n9e_scale import SCOPE as cluster
    from .a3_wiring import topology, devices
    from modules.simulation.src.inspection_fabric import SAMPLE
    hosts=list(dict.fromkeys(host["id"] for _,_,host,_ in devices(topology(4))))
    hosts=list(SAMPLE)+[h for h in hosts if h not in SAMPLE]
    counts=Counter()
    empty=[]
    for i,d in configs.items():
        for p in d["panels"]:
            for t in p.get("targets",[]):
                if cluster not in t["expr"] or p["datasourceValue"]!=source:
                    raise ValueError("foreign scope or data source")
                for slot in ([0,3,74,127] if i!=11 else [0]):
                    node=f"sim-node-{slot+1:02d}"
                    host=hosts[slot]
                    leaf=host.split("-host")[0]
                    port="sim-chip-1" if i==4 else f"sim-down-{(int(host[-2:])-1)*8+1:02d}"
                    switch=host+"/l1-p1" if i==4 else leaf
                    expr=t["expr"].replace("$node",node).replace("$card","0").replace("$switch",switch).replace("$port",port)
                    body=fetch("prom","/api/v1/query",dict(query=expr),10)
                    rows=body["data"]["result"]
                    key=p["id"]
                    if body.get("status")!="success" or body.get("warnings") or body.get("partial"):
                        raise ValueError("incomplete response")
                    if not rows:
                        if key=="chassis" and i==4:continue
                        if key in ("optical-in","optical-out") and (i==4 or t["legend"].startswith("对端")):
                            continue
                        if key not in ("nodes","missing","local-events","evidence","port-observations","logs"):
                            raise ValueError((key,node,"empty"))
                        empty.append(key)
                    if key.startswith("domain-"):
                        domain=int(key[-1])
                        expected={f"sim-node-{j+1:02d}" for j,h in enumerate(hosts) if h.startswith(f"A3-{domain:02d}-")}
                        if len(rows)!=32 or {r["metric"]["node_uid"] for r in rows}!=expected:
                            raise ValueError("domain membership mismatch")
                    if key=="cards" and {r["metric"]["vdie_id"] for r in rows}!=set("01234567"):
                        raise ValueError("missing cards")
                    if i!=11 and any(r["metric"].get("node_uid")!=node for r in rows):
                        raise ValueError((i,key,node,"cross-node data"))
                    if key!="chassis" and "$switch" in t["expr"] and not t["legend"].startswith("对端") and any((r["metric"]["switch_uid"],r["metric"]["port"])!=(switch,port) for r in rows):
                        raise ValueError("wrong physical port")
                    counts[i]+=1
    return dict(queries=dict(counts),empty=empty)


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
            configs={i:json.loads(v) for i,v in db.execute("select id,payload from board_payload where id in (4,6,7,11,12)")}
        if len(configs)!=5:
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
