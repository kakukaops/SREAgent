"""Field-side preparation. Fixed Nightingale reads, local artifacts only. Never publish."""
import argparse
import csv
from collections import Counter, defaultdict
from http.client import HTTPException
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from . import batch, fleet, history, inventory, nightingale, rules, service, site_mapping, log_scan, log_evidence
from .inspection_catalog import catalog, SCOPES

CAT = {c.name:c for c in catalog()}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def save_html(path,title,headers,rows):
    def cells(values,tag):
        return "<tr>"+"".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in values)+"</tr>"
    with path.open("x",encoding="utf-8") as f:
        f.write('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+escape(title)+'</title>')
        f.write('<style>body{max-width:1250px;margin:auto;padding:2em;font:16px/1.65 system-ui;color:#133749}table{width:100%;border-collapse:collapse}td,th{border:1px solid #bdd2da;padding:8px;text-align:left;overflow-wrap:anywhere}th{background:#d8eeed;position:sticky;top:0}tr:nth-child(even){background:#f4f8fa}</style>')
        f.write('<h1>'+escape(title)+'</h1><p>仅用于接入核对。候选名称、预检通过和空结果不能确认采集完整或设备健康。请核实单位、极性、身份及有效期。</p><table>'+cells(headers,"th"))
        for row in rows:
            f.write(cells(row,"td"))
        f.write("</table></html>")


def metadata(cfg,source,path):
    route=nightingale.binding(cfg)
    token=os.getenv("SRE_INSPECTION_N9E_TOKEN")
    check(source in route, "source not configured")
    url=f'{route["origin"]}/api/n9e/proxy/{route[source]}{path}'
    req=Request(url,headers={"X-User-Token":token} if token else {})
    with build_opener(batch.NoRedirect).open(req,timeout=10) as response:
        data=response.read(batch.MAX_BYTES+1)
        check(response.status==200 and len(data)<=batch.MAX_BYTES,"metadata query failed or exceeded 4 MiB")
        return json.loads(data,object_pairs_hook=service._unique_fields)


def discover(cfg):
    span={k:cfg[k+"_ms"]/1000 for k in ("start","end")}
    scopes=cfg.get("discovery_selector")
    if scopes:
        check(isinstance(scopes,dict) and all(site_mapping.matches(site_mapping.LABEL,k)
              and isinstance(v,str) and batch.ID.fullmatch(v) for k,v in scopes.items()),"invalid discovery labels")
        span["match[]"]="{"+",".join(f"{k}={json.dumps(v)}" for k,v in sorted(scopes.items()))+"}"
    result={"metrics":[],"es":{},"issues":[]}
    try:
        body=metadata(cfg,"prom","/api/v1/label/__name__/values?"+urlencode(span))
        check(body.get("status")=="success" and isinstance(body.get("data"),list)
              and all(isinstance(n,str) for n in body["data"]),"invalid metric metadata")
        result["metrics"]=sorted(set(body["data"]))
        if not body["data"] or any(body.get(k) for k in ("warnings","infos","partial","isPartial")):
            result["issues"].append("Prometheus 名称列表为空或不完整")
    except (OSError,HTTPException,ValueError,AttributeError,TypeError):
        result["issues"].append("Prometheus 元数据查询失败，请离线导入")
    result["labels"]={}
    for name in cfg.get("inspect_metrics",[]):
        check(site_mapping.matches(site_mapping.METRIC,name) and len(cfg["inspect_metrics"])<=16,
              "inspect_metrics accepts at most 16 concrete names")
        query=dict(span)
        query["match[]"]=name+query.get("match[]","")
        try:
            labels=metadata(cfg,"prom","/api/v1/labels?"+urlencode(query))
            check(labels.get("status")=="success" and not any(labels.get(k) for k in
                  ("warnings","infos","isPartial","partial")) and isinstance(labels.get("data"),list)
                  and labels["data"] and all(isinstance(v,str) for v in labels["data"]),"incomplete labels")
            result["labels"][name]=sorted(labels["data"])
        except (OSError,HTTPException,ValueError,AttributeError,TypeError):
            result["issues"].append(name+" 标签查询失败或无结果")
    index=cfg.get("raw_index")
    if index:
        check(site_mapping.matches(site_mapping.INDEX,index),"one concrete ES index required")
        try:
            mapping=metadata(cfg,"es",f"/{index}/_mapping")
            check(set(mapping)=={index},"unexpected mapping scope")
            def walk(props,prefix=""):
                for k,v in props.items():
                    path=prefix+k
                    if "type" in v:
                        result["es"][path]=v["type"]
                    for branch in ("properties","fields"):
                        walk(v.get(branch,{}),path+".")
            walk(mapping[index]["mappings"]["properties"])
            if not result["es"]:
                result["issues"].append("ES 字段列表为空")
        except (OSError,HTTPException,ValueError,KeyError,AttributeError,TypeError):
            result["issues"].append("ES 映射查询失败，请离线导入")
    return result


def matches(cfg,found):
    names=set(found["metrics"])
    check(all(isinstance(n,str) for n in names),"expected metric names")
    for c in CAT.values():
        target=cfg["metrics"].get(c.name,{}).get("name",c.name)
        if target.endswith("_X"):
            hits=sorted(n for n in names if re.fullmatch(re.escape(target[:-1])+r"[0-9]+",n))
        elif target in names:
            hits=[target]
        else:
            hits=sorted(n for n in names if n.endswith("_"+target))
        status="已登记" if c.name in cfg["metrics"] else "未登记"
        if not hits:
            status+="，本次未发现"
        elif target not in names and not target.endswith("_X"):
            status+="，仅后缀相似"
        keys=SCOPES[c.scope][1]
        required=[cfg["labels"].get(k,k) for k in ("cluster_id","source",*keys.split(","))
                  if not (k in ("link","lane") and target.endswith("_X"))]
        missing=[]
        for n in hits:
            observed=found.get("labels",{}).get(n)
            if observed is not None:
                missing.extend(set(required)-set(observed))
        if missing:
            status+="，缺标签 "+", ".join(sorted(set(missing)))
        hint="确认健康值 0 或 1" if c.name in rules.HEALTH else "核对单位、量纲及增量口径"
        yield c.group,c.name,c.title,", ".join(required),status,", ".join(hits[:5]),hint+"。"+c.rule


def csv_rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        check(reader.fieldnames and len(set(reader.fieldnames))==len(reader.fieldnames),"duplicate CSV columns")
        for i,row in enumerate(reader,2):
            check(None not in row and None not in row.values(),f"invalid CSV row {i}")
            yield {k:v.strip() for k,v in row.items() if v.strip()}


def directory(root,cfg):
    # The independent list is authoritative even for machines missing from Prometheus.
    nodes={}
    lookup={}
    def add(uid,name,ips):
        check(uid not in nodes and batch.ID.fullmatch(uid) and batch.ID.fullmatch(name),"invalid or duplicate node")
        nodes[uid]={"uid":uid,"name":name,"ips":ips}
        suffix=cfg.get("instance_suffix","")
        for k in [uid,name,*ips,*(ip+suffix for ip in ips)]:
            check(lookup.setdefault(k,uid)==uid,"ambiguous host name, UID or IP")
    if (root/"nodes.json").exists():
        check(not (root/"nodes.csv").exists(),"use exactly one node source")
        data=history.load(root/"nodes.json")
        check(not data.get("metadata",{}).get("continue"),"incomplete Kubernetes node list")
        for n in data["items"]:
            meta=n["metadata"]
            add(meta["uid"],meta["name"],[a["address"] for a in n["status"]["addresses"] if a["type"]=="InternalIP"])
    else:
        for n in csv_rows(root/"nodes.csv"):
            add(n["node_uid"],n["name"],[n["ip"]] if "ip" in n else [])
    check(nodes,"empty node inventory")
    pods={}
    if (root/"pods.json").exists():
        data=history.load(root/"pods.json")
        check(not data.get("metadata",{}).get("continue"),"incomplete Kubernetes pod list")
        for pod in data["items"]:
            m=pod["metadata"]
            check(m["namespace"]==cfg["namespace"] and m["uid"] not in pods,"unexpected namespace or reused pod UID")
            node=pod["spec"].get("nodeName")
            check(not node or node in lookup,"pod references unknown node")
            pods[m["uid"]]={"pod":m["name"],"node_uid":lookup.get(node)}
    return nodes,lookup,pods


def snapshot(root,cfg,nodes,lookup,pods):
    profiles=cfg["profiles"]
    assets={}
    def add(profile,labels):
        check(profile in profiles and profiles[profile],"unknown or empty asset profile")
        for name in profiles[profile]:
            check(name in CAT and set(labels)==set(SCOPES[CAT[name].scope][1].split(",")),
                  f"incorrect labels for {profile}/{name}")
        key=inventory.identity(labels)
        check(key not in assets,"duplicate asset identity; merge capabilities into one profile")
        assets[key]=dict(profile=profile,labels=labels)
    if "roster_profile" in cfg:
        obs=history.load(root/"observation.json")
        roster=obs["roster"]
        check(obs["roster_id"]==history.digest(roster) and
              all(roster["scope"][k]==cfg[k] for k in ("namespace","source","cluster_id"))
              and roster["scope"]["inventory_revision"]==cfg["revision"]
              and cfg["binding"]["from_ms"]*1000<=obs["started_us"]<=obs["observed_us"]<cfg["binding"]["until_ms"]*1000,
              "observation outside verified inventory")
        for m in roster["members"]:
            check(m["node_uid"] in nodes and pods.get(m["pod_uid"],{}).get("node_uid")==m["node_uid"],
                  "roster or pod identity mismatch")
            add(cfg["roster_profile"],dict(node_uid=m["node_uid"],vdie_id=m["vdie_id"]))
    if "node_profile" in cfg:
        for uid in nodes:
            add(cfg["node_profile"],dict(node_uid=uid))
    if (root/"assets.csv").exists():
        for row in csv_rows(root/"assets.csv"):
            profile=row.pop("profile")
            if "host" in row:
                check("node_uid" not in row and row["host"] in lookup,"unknown or conflicting asset host")
                row["node_uid"]=lookup[row.pop("host")]
            if "node_uid" in row:
                check(row["node_uid"] in nodes,"asset outside node inventory")
            if "namespace" in row:
                check(row["namespace"]==cfg["namespace"],"unexpected asset namespace")
            if "pod_uid" in row:
                check(row["pod_uid"] in pods,"asset pod UID not confirmed")
            add(profile,row)
    used={v["profile"] for v in assets.values()}
    check(used and used==profiles.keys(),"unused profile or empty inventory")
    return list(assets.values())


def build(root,cfg,assets,nodes,lookup,stage):
    selected=cfg["stages"][stage]
    check(not (set(cfg)-{"source","namespace","cluster_id","revision","plan_id","users","nightingale",
        "raw_index","inspect_metrics","discovery_selector","start_ms","end_ms","max_gap_ms","binding",
        "node_key","instance_suffix","stages","node_profile","roster_profile","profiles","labels","metrics",
        "verified_prom","budget","logs","node_logs","normalize","log_scan","workload","workflow","alert_scan",
        "policy","reference_groups","progress_limit_ms","faultdiag","network_inventory","vdie_id_scope","domains","switch_domains","log_domains"}),
        "unknown site settings; check field names")
    check(cfg["node_key"] in ("uid","name","ip"),"choose uid, name or ip")
    check(cfg["node_key"]=="ip" or not cfg.get("instance_suffix"),"instance_suffix requires ip")
    check(not cfg.get("instance_suffix") or re.fullmatch(r":[0-9]{1,5}",cfg["instance_suffix"]),
          "invalid instance_suffix")
    check(selected and isinstance(selected,list),"empty stage")
    if selected==["*"]:
        selected=list(nodes)
    check(all(host in lookup for host in selected),"stage host not in inventory")
    uids={lookup[host] for host in selected}
    check(len(uids)==len(selected),"duplicate host in stage")
    scope={k:cfg[k] for k in ("source","cluster_id","start_ms","end_ms")}
    groups=defaultdict(list)
    all_names=set()
    for asset in assets:
        labels=asset["labels"]
        all_names.update(cfg["profiles"][asset["profile"]])
        if labels.get("node_uid") in uids or (cfg["stages"][stage]==["*"] and "node_uid" not in labels):
            groups[asset["profile"]].append(labels)
    check(set(cfg["metrics"])<=all_names,"mapping for metric outside profiles")
    check(uids<={r["node_uid"] for rows in groups.values() for r in rows if "node_uid" in r},
          "selected node has no asset; check node profile and CMDB export")
    names={n for profile in groups for n in cfg["profiles"][profile]}
    keys={"cluster_id","source"} | {k for rows in groups.values() for k in rows[0]}
    site=dict(revision=cfg["revision"],labels={k:cfg["labels"].get(k,k) for k in sorted(keys)},
              metrics={k:v for k,v in cfg["metrics"].items() if k in names},logs=cfg.get("logs"))
    if cfg["node_key"]!="uid":
        aliases={}
        for uid in uids:
            entry=nodes[uid]
            if cfg["node_key"]=="name":
                aliases[uid]=entry["name"]
            else:
                check(cfg["node_key"]=="ip" and len(entry["ips"])==1,"IP requires one verified address per node")
                aliases[uid]=entry["ips"][0]+cfg.get("instance_suffix","")
        site["node_aliases"]=dict(cfg["binding"],values=aliases)
    plan=dict(scope,inspection_id=cfg["plan_id"]+"-"+stage,max_gap_ms=cfg["max_gap_ms"],
              groups=[dict(inventory=rows,metrics=cfg["profiles"][p]) for p,rows in groups.items()])
    item=dict(plan=plan,site_mapping=site,nightingale=cfg["nightingale"],budget=cfg["budget"],
              snapshot=dict(scope,revision=cfg["revision"],capabilities=cfg["profiles"],assets=assets),
              users=cfg["users"],verified_prom=cfg.get("verified_prom",False),cross_checks=True)
    for key in ("policy","reference_groups","progress_limit_ms","faultdiag","network_inventory","vdie_id_scope"):
        if key in cfg:
            plan[key]=cfg[key]
    for key in ("domains","switch_domains","log_domains","log_scan","workload","workflow","alert_scan"):
        if key in cfg:
            check(key in ("domains","switch_domains","log_domains") or cfg["stages"][stage]==["*"],"use a separate scoped config for log_scan or workload")
            item[key]=cfg[key]
    if cfg.get("node_logs"):
        check("log_scan" not in item,"choose node_logs or log_scan")
        sources=[]
        for source in cfg["node_logs"]:
            check("targets" not in source and "scope" not in source,"use log_scan for custom log targets")
            entry=dict(source)
            cohort=entry.pop("cohort")
            targets=[dict(cohort,uid=uid) for uid in sorted(uids)]
            sources.append(dict(entry,scope="node",targets=targets))
        item["log_scan"]=dict(revision=cfg["revision"],sources=sources)
    data=dict(namespace=cfg["namespace"],plans=[item])
    _,_,_,requests,preview=service.validate_registry(data,cfg["namespace"])[plan["inspection_id"]]
    return data,dict(stage=stage,nodes=len(uids),planned_queries=requests,**preview)


def flatten(doc,paths):
    result={}
    for key,path in paths.items():
        if path in doc:
            result[key]=doc[path]
            continue
        value=doc
        for part in path.split("."):
            if not isinstance(value,dict) or part not in value:
                break
            value=value[part]
        else:
            result[key]=value
    return result


def normalize(doc,cfg,lookup,pods):
    spec=cfg["normalize"]
    row=flatten(doc,spec["fields"])
    check(not (set(spec["fields"])-set(log_scan.FIELDS)-set(log_evidence.FIELDS)-{"host","pod"}),
          "unsupported_canonical_field")
    defaults=spec.get("stream",{})
    if defaults:
        check(spec.get("verified_stream") is True and
              set(defaults)<={"source","cluster_id","namespace","log_source","role","stage","load","sampling"},
              "unverified_stream")
        for key,value in defaults.items():
            check(key not in row or row[key]==value,"conflicting_stream")
            row[key]=value
    check(row.get("cluster_id")==cfg["cluster_id"] and row.get("source")==cfg["source"],"scope_mismatch")
    check(row.get("namespace")==cfg["namespace"],"namespace_mismatch")
    when=row.get("@timestamp")
    if type(when) is int:
        stamp=when
    else:
        check(isinstance(when,str),"missing_timestamp")
        dt=datetime.fromisoformat(when.replace("Z","+00:00"))
        check(dt.tzinfo is not None,"missing_timezone")
        stamp=history.epoch_us(when)//1000
    check(cfg["start_ms"]<=stamp<=cfg["end_ms"],"outside_window")
    host=row.pop("host",row.get("node_uid"))
    check(host in lookup,"unbound_host")
    uid=lookup[host]
    if "pod_uid" in row:
        check(pods.get(row["pod_uid"],{}).get("node_uid")==uid,"unknown_or_moved_pod")
    if "pod" in row:
        check(row.get("pod_uid") in pods and pods[row["pod_uid"]]["pod"]==row["pod"],"pod_uid_required")
    if "node_uid" in row:
        check(row["node_uid"]==uid,"node_conflict")
    row.update(node_uid=uid)
    row["@timestamp"]=datetime.fromtimestamp(stamp//1000,timezone.utc).replace(
        microsecond=stamp%1000*1000).isoformat(timespec="milliseconds")
    if "kind" not in row:
        row["kind"]="log"
    check(row["kind"] in ("log","heartbeat","request","a3_resource_event"),"unknown_kind")
    if row["kind"]=="a3_resource_event":
        allowed=set(log_evidence.FIELDS)|{"@timestamp","source","cluster_id","kind","node_uid","namespace"}
    else:
        allowed=set(log_scan.FIELDS)-{"message"}
        check(all(row.get(k) for k in (*log_scan.COHORT,"log_source")),"missing_cohort_or_stream")
        if row["kind"]=="log":
            check(type(row.get("expected")) is bool,"unknown_maintenance")
            check(isinstance(row.get("origin_id"),str) and batch.ID.fullmatch(row["origin_id"]),"missing_original_id")
            check(row.get("action"),"missing_action")
            if not row.get("template") and not row.get("code"):
                candidates={label for phrase,label in spec.get("phrases",{}).items()
                            if phrase and phrase in row.get("message","")}
                check(len(candidates)==1,"unclassified_or_ambiguous")
                row["template"]=candidates.pop()
            safe=[phrase for phrase in spec.get("retain_phrases",[]) if phrase and phrase in row.get("message","")]
            if safe:
                check(len(safe)==1 and len(safe[0].encode())<=160,"ambiguous_message")
                row["message"]=safe[0]
                allowed.add("message")
            if "code" in row:
                check(all(row.get(k) for k in ("component","code_family","product_version")),"missing_code_identity")
        if row["kind"]=="request":
            check(row.get("origin_id"),"missing_request_id")
    result={k:v for k,v in row.items() if k in allowed}
    if "expected" in result:
        check(type(result["expected"]) is bool,"invalid_expected")
    check(all(k in ("@timestamp","expected","message") or isinstance(v,str) and batch.ID.fullmatch(v)
              for k,v in result.items()),"invalid_field")
    return result


def logs(root,out,cfg,lookup,pods):
    stats=Counter()
    rejected=Counter()
    requests=set()
    beats=defaultdict(set)
    cohorts={s["name"]:s["cohort"] for s in cfg.get("node_logs",[])}
    with (root/"raw.jsonl").open(encoding="utf-8") as f,(out/"normalized.jsonl").open("x",encoding="utf-8") as dest:
        for i,line in enumerate(f,1):
            check(i<=100000 and len(line)<=262144,"split sample into smaller batches")
            try:
                doc=json.loads(line,object_pairs_hook=service._unique_fields)
                row=normalize(doc.get("_source",doc),cfg,lookup,pods)
                if cohorts and row["kind"]!="a3_resource_event":
                    check(row["log_source"] in cohorts and all(
                        row[k]==v for k,v in cohorts[row["log_source"]].items()),"cohort_mismatch")
            except (ValueError,TypeError,KeyError,AttributeError,OverflowError,OSError) as e:
                reason=str(e)
                rejected[reason if re.fullmatch("[a-z_]{1,50}",reason) else "invalid_record"]+=1
                continue
            if row["kind"]=="request":
                key=tuple(row.get(k) for k in ("node_uid","pod_uid","log_source","origin_id"))
                if key in requests:
                    stats["duplicate_request"]+=1
                    continue
                requests.add(key)
            if row["kind"]=="heartbeat":
                stamp=history.epoch_us(row["@timestamp"])//1000
                span=cfg["end_ms"]-cfg["start_ms"]+1
                part=sum(stamp>=cfg["start_ms"]+span*n//3 for n in (1,2))
                beats[row["log_source"],row["node_uid"]].add(part)
            stats[row["kind"]]+=1
            dest.write(json.dumps(row,ensure_ascii=False)+"\n")
    properties={k:{"type":"keyword"} for k in sorted(set(log_scan.FIELDS)|set(log_evidence.FIELDS))}
    properties.update({"@timestamp":{"type":"date"},"expected":{"type":"boolean"},"message":{"type":"text"}})
    history.publish(out/"index-mapping.json",dict(mappings=dict(dynamic="strict",properties=properties)))
    missing=sum(len(beats[src["name"],uid])!=3 for src in cfg.get("node_logs",[]) for uid in set(lookup.values()))
    return dict(accepted=dict(stats),rejected=dict(rejected),missing_node_streams=missing,
                complete=bool(stats) and not rejected and not missing)


def probe(root,out):
    """Customer-approved one-node sample through the existing proxy. No evidence is published."""
    data=history.load(root/"candidate.json")
    check(len(data["plans"])==1,"expected one candidate")
    item,_,_,requests,_=next(iter(service.validate_registry(data,data["namespace"]).values()))
    plan=item["plan"]
    rows=[r for g in plan["groups"] for r in g["inventory"]]
    check(all("node_uid" in r for r in rows) and len({r["node_uid"] for r in rows})==1,
          "probe requires exactly one node")
    check(plan["source"]=="customer_observed" and "nightingale" in item,"customer proxy registration required")
    check("reference_groups" not in plan and requests["prom"]<=min(16,item["budget"].get("prom_requests",512)),
          "probe only a small current window with at most 16 mapped metric requests")
    base,jobs,_,_=fleet.prepare(plan,fleet.Budget(**item["budget"]).size)
    site=item["site_mapping"]
    fetch=nightingale.reader(item)
    deadline=time.monotonic()+min(30,item["budget"].get("seconds",60))
    result=[]
    gaps=0
    base.update(_site=site,namespace=data["namespace"])
    schedule=service.Schedule(item,jobs)
    for i,(keys,targets,names) in enumerate(jobs["prom"]):
        for entry in batch.read_metrics(dict(base,metrics=names,_blocked=schedule.blocked[i]),keys,targets,fetch,item["verified_prom"],deadline):
            for row in entry["resources"]:
                gaps+=int(row["status"]!="observed" or entry["query_status"]!="complete")
                result.append((entry["metric"],str(row["labels"]),entry["query_status"],entry["reason"],
                               row["status"],row.get("sample_count",0),row.get("last_value","—")))
    save_html(out/"probe.html","单节点指标探针",["指标","对象","查询","原因","观测","点数","归一末值"],result)
    summary=dict(pairs=len(result),unresolved=gaps)
    if site["logs"] is not None and not schedule.router.no_es:
        field,targets=jobs["es"][0]
        logs=batch.read_logs(base,field,targets,fetch,deadline)
        summary.update(event_query=logs["query_status"],event_reason=logs["reason"],events=len(logs["events"]))
    history.publish(out/"summary.json",summary)
    return summary


def run(mode,root,out,stage=None):
    if mode=="probe":
        out.mkdir(mode=0o700,parents=False,exist_ok=False)
        return probe(root,out)
    cfg=history.load(root/"site.json")
    check(cfg["source"] in ("customer_observed","synthetic") and
          0<cfg["start_ms"]<cfg["end_ms"]<10**14 and cfg["end_ms"]-cfg["start_ms"]<=3600000,
          "invalid source or time scope")
    out.mkdir(mode=0o700,parents=False,exist_ok=False)
    if mode in ("discover","match"):
        found=discover(cfg) if mode=="discover" else history.load(root/"discovery.json")
        history.publish(out/"discovery.json",found)
        save_html(out/"mapping.html","指标名称核对 · "+cfg["cluster_id"],
                  ["域","标准字段","含义","身份键","状态","客户名称候选","判断依据"],matches(cfg,found))
        save_html(out/"fields.html","ES 字段类型",["字段路径","类型"],sorted(found["es"].items()))
        result=dict(names=len(found["metrics"]),fields=len(found["es"]),issues=found.get("issues",[]))
        if not result["names"]:
            result["issues"].append("empty_metric_inventory")
    else:
        interval=cfg["binding"]
        check(set(interval)=={"from_ms","until_ms"} and
              0<=interval["from_ms"]<=cfg["start_ms"]<=cfg["end_ms"]<interval["until_ms"],
              "inventory validity must cover the incident")
        nodes,lookup,pods=directory(root,cfg)
        if mode=="logs":
            result=logs(root,out,cfg,lookup,pods)
        else:
            assets=snapshot(root,cfg,nodes,lookup,pods)
            data,result=build(root,cfg,assets,nodes,lookup,stage)
            item=data["plans"][0]
            save_html(out/"inventory.html","节点与 Pod 绑定",["节点 UID","名称","IP","Pod UID","Pod 名"],
                      [(uid,v["name"],", ".join(v["ips"]),"","") for uid,v in nodes.items()]+
                      [(v["node_uid"] or "未调度","","",uid,v["pod"]) for uid,v in pods.items()])
            plan=item["plan"]
            budget=fleet.Budget(**item["budget"])
            _,jobs,_,_=fleet.prepare(plan,budget.size)
            with (out/"gaps.jsonl").open("x") as dest:
                inventory.preview(plan,jobs,budget,item["site_mapping"],item["snapshot"],schedule=service.Schedule(item,jobs),
                                  emit=lambda row:dest.write(json.dumps(row)+"\n"))
            save_html(out/"coverage.html","候选计划 · "+stage,["覆盖与预算","预检结果"],result.items())
            history.publish(out/"candidate.json",data)
    history.publish(out/"summary.json",result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=["discover","match","build","logs","probe"])
    parser.add_argument("input",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--stage",default="pilot")
    args=parser.parse_args()
    os.umask(0o077)
    try:
        result=run(args.mode,args.input,args.out,args.stage)
    except (ValueError,KeyError,TypeError,AttributeError,OSError) as e:
        parser.error(str(e))
    print(json.dumps(result,ensure_ascii=False))
    if (result.get("issues") or result.get("complete") is False or result.get("unresolved")
            or result.get("event_query","complete")!="complete"):
        raise SystemExit(2)


if __name__=="__main__":
    main()
