"""Opt-in fixture. Capture only against a disposable empty loopback ES."""
import json
import sys
from . import a3_logs, log_incident as demo
from ..src import service, log_library as lib

CAPTURE = demo.ROOT/"lab/extended-responses.json"
PERIOD = demo.WINDOW+1


def config():
    data = demo.config()
    item = data["plans"][0]
    item["plan"]["inspection_id"]="extended-logs"
    for spec in (item["plan"],item["snapshot"],item["workload"]["segments"][0]):
        spec["start_ms"] = demo.END-4*PERIOD+1
    original = item["log_scan"]["sources"]
    targets = {s["scope"]:s["targets"] for s in original}
    sources = []
    for name,(scope,_,_) in lib.FAMILIES.items():
        sources.append(dict(name=name,index=demo.INDEX,scope=scope,verified=True,targets=targets[scope],
                            library=dict(name=name,product_version="lab-v1")))
    for name,scope in lib.RETRIES.items():
        rate = dict(unit="per_request",min_count=5,min_history=3,min_peers=2,factor=3,
                    min_delta=.03,min_requests=50)
        sources.append(dict(name=name,index=demo.INDEX,scope=scope,verified=True,targets=targets[scope],
                            history_offsets_ms=[i*PERIOD for i in range(1,4)],library=dict(name=name,rate=rate)))
    item["log_scan"]=dict(revision="lab-extension",sources=sources)
    item["budget"]["es_requests"]=24
    return data


def documents():
    item = service.validate_registry(config(),"training")["extended-logs"][0]
    for src in item["log_scan"]["sources"]:
        for target in src["targets"]:
            base = dict(source="synthetic",cluster_id="lab-a3",namespace="training",log_source=src["name"],
                        **{k:v for k,v in target.items() if k!="uid"})
            base["switch_uid" if src["scope"]=="port" else "node_uid"]=target["uid"]
            if src["scope"]=="pod":
                base.update(job_uid="job-42",attempt_id="try-2")
            for offset in [0,*src.get("history_offsets_ms",[])]:
                end=demo.END-offset
                for part in (50000,150000,250000):
                    yield dict(base,kind="heartbeat",**{"@timestamp":end-part})
                for rule in src["rules"]:
                    event=dict(base,kind="log",expected=False,origin_id=rule["id"],**rule["match"],
                               **{"@timestamp":end-10000})
                    if "rate" in rule:
                        if target["uid"]!="node-d":
                            for i in range(100):
                                yield dict(base,kind="request",**{"@timestamp":end-20000-i})
                        for i in range(10 if not offset and target["uid"]=="node-a" else 1):
                            yield dict(event,origin_id=f"retry-{i}")
                    else:
                        if target["uid"] in ("node-a","sw-1"):
                            yield event
                            yield event.copy()
                        yield dict(event,code_family="wrong",origin_id="wrong-family")
                        yield dict(event,product_version="old",origin_id="old")
                        yield dict(event,action="cleared",origin_id="clear")
                        yield dict(event,expected=True,origin_id="planned")


def replay():
    responses = json.loads(CAPTURE.read_text())
    def read(source,path,fields,timeout):
        if source=="es" and "aggs" in fields:
            return responses[a3_logs.key_for(fields)]
        return demo.recorded(source,path,fields,timeout)
    return demo.replay(read,config())


if __name__=="__main__":
    if sys.argv[1:]==["--capture"]:
        a3_logs.capture(documents,config,CAPTURE)
    else:
        print(replay()[0]["log_checks"])
