"""One frozen synthetic incident, using the existing ES capture and three authorized alert events."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import log_incident
from ..src import alerts, rules, service

END = log_incident.END
START = END//1000 - 300


def config():
    data = log_incident.config()
    item = data["plans"][0]
    item["workflow"].update(rule_id="100", automation_user="operator")
    disk = dict(node_uid="node-a", device="data0")
    plan = item["plan"]
    plan["inspection_id"] = "joint-incident"
    plan["groups"].append(dict(inventory=[disk], metrics=[rules.READ_TIME, rules.READS]))
    item["snapshot"]["capabilities"]["disk"] = [rules.READ_TIME, rules.READS]
    item["snapshot"]["assets"].append(dict(profile="disk", labels=disk))
    plan.update(max_gap_ms=15000, policy=dict(revision="joint-demo",
        thresholds={rules.READ_TIME:dict(op="gt",limit=.025,consecutive=1),
                    rules.SWITCH_COUNTER:dict(op="gt",limit=0,consecutive=1)},
        alert_rules={rules.READ_TIME:[dict(source=log_incident.SOURCE,rule_id=100)]}))
    return data


def readings(*args):
    response = log_incident.recorded(*args)
    for series in response.get("data",{}).get("result",[]):
        name = series["metric"]["__name__"]
        if name in (rules.READ_TIME,rules.READS):
            delta = 5 if name == rules.READ_TIME else 100
            series["values"] = [[START+10+i*15,str(i*delta)] for i in range(20)]
        else:
            series["values"] = [[END//1000-30+i*15,"1" if name == rules.CHIP else "0"] for i in range(3)]
    return response


def event_rows(now=END//1000, cluster="lab-a3", group=7):
    def event(key, number, start, tags, end=None):
        return dict(group_id=group,datasource_id=9,id=number,rule_id=number,hash=key,rule_name=key,
                    severity=2,first_trigger_time=start,trigger_time=start,last_eval_time=end or now,
                    is_recovered=int(end is not None), recover_time=end or 0,tags=["cluster_id="+cluster,*tags])
    a = event("storage",100,now-290,["node_uid=node-a","device=data0"])
    c = event("other-job",200,now-260,["node_uid=node-c","job_uid=job-other","attempt_id=try-1"])
    switch = event("port",300,now-600,["switch_uid=sw-1","port=p1"],now-240)
    return [c,a],[dict(a,id=101),switch]


def alert_query(endpoint,path,params,timeout):
    active,past=event_rows()
    data=active if path==alerts.PATHS["active"] else past
    return dict(err="",dat=dict(total=len(data),list=data))


def callback():
    return dict(rule_id=100,trigger_time=END//1000,first_trigger_time=START+10,
                hash="storage",tags_map={"cluster_id":"lab-a3"},is_recovered=False)


def replay(data=None, fetch=readings, alert_fetch=alert_query):
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        registry=root/"registry.json"
        registry.write_text(json.dumps(data or config()))
        api=service.Inspections(root/"state","training",registry,fetch=fetch,alert_fetch=alert_fetch,
                                clock=lambda:END/1000)
        try:
            task=api.submit_alert(callback())["task_id"]
            assert api.submit_alert(callback())["task_id"] == task
        finally:
            api.close()
        def read(tool,**kwargs):
            return api.call(tool,dict(task_id=task,**kwargs),"operator")
        result=read(service.DIAGNOSIS)
        assert result["state"]=="completed",result
        info=result["joint"]
        groups=[read(service.EVIDENCE,ref="joint",position=i)["evidence"] for i in range(info["groups"])]
        html=api.report(task,"operator").decode().replace(task,"joint-demo")
        return info,groups,html


if __name__=="__main__":
    info,groups,_=replay()
    print(json.dumps(info,ensure_ascii=False))
    for group in groups:
        print(group["entity"],group["relation"],group["alert"],[r["ref"] for r in group["evidence"]])
