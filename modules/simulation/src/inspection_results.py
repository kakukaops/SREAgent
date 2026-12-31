"""Read-only projection of completed inspection ledgers for the local A3 demo."""
from collections import Counter
from contextlib import closing
import json
import sqlite3
from time import time

from modules.cluster_inspection.src import evidence_pages, log_scan, metric_audit
from . import inspection_data as sim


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
        for p in sim.placement.resolve(target).ports:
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
    counts=Counter()
    for row in data["facts"]:
        if row["entity_type"]=="node_uid" and row["relation"] in ("allocated","attempt","host"):
            counts[row["entity"]]+=1
    signals={r["entity"] for r in data["facts"] if r["entity_type"]=="node_uid"
             and r["relation"] in ("allocated","attempt","host")
             and any(e["decision"]=="signal" for e in r["evidence"])}
    for node in sim.NODES:
        coverage=data.get("by_node",{}).get(node,{})
        gap=not coverage.get("expected") or coverage.get("gap") or coverage.get("log_gap")
        state=3 if node in signals else 2 if counts[node] else 0 if gap else 1
        rows.append(line("node_state",state,node_uid=node))
        for k in ("expected","judged","support","gap","log_gap"):
            rows.append(line("node_coverage",coverage.get(k,0),node_uid=node,kind=k))
        rows.append(line("node_findings",counts[node],node_uid=node))
    # The complete evidence stays in the report; only bounded enumerations are exported.
    evidence = Counter()
    events = Counter()
    for row in data["facts"]:
        ev=row["evidence"][0]
        evidence[row["entity"],row["relation"],ev["name"],ev["decision"],row["alert"],bool(row["review"])]+=1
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
        return render(self.data,self.ok,time())
