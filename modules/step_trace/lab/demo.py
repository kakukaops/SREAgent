"""Install and check a dedicated local Nightingale demonstration board."""
import argparse
import json
import sqlite3
from tempfile import NamedTemporaryFile
from time import time
from urllib.parse import urlencode
from urllib.request import urlopen

from modules.topology.src.n9e_server_dashboard import evidence_table
from .replay import DEFAULT
from .model import check
from .simulate import CASES

PREFIX = "sre_step_dag_demo_"
IDENT = "sre-step-dag-v1"
SLOW = PREFIX+"delta_ms > 10"


def values(results):
    check(set(results) == set(CASES), "case list")
    for name, r in results.items():
        label = f'scenario="{name}"'
        yield f'{PREFIX}decision{{{label},verdict={json.dumps(r["verdict"], ensure_ascii=False)}}} 1'
        for key in ("step_ms", "wait_ms", "delta_ms"):
            if key in r:
                yield f'{PREFIX}{key}{{{label}}} {r[key]}'


def panels(source):
    data = [("decision", "回放结论 · 1 表示有记录", "记录", 12),
            ("step_ms", "更新耗时", "ms", 10),
            ("wait_ms", "最大暴露等待", "ms", 10),
            ("slow", "慢步告警预览 · 增量超过 10 ms", "增量 ms", 9)]
    board = []
    y = 0
    for key, title, unit, h in data:
        fields = {"scenario": "模拟场景", "value": unit}
        if key == "decision":
            fields["verdict"] = "结论"
        panel = evidence_table("dag-"+key, title, SLOW if key == "slow" else PREFIX+key,
                               fields, "scenario", y, h, "合成末步快照，缺证据不填零。仅供演示。")
        panel["datasourceValue"] = source
        board.append(panel)
        y += h
    return board


def install(db, results):
    path = DEFAULT.parent / "metrics/metrics"
    original = path.read_text()
    keep = [line for line in original.splitlines() if not line.startswith(PREFIX)]
    source, = db.execute("select id from datasource where identifier='sre-demo-prometheus' "
                         "and plugin_type='prometheus'").fetchone()
    payload = json.dumps(dict(version="3.0.0", panels=panels(source), var=[], links=[]),
                         ensure_ascii=False)
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("select id,group_id,create_by from board where ident=?", (IDENT,)).fetchone()
        now = int(time())
        if row:
            check(row[1:] == (1, "dag-demo"), "board ownership")
            board = row[0]
            db.execute("update board set update_at=? where id=?", (now, board))
        else:
            board = db.execute("""insert into board(group_id,name,ident,tags,public,create_at,
                update_at,create_by,update_by) values(1,'Xing4.1 · Step DAG 回放',?,'SREAgent',
                0,?,?,'dag-demo','dag-demo')""", (IDENT, now, now)).lastrowid
        db.execute("""insert into board_payload(id,payload) values (?,?)
            on conflict(id) do update set payload=excluded.payload""", (board, payload))
        body = "\n".join(keep+list(values(results)))+"\n"
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
            f.write(body)
        tmp = path.with_name(f.name.split("/")[-1])
        try:
            tmp.chmod(path.stat().st_mode)
            check(original == path.read_text(), "concurrent metrics update")
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    print(f"/dashboards/{board}")


def verify(db, results):
    board, payload = db.execute("select b.id,p.payload from board b join board_payload p "
                                "on b.id=p.id where b.ident=?", (IDENT,)).fetchone()
    with urlopen(f"http://127.0.0.1:17086/dashboards/{board}", timeout=5) as response:
        check(response.status == 200, "route")
    stored = json.loads(payload)["panels"]
    check(len(stored) == 4, "panel count")
    for p, key in zip(stored, ("decision", "step_ms", "wait_ms", "delta_ms")):
        expr = p["targets"][0]["expr"]
        uri = "http://127.0.0.1:19090/api/v1/query?" + urlencode({"query": expr})
        with urlopen(uri, timeout=5) as response:
            rows = json.load(response)["data"]["result"]
        actual = {r["metric"]["scenario"]: (r["metric"].get("verdict"), float(r["value"][1]))
                  for r in rows}
        expected = {s: (r["verdict"], 1) if key == "decision" else (None, r[key])
                    for s, r in results.items() if (key == "decision" or key in r)
                    and (key != "delta_ms" or r[key] > 10)}
        check(len(rows) == len(actual) and expected == actual, expr)
        print(expr, len(rows), "OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("install", "verify"))
    action = parser.parse_args().action
    results = json.loads((DEFAULT/"report.json").read_text())["results"]
    mode = "rw" if action == "install" else "ro"
    database = sqlite3.connect(f"file:{DEFAULT.parent}/n9e.db?mode={mode}", uri=True)
    (install if action == "install" else verify)(database, results)
