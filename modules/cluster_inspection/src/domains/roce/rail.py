"""Cross-check a reported rail switch. Observations cannot create a topology binding."""
from collections import defaultdict
from ... import rules
from ...events import valid

TX = "npu_chip_info_bandwidth_tx"


def capture(reports, samples, raw, gap, endpoints):
    """Keep bounded changes for explicitly registered primary/backup pairs only."""
    if not gap:
        return
    for name in (TX, rules.NETWORK):
        report = reports.get(name)
        if not report or report["query_status"] != "complete":
            continue
        health = defaultdict(list)
        if name == rules.NETWORK:
            for point in raw.get(name, ()):
                health[tuple(sorted(point["labels"].items()))].append(point)
        for resource in report["resources"]:
            key = tuple(sorted(resource["labels"].items()))
            labels = resource["labels"]
            if (labels.get("node_uid"), labels.get("vdie_id")) not in endpoints or resource["status"] != "observed":
                continue
            points = (health if name == rules.NETWORK else samples.get(name, {})).get(key, ())
            if len(points)<4:
                continue
            changes = []
            for i in range(2,len(points)-1):
                part = points[i-2:i+2]
                a,b,c,d = [p["value"] for p in part]
                if min(a,b,c,d)<0 or any(not 0 < y["timestamp_ms"]-x["timestamp_ms"] <= gap
                                        for x,y in zip(part,part[1:])):
                    continue
                if name==rules.NETWORK:
                    if a==b==1 and c==d==0:
                        changes.append([part[1]["timestamp_ms"],part[2]["timestamp_ms"],"down"])
                elif min(a,b)>0 and c==d==0:
                    changes.append([part[1]["timestamp_ms"],part[2]["timestamp_ms"],"drained"])
                elif min(c,d)>max(a,b)>0:
                    changes.append([part[1]["timestamp_ms"],part[2]["timestamp_ms"],"increased"])
            if name==rules.NETWORK and all(p["value"]==1 for p in points):
                if all(0 < y["timestamp_ms"]-x["timestamp_ms"] <= gap for x,y in zip(points,points[1:])):
                    changes.append([points[0]["timestamp_ms"],points[-1]["timestamp_ms"],"healthy"])
            if changes:
                resource["rail_samples"]=changes[-16:]


def correlate(plan, membership, logs, groups, pages):
    """Annotate only the measured transition. Do not count affected peers as failed."""
    switches = [(r["target"]["uid"],r["target"]["port"],r["start_ms"])
                for r in logs if r["source"]=="network" and r["rule"]=="hccl-rail-switch"
                and r["decision"]=="signal" and r.get("count")==1 and not r.get("issue")]
    if not switches:
        return 0
    evidence = {}
    for offset,page in pages:
        for i,row in enumerate(page):
            if "rail_samples" in row:
                labels=row["labels"]
                evidence[labels["node_uid"],labels["vdie_id"],row["metric"]]=(offset+i,row["rail_samples"])
    def match(key,metric,kind,t):
        pos,changes=evidence.get((*key,metric),(None,()))
        for lo,hi,state in changes:
            if lo<=t<=hi and state==kind:
                return pos
        return None
    roles={}
    for switch,port,t in switches:
        candidates=[]
        for pair in plan["network_inventory"]["rail_pairs"]:
            a,b,c,d=map(tuple,pair)
            link=membership.allocation.links[a]["right"]
            if (link["device_uid"],link["port"])!=(switch,port):
                continue
            if any(not valid(membership.allocation.links[n,v],t) or
                   membership.resolve(dict(node_uid=n,vdie_id=v),t,t)!="allocated" for n,v in pair):
                continue
            source=match(a,rules.NETWORK,"down",t)
            flows=[match(k,TX,kind,t) for k,kind in ((a,"drained"),(b,"increased"),(c,"drained"),(d,"increased"))]
            if (source is not None and None not in flows and
                    all(match(k,rules.NETWORK,"healthy",t) is not None for k in (b,c,d))):
                candidates.append((source,flows))
        if len(candidates)==1:
            source,flows=candidates[0]
            roles[source]="source"
            roles.update({pos:"migrated" for pos in flows[1:]})
    count=0
    for group in groups:
        for event in group["evidence"]:
            if event["ref"]!="metric-checks" or event["position"] not in roles:
                continue
            role=roles[event["position"]]
            event["rail_role"]=role
            group["cross_check"]=("原口断链、切换日志与双端流量迁移吻合，核对借轨。"
                                  if role=="source" else "双端借轨流量变化，接口健康。仅列影响。")
            count+=1
            break
    return count
