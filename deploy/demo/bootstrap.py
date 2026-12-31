"""Idempotent seed for a dedicated, newly created demo volume only."""
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.request import Request, urlopen

from modules.simulation.src import assistant_registry, inspection_live
from modules.topology.src import n9e_scale

BASE = "http://nightingale:17086/api/n9e"
CONFIG = Path("/config")
DB = "/n9e/n9e.db"


def request(url, data=None, token=None):
    headers = {"Content-Type":"application/json"}
    if token:
        headers["Authorization"] = "Bearer "+token
    req = Request(url, json.dumps(data).encode() if data is not None else None, headers)
    with urlopen(req,timeout=15) as reply:
        body = json.load(reply)
    if body.get("err") or body.get("error"):
        raise RuntimeError(str(body.get("err") or body.get("error"))[:150])
    return body["data"] if "error" in body else body.get("dat", body)


def wait(url):
    print(f"[init] 等待 {url}",flush=True)
    for attempt in range(120):
        try:
            with urlopen(url, timeout=4) as r:
                if r.status==200:
                    print(f"[init] 已就绪 {url}",flush=True)
                    return
        except OSError as error:
            if attempt%5==0:
                print(f"[init] {url} 第 {attempt+1}/120 次未就绪 · {type(error).__name__} {getattr(error,'code','')}",flush=True)
        time.sleep(2)
    raise TimeoutError(url)


def save(path, obj):
    temp=path.with_suffix(".new")
    temp.write_text(json.dumps(obj,ensure_ascii=False))
    temp.replace(path)


def seed():
    token = request(BASE+"/auth/login",dict(username="root",password="root.2020"))["access_token"]
    def api(path, data=None):
        return request(BASE+path, data, token)
    ids={row["name"]:row["id"] for row in api("/datasource/list",{})}
    for name, kind, address in [
        ("sre-demo-prometheus","prometheus","http://prometheus:9090"),
        ("sre-demo-elasticsearch","elasticsearch","http://elasticsearch:9200")]:
        if name in ids:
            continue
        prom = kind=="prometheus"
        settings={"prometheus.cluster_name":"default"} if prom else {
            "es.nodes":[address],"es.timeout":5000,"es.version":"8.15.5","es.cluster_name":"demo"}
        api("/datasource/upsert", dict(name=name,identifier=name,plugin_type=kind,
            category="timeseries" if prom else "logging",http=dict(url=address,timeout=5000),settings=settings))
        ids={row["name"]:row["id"] for row in api("/datasource/list",{})}
    if not api("/ai-llm-configs"):
        api("/ai-llm-configs",dict(name="离线演示（规则脚本）",api_type="openai",
            api_url="http://offline-model:8000/v1/chat/completions",api_key="demo-only",model="sre-demo-script",
            enabled=True,is_default=True))
    return dict(prom=ids["sre-demo-prometheus"],es=ids["sre-demo-elasticsearch"])


