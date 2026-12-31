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
from .replay_control import ReplayControl, SCENARIOS
from modules.cluster_inspection.src import log_scan, log_evidence

ES = os.getenv("SRE_SIM_ES_URL", "http://127.0.0.1:19200").rstrip("/")


def valid_channel(obj):
    from modules.cluster_view.src.inventory import inventory
    return obj in inventory().dual.links


class Control(ReplayControl):
    run_id = sim.JOB["run_id"]
    faults = {**sim.SCENES, **targets.EXTRA, **SCENARIOS}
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
        if seconds is not None and (type(seconds) is not int or seconds not in (5, 60)):
            raise ValueError("采集间隔只支持 5 或 60 秒")
        with self.locked():
            state = self.read()
            if seconds is not None:
                self.write(self.state_file, dict(state, pc_interval=seconds))
            # Never silently upgrade an old 10-second setting to higher PC load.
            return seconds or (5 if state.get("pc_interval")==5 else 60)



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
            for module,action in ((prev,"recovered"),(next_,"removed")):
                if not module or not module.module or i not in module.nodes:
                    continue
                if (before if action=="recovered" else after)!="module-down":
                    continue
                yield f'optic-{action}-'+e["event_id"],dict(common,kind="a3_resource_event",node_uid=node,
                    component="RoCE-optic",action=action,
                    severity="WARNING" if action=="removed" else "INFO",
                    body=f"{module.module} shared 400G module / 2 x 200G",scenario=after)
            if before in sim.LINK_DOWN:
                endpoints=prev.affected if prev else (sim.fabric.access()[i,0],)
                for index,endpoint in enumerate(endpoints):
                    port=next(t for s in sim.sources(e.get("previous_target")) if s["name"]=="network" for t in s["targets"]
                              if (t["uid"],t["port"])==endpoint.identity)
                    yield f'up-{index}-'+e["event_id"],dict(common,kind="log",action="up",expected=False,template="link-state",
                        log_source="network",origin_id=e["event_id"],switch_uid=port["uid"],
                        **{k:v for k,v in port.items() if k!="uid"})
            if next_ and next_.rail and after=="roce-link":
                port=next_.affected[0]
                entry=next(t for src in sim.sources(next_.obj) if src["name"]=="network"
                           for t in src["targets"] if (t["uid"],t["port"])==port.identity)
                yield "switch-"+e["event_id"],dict(common,kind="log",log_source="network",node_uid=sim.NODES[i],
                    origin_id=e["event_id"],template="hccl-rail-switch",component="HCCL",action="switch",
                    expected=False,switch_uid=port.device,**{k:v for k,v in entry.items() if k!="uid"})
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
        self.width_lock = Lock()
        self.warmup_lock = Lock()
        self.warmup = None
        self.width_stamp = 0
        self.reduced_since = {}
        self.results = inspection_results.Results(directory)
        self.rank_windows=None
        if sim.fabric.FULL:
            from .rank_window import Windows
            self.rank_windows=Windows(directory)

    def observe_warmup(self, stamp, interval, fault, target):
        """Count generated healthy samples, not wall time since clicking Start."""
        with self.warmup_lock:
            if interval!=5 or fault!="healthy":
                self.warmup=None
                return
            prev=self.warmup
            if not prev or prev[0]!=target or stamp-prev[2]>12000:
                self.warmup=(target,stamp,stamp,1)
            elif stamp-prev[2]>=4000:
                self.warmup=(target,prev[1],stamp,prev[3]+1)

    def sampling_status(self):
        interval=self.control.pc_interval()
        with self.warmup_lock:
            prev=self.warmup
            if interval!=5 or not prev or time()*1000-prev[2]>12000:
                return dict(interval=interval,healthy_samples=0,warmup_seconds=0)
            return dict(interval=interval,healthy_samples=prev[3],warmup_seconds=(prev[2]-prev[1])//1000)

    def set_interval(self, seconds):
        if seconds is None:
            raise ValueError("请选择采集周期")
        before=self.control.pc_interval()
        if self.control.pc_interval(seconds)!=before:
            with self.warmup_lock:
                self.warmup=None

    def width_metrics(self, stamp, reduced, interval):
        # Count the uninterrupted observed interval, never the injection clock.
        with self.width_lock:
            if stamp < self.width_stamp:
                return ""
            if stamp-self.width_stamp > interval*1500:
                self.reduced_since.clear()
            self.width_stamp=stamp
            self.reduced_since={k:self.reduced_since.get(k,stamp) for k in reduced}
            return "".join(k.replace("electrical_lane_width","reduced_width_seconds",1)
                           +f" {(stamp-first)/1000}\n" for k,first in self.reduced_since.items())

    def basic_metrics(self):
        if not sim.fabric.FULL:
            return b""
        with self.control.locked():
            state=self.control.read()
        if not state["running"]:
            return b""
        return sim.basic_die_metrics(time(),state.get("fault","healthy"),state.get("target")).encode()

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
        reduced=set()
        body = sim.render(elapsed, fault, durations, counts, stamp, target, widths=reduced)
        interval = self.control.pc_interval() if os.getenv("SRE_ADMIN_PC_SAMPLING")=="1" else 5
        body += self.width_metrics(stamp, reduced, interval)
        body += inspection_results.line("electrical_nominal_lanes",sim.NOMINAL_LANES)
        body += inspection_results.line("sample_seconds",stamp/1000)
        body += inspection_results.line("scrape_interval_seconds",interval)
        self.observe_warmup(stamp,interval,fault,target)
        if target:
            from modules.cluster_view.src import sampling
            with self.control.locked():
                sampling.record(self.control.directory, stamp, target)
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
                + inspection_results.live_labels(fault,target) + exported
                + (self.rank_windows.metrics(stamp,(events or [{}])[-1].get("event_id","initial")) if self.rank_windows else "")).encode()

    def update(self, action, data):
        if action == "sim-inject":
            fault = data.get("fault")
            if not isinstance(fault, str) or (fault not in sim.SCENES and
                    not (self.rank_windows and fault in SCENARIOS) and
                    not (data.get("target") and fault in targets.EXTRA)):
                raise ValueError("请选择巡检模拟场景")
            target = data.get("target")
            if target is not None:
                targets.validate(target,fault,data.get("version"))
            state = self.control.inject(fault,target=target,title=targets.title(fault,target,sim.SCENES))
        else:
            state = self.control.status({"sim-status": None, "sim-start": True, "sim-stop": False}[action])
        if action in ("sim-inject","sim-stop"):
            with self.warmup_lock:
                self.warmup=None
        if action=="sim-stop":
            with self.width_lock:
                self.reduced_since.clear()
        recent = self.control.read().get("events", [])[-8:]
        target=self.control.read().get("target")
        scenes=dict(sim.SCENES)
        if self.rank_windows:
            scenes.update(SCENARIOS)
            state["rank_window"]=self.rank_windows.info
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
            from modules.cluster_view.src import sampling
            selected = sampling.window(self.control.directory, end-seconds*1000, end)
            config = sim.registry(end, seconds, int(os.getenv("SIM_PROM_ID", "2")),
                                  int(os.getenv("SIM_ES_ID", "4")),target=selected)
            _, html = inspect_live.run(config, end, "root",
                                       publish=self.results.save if seconds==150 else None)
            return html
        except Exception as exc:
            logging.exception("Inspection failed")
            raise RuntimeError("报告生成失败，请核对本机夜莺服务与演示数据源 ID") from exc
        finally:
            self.report_lock.release()
