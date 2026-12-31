"""Read-only projection of completed inspection ledgers for the local A3 demo."""
from collections import Counter
from contextlib import closing
import json
import sqlite3
from time import time
from pathlib import Path
import os

from modules.cluster_inspection.src import evidence_pages, log_scan, metric_audit
from . import inspection_data as sim


def module_events(inv, facts):
    """One physical module per confirmed presence fall and two simultaneous port falls."""
    missing, down = set(), set()
    for fact in facts:
        for e in fact["evidence"]:
            if e["ref"]!="metric-checks" or e.get("value")!=-1 or e["decision"]!="candidate":
                continue
            labels=e["binding"]
            if e["name"]==sim.rules.PRESENT and labels.get("node_uid") in inv.hosts:
                optic=inv.hosts[labels["node_uid"]]+"/npu-"+labels.get("vdie_id","")+"/optic"
                if optic in inv.dual.optics:
                    missing.add((optic,e["end_ms"]))
            if e["name"]=="sre_sim_a3_live_port_link_up":
                pair=(labels.get("switch_uid"),labels.get("port"))
                down.add((inv.dual.endpoints.get(pair),e["end_ms"]))
    confirmed={}
    for optic,t in missing:
        if all((inv.dual.dies[die]["roce"],t) in down for die in inv.dual.optics[optic]["channels"]):
            confirmed[optic]=t
    # Preserve the raw ledger. Group only corroborating network evidence;
    # an unrelated ECC, temperature or other fault remains independent.
    if confirmed:
        for fact in facts:
            for e in fact["evidence"]:
                labels=e["binding"]
                node=labels.get("node_uid")
                label=labels.get("vdie_id","")
                die=inv.dual.by_label.get((node,label))
                card=inv.dual.dies[die]["card"] if die else inv.hosts.get(node,"")+"/npu-"+label
                optic=card+"/optic"
                if (optic in confirmed and e["name"] in (sim.rules.NETWORK,"npu_chip_info_link_status")
                        and e.get("value")==0 and e["end_ms"]>=confirmed[optic] and not e.get("rail_role")):
                    e["module_impact"]=optic
    return sorted(confirmed)


