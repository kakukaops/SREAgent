"""One explicit, synthetic step window for the same job and allocation as the A3 simulator."""
from datetime import datetime, timezone
import gzip
import json
import math
import logging
import zlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import time

from modules.cluster_view.src.inventory import inventory
from modules.step_trace.lab.xing.xing_topology import build as mesh
from modules.step_trace.src.detection.baseline import baseline
from modules.step_trace.src.screening.rank_screening import screen_ranks, add_wait_comparison
from . import inspection_data as sim, targets
from .rank_evidence_metrics import points, PREFIX

CONFIG = Path(__file__).resolve().parents[2]/"step_trace/fixtures/xing/config.json"
VERSION = "a3-rank-window-v1"
HISTORY, CURRENT = 5, 3


def placement():
    inv = inventory()
    config = json.loads(CONFIG.read_text())
    bindings = {}
    for node,host in inv.hosts.items():
        for slot in range(8):
            rank = sim.fabric.demo_rank(host,slot)
            card = f"{host}/npu-{slot}"
            channels = [inv.dual.dies[x] for x in inv.dual.by_card[card]]
            bindings[str(rank)] = dict(node=node, node_uid=node, physical_npu=card,
                domain=inv.pods[node], logical_group=inv.logical[node], optic=channels[0]["optic"],
                endpoints=[dict(phy=d["phy"],ip=d["parameter_ip"],leaf=d["leaf"]) for d in channels])
    if set(bindings) != set(map(str,range(config["world_size"]))):
        raise ValueError("千卡 Rank 清单不完整")
    topology = mesh(dict(config,bindings=bindings))
    layout = [dict(role="train",group_id=f"CP-{int(k):02}",members=members)
              for k,members in topology["views"]["cp"]["members"].items()]
    return topology,layout


def scenario(state):
    """Input to the simulator only. No preset or injected ID is passed to the screener."""
    fault = state.get("fault","healthy")
    obj = state.get("target")
    focus = targets.resolve(obj) if obj else None
    indices = focus.nodes if focus else (0,)
    affected, delayed, gaps = set(),set(),set()
    if fault in ("card-slow","ecc","rank-mild","rank-intermittent"):
        affected.add(indices[0]*8+(focus.card if focus else 0))
    elif fault in ("rank-shared-node","cpu","disk","memory","full","input","nfs","mixed"):
        if not focus and fault in ("mixed","nfs"):
            indices=(0,1)
        affected.update(i*8+j for i in indices for j in range(8))
    elif fault=="rank-concurrent":
        affected.update((0,len(sim.NODES)*8-1))
    elif fault=="rank-uniform":
        affected.update(range(len(sim.NODES)*8))
    elif fault=="rank-sparse":
        gaps.update(range(0,len(sim.NODES)*8,4))
    elif fault in ("visibility","scrape"):
        gaps.update(indices[0]*8+j for j in range(8))
    elif fault in ("roce-link","module-down","switch-fault","lingqu-fault","electrical",
                   "ub-shared","rank-pure-wait","checkpoint","loss","pod","schedule","chassis"):
        # A shared path can extend the barrier, not an individual rank's local work.
        if focus and focus.ports:
            delayed.update(p.node*8+(p.card or 0) for p in focus.ports)
        else:
            delayed.add(0)
    return affected, delayed, gaps


