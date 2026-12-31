"""Local-only incident simulation. The only write target is the dedicated synthetic ES index."""
from datetime import datetime
from functools import lru_cache
import logging
import json
import os
from pathlib import Path
from threading import Lock
from time import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import inspection_data as sim, inspect_live, inspection_results, targets
from .replay_control import ReplayControl
from modules.cluster_inspection.src import log_scan, log_evidence

ES = os.getenv("SRE_SIM_ES_URL", "http://127.0.0.1:19200").rstrip("/")


def valid_channel(obj):
    from modules.cluster_view.src.inventory import inventory
    return obj in inventory().dual.links


class Control(ReplayControl):
    faults = sim.SCENES
    _key = staticmethod(targets.token)

    def read(self):
        # A rewired demo may retain duration counters and events for retired ports.
        # Never rebind an obsolete key to a new physical endpoint.
        state = super().read()
        def retired(obj):
            return bool(obj and "/die-" in obj and "|" in obj and not valid_channel(obj))
        if retired(state.get("target")):
            state.update(fault="healthy", target=None)
        for field in ("fault_seconds","occurrences"):
            if field in state:
                state[field]={k:v for k,v in state[field].items() if not retired(k.partition(targets.SEP)[2])}
        for event in state.get("events",[]):
            for key,prefix in (("target",""),("previous_target","previous_")):
                if retired(event.get(key)):
                    event.update({key:None,prefix+"fault":"healthy"})
        return state

    def pc_interval(self, seconds=None):
        """Persist a workstation-only scrape interval alongside the original controls."""
        if seconds is not None and (type(seconds) is not int or seconds not in (10, 60)):
            raise ValueError("采集间隔只支持 10 或 60 秒")
        with self.locked():
            state = self.read()
            if seconds is not None:
                self.write(self.state_file, dict(state, pc_interval=seconds))
            return seconds or state.get("pc_interval", 60)



@lru_cache(maxsize=1)
def target_slots():
    return {src["name"]:{(t["uid"],t.get("port")):i for i,t in enumerate(src["targets"])}
            for src in sim.sources()}


def documents(stamp,fault,events, *, history=False,target=None):
    focus=targets.resolve(target) if target else None
    # Rotating five-second slots bound the volume for heartbeat and request streams.
    slot=stamp//5000
    for src in sim.sources(target):
        rate = any("rate" in rule for rule in src["rules"])
        # A 15 minute card reads three hourly baselines. Retain just over 3h15
        # for those sources, and one hour for the high-volume point events.
        slots = 2520 if rate else 720
        for i,t in enumerate(src["targets"]):
            if src["scope"]=="port":
                if focus:
                    case=fault if any(p.identity==(t["uid"],t["port"]) for p in focus.affected) else "healthy"
                else:
                    port=sim.fabric.event_ports()[i]
                    case=fault if sim.fabric.hit(port,fault) else "healthy"
            else:
                node_index=sim.NODES.index(t["uid"])
                case=(fault if node_index in focus.nodes else "healthy") if focus else sim.local(fault,node_index)
            base=dict(cluster_id=sim.CLUSTER,source="synthetic",namespace=sim.NAMESPACE,
                      log_source=src["name"],**{k:v for k,v in t.items() if k!="uid"})
            base[log_scan.SCOPE[src["scope"]]]=t["uid"]
            if src["scope"]=="pod":
                base.update(sim.JOB)
            # Stable document keys even when supplemental targets are inserted.
            position=target_slots()[src["name"]].get((t["uid"],t.get("port")))
            if position is None:
                position=t["uid"]+"-"+t.get("port","")
            uid=f'{src["name"]}-{position}-{slot%slots}'
            yield uid+"-beat",dict(base,kind="heartbeat",**{"@timestamp":stamp})
            if rate:
                yield uid+"-request",dict(base,kind="request",origin_id=f"request-{slot}",**{"@timestamp":stamp})
            if history:
                continue
            for r in src["rules"]:
                if r["id"] not in sim.EVENTS.get(case,"").split():
                    continue
                match=r["match"].copy()
                if "message" in match:
                    match["body"]=match.pop("message")+" on nvme0n1"
                match.setdefault("action","raise")
                # Retries are independent events. Repeated fault messages share their original identity.
                origin=str(slot) if "rate" in r else events[-1]["event_id"]
                key=r["id"]
                yield uid+"-"+key,dict(base,kind="log",origin_id=f"{key}-{origin}",expected=False,
                                      **match,**{"@timestamp":stamp})
    for e in events:
        at=int(datetime.fromisoformat(e["@timestamp"]).timestamp()*1000)
        if not 0<=stamp-at<=60000:
            continue
        prev=targets.resolve(e["previous_target"]) if e.get("previous_target") else None
        next_=targets.resolve(e["target"]) if e.get("target") else None
        for i,node in enumerate(sim.NODES):
            before=(e["previous_fault"] if i in prev.nodes else "healthy") if prev else sim.local(e["previous_fault"],i)
            after=(e["fault"] if i in next_.nodes else "healthy") if next_ else sim.local(e["fault"],i)
            if before==after and (before=="healthy" or prev==next_):
                continue
            common=dict(cluster_id=sim.CLUSTER,namespace=sim.NAMESPACE,source="synthetic",
                        **{"@timestamp":e["@timestamp"]})
            if before=="roce-link":
                direct=prev.affected[0] if prev else sim.fabric.access()[i,0]
                port=next(t for s in sim.sources(e.get("previous_target")) if s["name"]=="network" for t in s["targets"]
                          if (t["uid"],t["port"])==direct.identity)
                yield "up-"+e["event_id"],dict(common,kind="log",action="up",expected=False,template="link-state",
                    log_source="network",origin_id=e["event_id"],switch_uid=port["uid"],
                    **{k:v for k,v in port.items() if k!="uid"})
            if next_ and next_.rail and after=="roce-link":
                for k,die in enumerate(next_.rail[::2]):
                    host=die.split("/")[0]
                    yield f'rail-{k}-{e["event_id"]}',dict(common,kind="a3_resource_event",
                        node_uid=sim.NODES[sim.fabric.HOSTS.index(host)],component="HCCL",
                        severity="INFO",action="switch",scenario="rail-switch",
                        body=f"synthetic HCCL rail switch {die} -> {next_.rail[2*k+1]}")
            yield f'change-{i}-{e["event_id"]}',dict(common,kind="a3_resource_event",node_uid=node,
                  component="simulation",severity="INFO" if after=="healthy" else "WARNING",
                  action="recovered" if after=="healthy" else "raise",scenario=after,previous=before)


