"""Run from repository root with python3 -m modules.simulation.src.xing_replay."""
import json
import sqlite3
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time

from modules.step_trace.lab.xing.xing_trace import diagnose, parents

CASES = "normal compute input workload network missing clock hidden tail update no_alarm mixed".split()
PREFIX = "sre_xing_lab_"


def window(case, step, target=0):
    rows = []
    for i in range(4):
        local = i == target
        data = 10 + 40 * (local and case in ("input", "mixed"))
        ready = data + 50 + 40 * (local and case in ("compute","workload","no_alarm","mixed"))
        rows.append(dict(rank=i, node=f"host-{i}", rs=f"RS{i//2}", ar=f"AR{i%2}",
                         attempt=1, segment="bucket0", step=step, input=data, ready=ready,
                         work=2 if local and case=="workload" else 1,
                         device_alarm=local and case in ("compute","mixed"),
                         aligned=case!="clock", tail_end=ready+15+50*(local and case=="tail")))
    for r in rows:
        last = max(p["ready"] for p in parents(rows,r,"rs"))
        extra = {"network": 40, "hidden": 4}.get(case,0) if r["rs"]==rows[target]["rs"] else 0
        r["rs_end"] = last+10+extra
        r["join"] = max(r["tail_end"],r["rs_end"])
    for r in rows:
        r["ar_end"] = max(p["join"] for p in parents(rows,r,"ar"))+10
        r["end"] = r["ar_end"]+5+40*(case=="update" and r["rank"]==target)
    return rows[:-1] if case=="missing" else rows


def replay():
    baseline = [window("normal",i) for i in range(3)]
    lines = []
    for case in CASES:
        sample = [window(case,i) for i in range(3,6)]
        verdict, scope = diagnose(baseline,sample)
        print(case, verdict, scope)
        rows = sample[-1]
        complete = len(rows)==4 and all(r["aligned"] for r in rows)
        duration = max(r["end"] for r in rows) if complete else -1
        lines.append(f'{PREFIX}decision_ms{{scenario="{case}",verdict="{verdict}",scope="{scope}"}} {duration}')
        if complete:
            for r in rows:
                for group,key in (("rs","ready"),("ar","join")):
                    wait = max(p[key] for p in parents(rows,r,group))-r[key]
                    for kind,value in (("到达",r[key]),("早到差",wait),("结束",r[group+"_end"])):
                        lines.append(f'{PREFIX}trace_ms{{scenario="{case}",rank="{r["rank"]}",collective="{r[group]}",kind="{kind}"}} {value}')
    return lines


def install(lines):
    from modules.topology.src.n9e_server_dashboard import evidence_table
    root = Path(".sre-demo")
    path = root/"metrics/metrics"
    original = path.read_text()
    keep = [line for line in original.splitlines() if not line.startswith(PREFIX)]
    with NamedTemporaryFile(mode="w",dir=path.parent,delete=False) as f:
        f.write("\n".join(keep+lines)+"\n")
    temp = Path(f.name)
    temp.chmod(path.stat().st_mode)
    if path.read_text()!=original:
        temp.unlink()
        raise RuntimeError("metrics changed, retry")
    temp.replace(path)
    db = sqlite3.connect(f"file:{root}/n9e.db?mode=rw",uri=True)
    source, = db.execute("select id from datasource where identifier='sre-demo-prometheus'").fetchone()
    panels = [
        evidence_table("xing-results","模拟场景 · 末步耗时（-1 表示不可用）",PREFIX+"decision_ms",
                       dict(scenario="场景",verdict="结论",scope="范围",value="ms"),"scenario",0,12,"仅供回放，禁止驱逐"),
        evidence_table("xing-trace","计算拖尾 · 两级通信传播（ms）",PREFIX+'trace_ms{scenario="compute"}',
                       dict(rank="Rank",collective="组",kind="事件",value="ms"),"collective",12,19,"早到差是模拟到达差，不是真实通信等待时长")]
    for panel in panels:
        panel["datasourceValue"] = source
    payload = json.dumps(dict(version="3.0.0",panels=panels,var=[],links=[]),ensure_ascii=False)
    ident = "sre-xing-lab-v1"
    now = int(time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("select id,group_id,create_by from board where ident=?",(ident,)).fetchone()
        if row:
            board, group, owner = row
            if (group,owner)!=(1,"xing-lab"):
                raise ValueError("unrelated board")
            db.execute("update board set update_at=? where id=?",(now,board))
        else:
            board = db.execute("""insert into board(group_id,name,ident,tags,public,create_at,update_at,create_by,update_by)
                values(1,'Xing4.1 · 跨组等待模拟',?,'SREAgent',0,?,?,'xing-lab','xing-lab')""",(ident,now,now)).lastrowid
        db.execute("insert into board_payload(id,payload) values (?,?) on conflict(id) do update set payload=excluded.payload",(board,payload))
    print("/dashboards/",board,sep="")


if __name__ == "__main__":
    metrics = replay()
    if sys.argv[1:] == ["--install-demo"]:
        install(metrics)