def snapshot(db, task, result):
    # Read the same authorized task as the report, before its temporary database closes.
    audit = metric_audit.summary(db, task)
    log_info, records = log_scan.load(db, task)
    joint = result["joint"]
    facts, logs = [], []
    by_node={uid:Counter() for uid in sim.NODES}
    pods={f"sim-pod-{i+1}":node for i,node in enumerate(sim.NODES)}
    from modules.cluster_view.src.inventory import inventory
    inv=inventory()
    bindings={}
    extra_ports=set()
    registered, observed, judged, unresolved = set(), set(), set(), set()
    for offset,page in evidence_pages.metrics.pages(db,task):
        for pos,row in enumerate(page,offset):
            if row["decision"] in metric_audit.FINDINGS:
                bindings[pos]=row["labels"]
            labels=row["labels"]
            if "switch_uid" in labels and "port" in labels:
                pair=labels["switch_uid"],labels["port"]
                if pair not in inv.sample and (pair in inv.endpoints or pair in inv.dual.endpoints):
                    extra_ports.add(pair)
            node=labels.get("node_uid") or pods.get(labels.get("pod_uid"))
            if node in by_node:
                key = node, labels.get("vdie_id")
                if key in inv.dual.by_label:
                    registered.add(key)
                    if row["reading"] == "observed":
                        observed.add(key)
                    if row["decision"] in metric_audit.JUDGED:
                        judged.add(key)
                    elif row["decision"] != "support":
                        unresolved.add(key)
                counts=by_node[node]
                counts["expected"]+=1
                if row["decision"] in metric_audit.JUDGED:
                    counts["judged"]+=1
                elif row["decision"]=="support":
                    counts["support"]+=1
                else:
                    counts["gap"]+=1
    for record in records:
        uid=record["target"]["uid"]
        if uid in by_node and record["decision"]=="unknown":
            by_node[uid]["log_gap"]+=1
    for offset, page in evidence_pages.findings.pages(db, task):
        for i, row in enumerate(page, offset):
            for e in row["evidence"]:
                pos=e["position"]
                if e["ref"]=="metric-checks":
                    labels=bindings.get(pos,{})
                elif e["ref"]=="log-checks":
                    target=records[pos]["target"]
                    labels=dict(switch_uid=target["uid"],port=target.get("port")) if target["uid"] in inv.by_device else {}
                else:
                    labels={}
                e["binding"]={k:v for k,v in labels.items() if k in ("vdie_id","node_uid","switch_uid","port")}
            facts.append(dict(position=i, **{k: row[k] for k in (
                "entity", "entity_type", "relation", "start_ms", "end_ms", "alert", "evidence")},
                review=row.get("cross_check","")))
    if len(facts)!=joint["groups"]:
        raise ValueError("incomplete inspection evidence")
    for i,row in enumerate(records):
        if row["decision"]!="zero":
            logs.append(dict(position=i, entity=row["target"]["uid"], **{k:row[k] for k in (
                "source","rule","decision","issue","count","rate","unit","alert","start_ms","end_ms","action",
                "code","forwarded","requests","document") if k in row}))
    identity=dict(sim.JOB,cluster_id=sim.CLUSTER,source="synthetic",topology_version=inv.version)
    return dict(view_identity=identity,extra_ports=sorted(extra_ports),start_ms=result["start_ms"],end_ms=result["end_ms"],coverage=result["coverage"],
                module_events=module_events(inv,facts),
                die_scope=dict(expected=len(inv.dual.dies),registered=len(registered),
                               observed=len(observed),complete=len(judged-unresolved)),
                by_node=by_node,audit=audit,log_info=log_info,joint=joint,facts=facts,logs=logs)


def line(metric_name, value, **labels):
    fields=dict(cluster_id=sim.CLUSTER,source="synthetic",**labels)
    tags=",".join(k+"="+json.dumps(v,ensure_ascii=False) for k,v in fields.items())
    return f"sre_patrol_{metric_name}{{{tags}}} {value}\n"


