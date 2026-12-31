"""Read-only local demo endpoints, served by the existing profile admin."""
from pathlib import Path
from time import time
from urllib.parse import parse_qs
import os

from modules.simulation.src import inspection_data as sim, targets
from .inventory import inventory
from .paths import paths
from .live import live
from .evidence import inspection

PREFIX = "/api/cluster-view/"
ASSETS = {"/cluster-view."+ext: mime for ext,mime in
          (("html","text/html"),("css","text/css"),("js","text/javascript"))}
ASSETS["/cluster-view.wiring.js"] = "text/javascript"


def query(resource, params, runtime, nightingale):
    inv = inventory()
    meta = dict(cluster_id=sim.CLUSTER, source="synthetic", topology_version=inv.version,
                schema_version=1, as_of_ms=int(time()*1000))
    fields = {"topology":set(), "search":{"q"}, "paths":{"src","dst","network","plane"},
              "state":{"mode"}, "detail":{"id","offset"}}
    if resource not in fields:
        raise KeyError
    if params.keys()-fields[resource]-{"version"}:
        raise ValueError
    if resource!="topology" and params.get("version")!=inv.version:
        return 409, dict(error="拓扑已变化，请刷新页面")
    if resource=="topology":
        poll = max(1,min(120,int(os.getenv("SRE_CLUSTER_VIEW_POLL_SECONDS","5"))))
        return 200, dict(meta, **inv.overview, poll=poll, nightingale=nightingale)
    if resource=="search":
        q=params["q"].strip().lower()
        if not q:
            raise ValueError
        lookup={k.lower():k for k in (*inv.hosts,*inv.by_device,*inv.dual.dies,*inv.dual.optics)}
        lookup.update(inv.dual.by_ip)
        lookup.update({m["serial"].lower():m["id"] for m in inv.dual.optics.values()})
        lookup.update({h.lower():n for h,n in inv.nodes.items()})
        if q in lookup:
            ids=[lookup[q]]
        else:
            ids=list(dict.fromkeys([v for k,v in lookup.items() if q in k]+
                 [k for k in inv.links if q in k.lower()]))
        result=dict(ids=ids[:30], total=len(ids))
    elif resource=="paths":
        result=paths(inv,params["src"],params["dst"],params["network"],int(params["plane"]))
    elif resource=="detail":
        obj=params["id"]
        offset=int(params.get("offset",0))
        if offset<0 or offset>len(inv.links):
            raise ValueError
        info=inv.locate(obj)
        if obj in inv.links or obj in inv.dual.links:
            keys=[obj]
        elif obj in inv.dual.optics:
            keys=[inv.dual.dies[x]["roce"] for x in inv.dual.optics[obj]["channels"]]
        elif obj in inv.dual.dies:
            keys=inv.dual.keys(obj)
        elif obj in inv.hosts:
            keys=[inv.access[inv.hosts[obj]+f"/npu-{i}"] for i in range(8)]
        else:
            keys=inv.by_device[obj]
        result=dict(info, obj=obj,total=len(keys),edges=[inv.edge(k) for k in keys[offset:offset+32]])
        if obj in inv.dual.by_card:
            result["dies"]=[inv.dual.dies[x] for x in inv.dual.by_card[obj]]
        if obj in inv.dual.dies:
            result["die"]=inv.dual.dies[obj]
            result["pair"]=[inv.dual.dies[x] for x in inv.dual.by_card[result["die"]["card"]]]
            result["peer"]=inv.dual.peer(obj)
        if obj in inv.dual.optics:
            result["pair"]=[inv.dual.dies[x] for x in inv.dual.optics[obj]["channels"]]
        if obj in inv.dual.links and inv.dual.links[obj]["segment"]=="roce_access":
            result["channel"]=inv.dual.dies[inv.dual.links[obj]["left"]["device"]]
            result["pair"]=[inv.dual.dies[x] for x in inv.dual.by_card[result["channel"]["card"]]]
        channels=result.get("pair") or result.get("dies")
        if channels:
            result["optic"]=inv.dual.optics[channels[0]["optic"]]
        if obj in inv.dual.by_switch:
            result["channels"]=[inv.edge(k) for k in inv.dual.by_switch[obj]]
        try:
            focus=targets.resolve(obj)
        except ValueError:
            result["scenes"]={}
        else:
            result["scenes"]={s:targets.title(s,obj,sim.SCENES) for s in focus.scenes}
        # A full Leaf has 32 access ports plus two uplinks. The sidebar stays paginated.
        if obj in inv.by_device and len(keys)>32:
            result["adjacent"]=[inv.edge(k) for k in keys]
    elif params["mode"]=="live":
        result=live(inv,runtime.control)
    elif params["mode"]=="inspection":
        identity=dict(sim.JOB, cluster_id=sim.CLUSTER, source="synthetic", topology_version=inv.version)
        result=inspection(inv,runtime.results.data,runtime.results.ok,identity)
    else:
        raise ValueError
    if "items" in result:
        seen=set()
        for item in result["items"]:
            obj=item["obj"]
            if obj:
                item.update(inv.locate(obj))
                if (obj in inv.links or obj in inv.dual.links) and obj not in seen:
                    item["edge"]=inv.edge(obj)
                    seen.add(obj)
    return 200,dict(meta,**result)


def serve(handler, requested):
    admin=handler.server.admin
    if requested.path in ASSETS:
        file=Path(__file__).parent/"ui"/requested.path[1:]
        return handler.respond(200,ASSETS[requested.path]+"; charset=utf-8",file.read_bytes())
    try:
        raw=parse_qs(requested.query,strict_parsing=True,max_num_fields=6,keep_blank_values=True)
        if any(len(v)!=1 or len(v[0])>256 for v in raw.values()):
            raise ValueError
        code,result=query(requested.path[len(PREFIX):],{k:v[0] for k,v in raw.items()},
                          admin.simulation,admin.nightingale_url)
    except KeyError:
        code,result=404,dict(error="对象或接口不存在")
    except ValueError:
        code,result=400,dict(error="参数无效")
    except OSError:
        code,result=503,dict(error="状态暂不可读")
    return handler.json_response(code,result)