def send(path,body,method="POST"):
    content="application/x-ndjson" if "_bulk" in path else "application/json"
    req=Request(ES+"/"+sim.INDEX+path,data=body.encode(),headers={"Content-Type":content},method=method)
    with urlopen(req,timeout=3) as resp:
        return json.load(resp)


def initialize():
    keys=set(log_scan.FIELDS)|set(log_evidence.FIELDS)|{"run_id","scenario","previous"}
    props={k:dict(type="keyword") for k in keys}
    props.update({"@timestamp":dict(type="date"),"expected":dict(type="boolean"),"body":dict(type="text")})
    try:
        send("",json.dumps(dict(settings=dict(number_of_replicas=0),
                                mappings=dict(dynamic="strict",properties=props))),"PUT")
    except HTTPError as e:
        if e.code!=400 or json.load(e)["error"]["type"]!="resource_already_exists_exception":
            raise


class Publisher:
    def __init__(self):
        self.last=None
        self.lock=Lock()
        self.ready=False

    def write(self,stamp,fault,events,target=None):
        with self.lock:
            if not self.ready:
                initialize()
                self.ready=True
            token=(stamp//5000,events[-1]["event_id"] if events else "")
            if self.last==token:
                return
            payload="".join(json.dumps({"index":{"_id":k}})+"\n"+json.dumps(v)+"\n"
                            for k,v in documents(stamp,fault,events,target=target))
            if send("/_bulk",payload)["errors"]:
                raise ValueError("ES rejected simulation records")
            self.last=token


class InspectionSimulation:
    """Owned by the local demo admin. Reuse the original persistent control volume."""

    def __init__(self, directory, *, autostart=True):
        self.control = Control(directory)
        if autostart and not self.control.state_file.exists():
            self.control.status(True)
        self.publisher = Publisher()
        self.report_lock = Lock()
        self.results = inspection_results.Results(directory)

    def metrics(self):
        with self.control.locked():
            state = self.control.live_state()
            saved = self.control.read()
            counts = saved.get("occurrences", {})
            target = saved.get("target")
        if not state:
            return b""
        elapsed, fault, durations, events = state
        stamp = int(time()*1000)
        body = sim.render(elapsed, fault, durations, counts, stamp, target)
        try:
            self.publisher.write(stamp, fault, events, target)
            ok = 1
        except (OSError, ValueError, KeyError):
            logging.exception("Simulation event delivery failed")
            ok = 0
        try:
            exported = self.results.metrics()
        except Exception:
            logging.exception("Dashboard result projection failed")
            exported = inspection_results.line("last_run_ok",0)
        return (body + f"sre_inspection_log_delivery_ok {ok}\n" + inspection_results.line("delivery",ok)
                + inspection_results.live_labels(fault,target) + exported).encode()

    def update(self, action, data):
        if action == "sim-inject":
            fault = data.get("fault")
            if not isinstance(fault, str) or fault not in sim.SCENES:
                raise ValueError("请选择巡检模拟场景")
            target = data.get("target")
            if target is not None:
                targets.validate(target,fault,data.get("version"))
            state = self.control.inject(fault,target=target,title=targets.title(fault,target,sim.SCENES))
        else:
            state = self.control.status({"sim-status": None, "sim-start": True, "sim-stop": False}[action])
        recent = self.control.read().get("events", [])[-8:]
        target=self.control.read().get("target")
        scenes=dict(sim.SCENES)
        if target:
            scenes[state["fault"]]=targets.title(state["fault"],target,sim.SCENES)+" · "+target
        return dict(state, scenes=scenes, events=[
            {"time": e["@timestamp"], "message": e["message"]} for e in reversed(recent)])

    def report(self, seconds):
        if type(seconds) is not int or seconds not in (30, 150):
            raise ValueError("报告窗口仅支持 30 秒或 150 秒")
        if not self.report_lock.acquire(blocking=False):
            raise FileExistsError("正在生成另一份巡检报告，请稍后重试")
        try:
            end = int(time()*1000) - 4000
            config = sim.registry(end, seconds, int(os.getenv("SIM_PROM_ID", "2")),
                                  int(os.getenv("SIM_ES_ID", "4")),target=self.control.read().get("target"))
            _, html = inspect_live.run(config, end, "root",
                                       publish=self.results.save if seconds==150 else None)
            return html
        except Exception as exc:
            logging.exception("Inspection failed")
            raise RuntimeError("报告生成失败，请核对本机夜莺服务与演示数据源 ID") from exc
        finally:
            self.report_lock.release()