def live_labels(fault,target=None):
    rows=[line("scene",1,scene=sim.placement.title(fault,target,sim.SCENES))]
    for i,node in enumerate(sim.NODES):
        rows.append(line("binding",1,node_uid=node,pod_uid=f"sim-pod-{i+1}",rank=str(i*8)))
    if target:
        from modules.cluster_view.src.inventory import inventory
        focus=sim.placement.resolve(target)
        for obj in focus.observed_dies:
            d=inventory().dual.dies[obj]
            rows.append(line("die_binding",1,node_uid=d["node"],card=str(d["phy"]//2),
                             die=str(d["index"]),vdie_id="d"+str(d["phy"]),
                             optic=d["optic"],parameter_ip=d["parameter_ip"]))
        for p in focus.ports:
            if p not in sim.fabric.ports():
                rows.append(sim.fabric.port_binding(line,p,p.node))
    return "".join(rows)+sim.fabric.topology_metrics(line)


def render(data,last_ok,now):
    """No injection label, task ID, raw message or timestamp in the result label set."""
    rows=[line("last_run_ok",int(last_ok))]
    if data is None:
        return "".join(rows)
    end=data["end_ms"]/1000
    rows.append(line("window_end_seconds",end))
    if not last_ok or not 0<=now-end<=150:
        return "".join(rows)
    audit,logs,joint=data["audit"],data["log_info"],data["joint"]
    outcome=audit["outcomes"]
    counters=dict(expected=audit["expected"],observed=audit["observed"],judged=audit["judged"],
                  support=outcome.get("support",0),unresolved=audit["expected"]-audit["judged"]-outcome.get("support",0),
                  signal=outcome.get("signal",0),candidate=outcome.get("candidate",0),
                  related_nodes=joint["related_nodes"],cross=joint["cross_check_groups"],
                  log_checked=logs["checked"],log_unknown=logs["decisions"].get("unknown",0),
                  log_signal=logs["decisions"].get("signal",0),log_candidate=logs["decisions"].get("candidate",0),
                  recovery=logs["decisions"].get("recovery",0),alert_unknown=joint["alerts"].get("unknown",0))
    for key,value in counters.items():
        rows.append(line("result",value,kind=key))
    gaps=joint["gaps"]
    if "alerts" not in gaps:
        rows.append(line("result",joint["alerts"].get("unmatched",0),kind="unmatched"))
    rows.append(line("coverage",1,metrics=data["coverage"],logs=logs["coverage"],
                     alerts={"not_configured":"未配置","partial":"不完整"}.get(gaps.get("alerts"),"已查询"),
                     unmatched="未决" if "alerts" in gaps else str(joint["alerts"].get("unmatched",0)),
                     pending=str(joint["alerts"].get("unknown",0))))
    # Never infer a failed peer from a traffic shift. An independent signal
    # on that same host must still take precedence over the migration.
    counts, impacts, signals = Counter(), Counter(), set()
    die_facts = Counter()
    for row in data["facts"]:
        if row["entity_type"]!="node_uid" or row["relation"] not in ("allocated","attempt","host"):
            continue
        uid=row["entity"]
        for ev in row["evidence"]:
            role=ev.get("rail_role","")
            if role=="migrated":
                impacts[uid]+=1
            elif ev["decision"] in ("signal","active"):
                signals.add(uid)
            label=ev.get("binding",{}).get("vdie_id","")
            if label.startswith("d") and label[1:].isdigit() and 0<=int(label[1:])<16:
                phy=int(label[1:])
                status={"source":"借轨原口","migrated":"迁移影响"}.get(role,ev["decision"])
                if ev.get("module_impact"):
                    status="共享模块影响"
                die_facts[uid,str(phy//2),str(phy%2),status]+=1
        if any(e.get("rail_role")!="migrated" for e in row["evidence"]):
            counts[uid]+=1
    for (uid,card,die,status),value in sorted(die_facts.items()):
        rows.append(line("die_finding",value,node_uid=uid,card=card,die=die,status=status))
    if "module_events" in data:
        rows.append(line("result",len(data["module_events"]),kind="module_down"))
        for optic in data["module_events"]:
            from modules.cluster_view.src.inventory import inventory
            module=inventory().dual.optics[optic]
            rows.append(line("optic_event",1,node_uid=module["node"],card=str(module["slot"]),
                             optic=optic,module_sn=module["serial"]))
    for key,value in data.get("die_scope",{}).items():
        rows.append(line("die_scope",value,kind=key))
    for key,value in (("direct_nodes",len(signals)),("candidate_nodes",len(counts.keys()-signals)),
                      ("impact_only_nodes",len(impacts.keys()-counts.keys()))):
        rows.append(line("result",value,kind=key))
    for node in sim.NODES:
        coverage=data.get("by_node",{}).get(node,{})
        gap=not coverage.get("expected") or coverage.get("gap") or coverage.get("log_gap")
        state=3 if node in signals else 2 if counts[node] else 4 if impacts[node] else 0 if gap else 1
        rows.append(line("node_state",state,node_uid=node))
        for k in ("expected","judged","support","gap","log_gap"):
            rows.append(line("node_coverage",coverage.get(k,0),node_uid=node,kind=k))
        rows.append(line("node_findings",counts[node],node_uid=node))
        if impacts[node]:
            rows.append(line("node_migrations",impacts[node],node_uid=node))
    # The complete evidence stays in the report; only bounded enumerations are exported.
    evidence = Counter()
    events = Counter()
    for row in data["facts"]:
        ev=next((e for e in row["evidence"] if e.get("rail_role")!="migrated"),row["evidence"][0])
        decision={"source":"借轨原口","migrated":"迁移影响"}.get(ev.get("rail_role"),ev["decision"])
        evidence[row["entity"],row["relation"],ev["name"],decision,row["alert"],bool(row["review"])]+=1
    for (entity,relation,name,decision,alert,cross), count in evidence.most_common(32):
        rows.append(line("evidence",count,entity=entity,relation=relation,name=name,
                         decision=decision,alert=alert,cross="有" if cross else "—"))
    for row in data["logs"]:
        if row["decision"] in ("candidate","signal","recovery","peer_only","history_only","below_limit"):
            events[row["entity"],row["source"],row["rule"],row["decision"]]+=row["count"]
    for (entity,stream,rule,decision),count in events.items():
        rows.append(line("log_count",count,entity=entity,stream=stream,rule=rule,decision=decision))
    return "".join(rows)


class Results:
    """Rotate the last six local reports, retaining the exact snapshot used for each download."""
    def __init__(self, directory):
        self.path=directory/("inspection-results-"+sim.CLUSTER+".sqlite")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS reports(end_ms INTEGER PRIMARY KEY, payload TEXT, html BLOB)")
            row=db.execute("SELECT payload FROM reports ORDER BY end_ms DESC LIMIT 1").fetchone()
        self.data=json.loads(row[0]) if row else None
        self.ok=False

    def save(self, data, html):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO reports VALUES(?,?,?)",
                       (data["end_ms"],json.dumps(data,ensure_ascii=False),html))
            db.execute("DELETE FROM reports WHERE end_ms NOT IN (SELECT end_ms FROM reports ORDER BY end_ms DESC LIMIT 6)")
        self.data=data
        self.ok=True

    def report(self, end):
        with closing(sqlite3.connect(self.path)) as db:
            row=db.execute("SELECT html FROM reports WHERE end_ms=?",(end,)).fetchone()
        return row[0] if row else None

    def metrics(self):
        now=time()
        db=os.getenv("SRE_ADMIN_INVESTIGATION_DB")
        card=Path(db+".dashboard") if db and sim.fabric.FULL else None
        return render(self.data,self.ok,now)+latest_metrics(self.data,now,card)


def publish_card(path, data):
    """Keep the newest completed window even if two manual tasks finish out of order."""
    import fcntl
    from tempfile import NamedTemporaryFile
    payload=dict(end=data["end_ms"]/1000,start=data["start_ms"]/1000,
                 metrics=render(data,True,data["end_ms"]/1000))
    with path.with_suffix(".dashboard.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if path.exists() and json.loads(path.read_text())["end"]>payload["end"]:
            return
        with NamedTemporaryFile("w",dir=path.parent,delete=False) as f:
            json.dump(payload,f)
        Path(f.name).replace(path)


def latest_metrics(data, now, card_path=None):
    """Snapshot series are deliberately distinct from live inspection evidence."""
    import logging
    saved=None
    if card_path:
        try:
            saved=json.loads(card_path.read_text())
            if not (0<saved["start"]<saved["end"]<=now and isinstance(saved["metrics"],str)):
                saved=None
        except FileNotFoundError:
            pass
        except (OSError,ValueError,KeyError,TypeError):
            logging.warning("Cannot read simulation inspection snapshot")
            saved=None
    end=data["end_ms"]/1000 if data else 0
    card=bool(saved and saved["end"]>=end)
    if card:
        end=saved["end"]
        start=saved["start"]
        metrics=saved["metrics"]
    elif data and 0<end<=now:
        start=data.get("start_ms",data["end_ms"]-150000)/1000
        metrics=render(data,True,end)
    else:
        return ""
    projected="".join(row.replace("sre_patrol_","sre_patrol_saved_",1)+"\n"
                      for row in metrics.splitlines() if row.startswith("sre_patrol_"))
    from datetime import datetime, timezone
    stamp=datetime.fromtimestamp(end,timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return (projected+line("saved_card",int(card))+line("saved_span_seconds",round(end-start))
            +line("saved_report",1,finished=stamp,origin="夜莺手动任务" if card else "后台报告"))