def generate(state,end_ms):
    if not sim.fabric.FULL:
        raise ValueError("仅支持当前千卡模拟")
    topology,layout=placement()
    fault=state.get("fault","healthy")
    affected,delayed,gaps=scenario(state)
    count=topology["world_size"]
    owners={r:g for g in layout for r in g["members"]}
    labels=[dict(rank=str(r),role=owners[r]["role"],group_id=owners[r]["group_id"]) for r in range(count)]
    progress=[dict(metric=label,values=[]) for label in labels]
    waits=[dict(metric=label,values=[]) for label in labels]
    steps=[]
    for step in range(1,HISTORY+CURRENT+1):
        active=step>HISTORY
        slowed=active and (fault!="rank-intermittent" or step!=HISTORY+2)
        wall=sim.step_millis(fault if slowed else "healthy")
        increase=wall-sim.step_millis("healthy")
        phases={}
        for rank in range(count):
            # Fixed work per CP role. Durations in milliseconds, excluding synchronization.
            input_ms=55+rank%4
            compute_ms=805+rank%13+round(math.sin(rank+step),3)
            if slowed and rank in affected:
                if fault in ("disk","input","nfs","rank-shared-node") or (fault=="mixed" and rank<8):
                    input_ms+=increase
                else:
                    compute_ms+=increase
            phases[rank]=dict(input_ms=input_ms,compute_ms=compute_ms,ready_ms=round(input_ms+compute_ms,3))
        collectives=[]
        for group in layout:
            members=group["members"]
            last=max(phases[r]["ready_ms"] for r in members)
            transfer=35+(increase if slowed and delayed.intersection(members) else 0)
            for r in members:
                row=phases[r]
                wait=round(last-row["ready_ms"],3)
                row.update(wait_ms=wait,blocked_ms=round(wait+transfer,3),transfer_ms=transfer,release_ms=round(last+transfer,3))
            collectives.append(dict(group=group["group_id"],sequence=step,transfer_ms=transfer,
                                     release_ms=round(last+transfer,3)))
        # Later TP, shard and replica barriers propagate late arrivals. Keep their
        # dependency times separate from pre-CP progress and the first CP wait.
        for axis in ("tp","shard","replica"):
            for key,members in topology["views"][axis]["members"].items():
                last=max(phases[r]["release_ms"] for r in members)
                for r in members:
                    row=phases[r]
                    row[axis+"_wait_ms"]=round(last-row["release_ms"],3)
                    row["release_ms"]=round(last+12,3)
        for r,row in phases.items():
            row["tail_ms"]=round(wall-row["release_ms"],3)
            if row["tail_ms"]<0:
                raise ValueError("模拟阶段超过 Step 时间")
        if active:
            for rank in gaps:
                del phases[rank]
            for c,g in zip(collectives,layout,strict=True):
                if gaps.intersection(g["members"]):
                    c.update(release_ms=None,transfer_ms=None)
        steps.append(dict(step_id=str(step),duration_ms=wall,stage="train",config=topology["version"],
                          tokens=262144*16,phases=phases,collectives=collectives))
    timestamps={}
    cursor=end_ms
    for step in reversed(steps):
        index=int(step["step_id"])
        timestamps[index]=cursor
        step["end_ms"]=cursor
        cursor-=step["duration_ms"]
        for rank,row in step["phases"].items():
            progress[rank]["values"].append([timestamps[index]/1000,row["ready_ms"]/1000])
            waits[rank]["values"].append([timestamps[index]/1000,row["blocked_ms"]/1000])
    for row in progress+waits:
        row["values"].reverse()
    history=steps[:HISTORY]
    current=steps[HISTORY:]
    incident=[int(s["step_id"]) for s in current]
    result=screen_ranks(layout,range(count),history,incident,timestamps,progress,visualization=True,pool_limit=count)
    plot=result.pop("visualization")
    add_wait_comparison(plot,result["shortlist"],layout,history,timestamps,progress,waits)
    candidates=[dict(rank=item["rank"],**topology["ranks"][item["rank"]]["binding"])
                for item in result["shortlist"]+result["additional_candidates"]]
    identity=dict(sim.JOB,cluster_id=sim.CLUSTER,namespace=sim.NAMESPACE,source="synthetic",
                  topology_version=inventory().version)
    timing=baseline(dict(identity=identity,healthy=history,steps=current),incident[-1])
    return dict(version=VERSION,identity=identity,mesh=topology,steps=steps,plot=plot,
                report=dict(rank_screening=result,candidates=candidates,step=timing),
                window=dict(created_ms=end_ms,start_ms=timestamps[HISTORY],end_ms=end_ms,
                            event_id=(state.get("events") or [{}])[-1].get("event_id","initial"),
                            scene=fault,target=state.get("target"),scenario=targets.title(fault,state.get("target"),sim.SCENES)))


def summary(data):
    report=data["report"]
    r=report["rank_screening"]
    return dict(**data["window"],expected=r["expected_ranks"],comparable=r["comparable_ranks"],
                candidates=r["candidate_count"],nodes=sorted({c["node_uid"] for c in report["candidates"]}),
                status=r["status"],step=report["step"]["status"])


def metric(name,value,labels):
    fields=",".join(k+"="+json.dumps(str(v),ensure_ascii=False) for k,v in labels.items())
    return f"{PREFIX}{name}{{{fields}}} {value}\n"