def boards(db, ids):
    host=os.environ["DEMO_WEB_HOST"]
    port=int(os.environ["ADMIN_PORT"])
    if not re.fullmatch(r"[a-zA-Z0-9.-]+",host) or not 0<port<65536:
        raise ValueError("invalid public host or admin port")
    configs=n9e_scale.build(ids["prom"],port)
    names=n9e_scale.NAMES
    with db:
        db.execute("BEGIN IMMEDIATE")
        for key, board in configs.items():
            ident=n9e_scale.IDENTS[key]
            record=db.execute("SELECT ident,group_id FROM board WHERE id=?",(key,)).fetchone()
            if record and record!=(ident,1):
                raise RuntimeError("Cannot install over a non-demo board")
            stamp=int(time.time())
            if not record:
                db.execute("""INSERT INTO board(id,group_id,name,ident,tags,public,create_at,update_at,create_by,update_by)
                           VALUES (?,1,?,?,'SREAgent',0,?,?,'sre-demo','sre-demo')""",(key,names[key],ident,stamp,stamp))
            else:
                db.execute("UPDATE board SET update_at=?,name=? WHERE id=?",(stamp,names[key],key))
            payload=json.dumps(board,ensure_ascii=False).replace(f"http://127.0.0.1:{port}",f"http://{host}:{port}")
            db.execute("INSERT INTO board_payload(id,payload) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                       (key,payload))


def seed_history():
    """Only on a fresh installation. No fake incidents, inspection results or live metrics."""
    inspection_live.initialize()
    now=int(time.time())//5*5000
    templates=list(inspection_live.documents(now,"healthy",[],history=True))
    rate_sources={uid.rsplit("-",2)[0] for uid,doc in templates if doc["kind"]=="request"}
    events=[]
    written=0
    def flush():
        nonlocal written
        payload="".join(events)
        result=inspection_live.send("/_bulk",payload)
        if result["errors"]:
            raise RuntimeError("Synthetic ES history rejected")
        written+=len(events)
        if written%20000==0 or len(events)<2000:
            print(f"[init] 已写入 {written:,} 条模拟历史记录",flush=True)
        events.clear()
    # Seed rate denominators every ten seconds; heartbeat every minute.
    # The live publisher replaces the same five-second ring slots as time advances.
    for age in range(0,200*60,10):
        stamp=now-age*1000
        slot=stamp//5000
        for uid,doc in templates:
            is_request = doc["kind"]=="request"
            if not is_request and age%60:
                continue
            prefix,_,kind=uid.rsplit("-",2)
            rate=prefix in rate_sources
            if not rate and age>=1200:
                continue
            ident=f"{prefix}-{slot%(2520 if rate else 720)}-{kind}"
            row=dict(doc, **{"@timestamp":stamp})
            if is_request:
                row["origin_id"]=f"request-{slot}"
            events.append(json.dumps({"index":{"_id":ident}})+"\n"+json.dumps(row)+"\n")
            if len(events)>=2000:
                flush()
    if events:
        flush()


def migrate_demo(config, db):
    """Upgrade the bundled synthetic plan and its node board without reseeding."""
    registry=config/"registry.json"
    if registry.exists():
        data=json.loads(registry.read_text())
        changed=False
        for item in data["plans"]:
            plan=item["plan"]
            if (plan["source"],plan["cluster_id"],plan["inspection_id"]) != (
                    "synthetic","synthetic-a3-1024","a3-inspection"):
                continue
            sources=item.get("log_scan",{}).get("sources",[])
            keep=[src for src in sources if src["name"] not in {"bmc.sel","bmc.current"}]
            if len(keep)!=len(sources):
                sources[:]=keep
                changed=True
        if changed:
            backup=config/"registry-before-inband.json"
            if not backup.exists():
                save(backup,json.loads(registry.read_text()))
            save(registry,data)
    with db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("""SELECT payload FROM board_payload JOIN board USING(id)
                          WHERE id=12 AND ident='sreagent-inspection-node' AND group_id=1""").fetchone()
        if not row:
            return
        board=json.loads(row[0])
        before=json.dumps(board,ensure_ascii=False)
        for panel in board.get("panels",[]):
            if panel.get("id")=="host-binding":
                columns=panel.get("custom",{}).get("columns",[])
                if "management" in columns:
                    columns.remove("management")
                for transform in panel.get("transformations",[]):
                    transform.get("options",{}).get("renameByName",{}).pop("management",None)
        after=json.dumps(board,ensure_ascii=False).replace("　｜　带外维护通过 BMC","")
        if after!=before:
            db.execute("UPDATE board_payload SET payload=? WHERE id=12",(after,))
            db.execute("UPDATE board SET update_at=? WHERE id=12",(int(time.time()),))


def main():
    wait("http://nightingale:17086/")
    wait("http://elasticsearch:9200/")
    wait("http://prometheus:9090/-/ready")
    marker=CONFIG/"demo.json"
    first=not marker.exists()
    ids=seed() if first else json.loads(marker.read_text())
    public=[os.environ["DEMO_WEB_HOST"],os.environ["ADMIN_PORT"]]
    print("Demo datasource IDs:", {k:ids[k] for k in ("prom","es")})
    with sqlite3.connect(DB,timeout=30) as db:
        if not db.execute("SELECT 1 FROM busi_group WHERE id=1").fetchone():
            raise RuntimeError("Empty demo business group")
        if first or ids.get("public")!=public or ids.get("dashboard_revision")!=8:
            boards(db,ids)
        if not first and not ids.get("inband"):
            migrate_demo(CONFIG,db)
        ids["inband"]=True
        if not first and not ids.get("rank1024"):
            with db:
                db.execute("""UPDATE alert_rule SET disabled=1,update_at=?
                    WHERE group_id=1 AND update_by='sre-a3-live' AND disabled=0
                      AND name='训练作业连续变慢（模拟）'
                      AND rule_config LIKE '%sre_sim_a3_live_diagnosis_current_duration_seconds%'
                      AND rule_config LIKE '%a3-live%'""",(int(time.time()),))
        ids["rank1024"]=True
        ids["dashboard_revision"]=8
    if not (CONFIG/"registry.json").exists():
        save(CONFIG/"registry.json",assistant_registry.build(ids["prom"],ids["es"]))
    if first:
        print("Preparing synthetic heartbeat and request history")
        seed_history()
    ids["public"]=public
    save(marker,ids)
    print("A3 demo ready. Six dashboards installed. No inspection started.")


if __name__=="__main__":
    main()