def export(data):
    info=summary(data)
    fields=dict(data["identity"],window_id=str(info["created_ms"]))
    rows=[]
    for name,labels,value in points(data["plot"],data["report"]):
        if name=="conclusion":
            when=datetime.fromtimestamp(info["created_ms"]/1000,timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            labels=dict(labels,sampled=when,scenario=info["scenario"],nodes=len(info["nodes"]),
                        step_state=info["step"],common_groups=len(data["report"]["rank_screening"]["common_shifts"]))
        rows.append(metric(name,value,dict(fields,**labels)))
    # A selector always has a valid default even in a healthy window.
    # No decision or candidate count is manufactured for the reference rank.
    shortlist=data["report"]["rank_screening"]["shortlist"]
    if shortlist:
        lead=shortlist[0]
        for pt in lead["step_evidence"]:
            for signal,key in (("实测同步前耗时","actual_ms"),("健康中位数","baseline_ms"),
                               ("筛查偏差","screening_excess_ms"),("本步阈值","threshold_ms")):
                rows.append(metric("candidate",pt[key],dict(fields,rank="auto",signal=signal,step=pt["step"])))
    else:
        from statistics import median
        reference=median(s["phases"][0]["ready_ms"] for s in data["steps"][:HISTORY])
        for s in data["steps"][HISTORY:]:
            rank=s["phases"].get(0)
            if rank:
                for name,val in (("实测同步前耗时",rank["ready_ms"]),("健康中位数",reference)):
                    rows.append(metric("candidate",val,dict(fields,rank="auto",step=s["step_id"],signal=name)))
    rows.append(metric("choice",1,dict(fields,rank="auto")))
    for candidate in shortlist:
        rows.append(metric("choice",1,dict(fields,rank=candidate["rank"])))
    for r in data["report"]["candidates"]:
        rows.append(metric("node",1,dict(fields,node=r["node_uid"],npu=r["physical_npu"],rank=r["rank"])))
    for s in data["steps"][-CURRENT:]:
        rows.append(metric("step",s["duration_ms"],dict(fields,step=s["step_id"],signal="Step 合成耗时")))
    return "".join(rows)


class Windows:
    """One immutable latest snapshot. Republish cached data sparsely, never regenerate on scrape."""
    def __init__(self, directory):
        self.path=Path(directory)/"rank-window.json.gz"
        self.lock=Lock()
        self.info=None
        self.payload=""
        self.last=None
        if self.path.exists() and sim.fabric.FULL:
            try:
                data=json.loads(gzip.decompress(self.path.read_bytes()))
                for step in data["steps"]:
                    step["phases"]={int(k):v for k,v in step["phases"].items()}
                self._restore(data)
            except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,EOFError,zlib.error):
                logging.exception("Saved Rank window unavailable; keep the admin online")

    def _restore(self,data):
        expected=dict(sim.JOB,cluster_id=sim.CLUSTER,namespace=sim.NAMESPACE,source="synthetic",
                      topology_version=inventory().version)
        if data.get("version")==VERSION and data.get("identity")==expected:
            self.info,self.payload=summary(data),export(data)

    def capture(self,control):
        with self.lock:
            with control.locked():
                state=control.read()
                stamp=int(time()*1000)
                if not state["running"]:
                    raise ValueError("请先启动千卡模拟采集")
                now=stamp/1000
                since=max(state.get("started_at") or 0, now-max(0,control.elapsed(state,now)-state.get("fault_since",0)))
                if stamp-since*1000 < CURRENT*sim.step_millis(state.get("fault","healthy")):
                    raise ValueError("当前场景不足 3 个完整模拟 Step，请稍后再试")
            data=generate(state,stamp)
            payload=export(data)
            body=gzip.compress(json.dumps(data,ensure_ascii=False,separators=(",",":")).encode(),compresslevel=1)
            with NamedTemporaryFile(dir=self.path.parent,delete=False) as tmp:
                tmp.write(body)
            Path(tmp.name).replace(self.path)
            self.info,self.payload,self.last=summary(data),payload,None
            return self.info

    def metrics(self,stamp,event_id):
        with self.lock:
            if not self.info:
                return ""
            current=metric("current",1,dict(cluster_id=sim.CLUSTER,window_id=self.info["created_ms"],
                alignment="同一场景" if self.info["event_id"]==event_id else "历史窗口 · 场景已变更"))
            if self.last is not None and 0<=stamp-self.last<900000:
                return current
            self.last=stamp
            return current+self.payload
