"""Build and register the native Nightingale board for saved rank investigations."""
import argparse
import json
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time

from modules.observability.src.metric_names import RANK_EVIDENCE_PREFIX as PREFIX
from modules.topology.src.n9e_server_dashboard import evidence_table, variable

IDENT = "sreagent-a3-rank-evidence"
TITLE = "SREAgent A3 拖尾筛查证据"


def dashboard(datasource):
    def metric(name, filters=""):
        return PREFIX + name + '{attempt="${attempt}"' + ("," + filters if filters else "") + "}"

    def native(id, title, kind, expr, y, height, custom, *, x=0, width=24, decimals=2):
        return {"id": id, "name": title, "type": kind, "version": "4.0.0",
                "layout": {"i": id, "x": x, "y": y, "w": width, "h": height, "isResizable": True},
                "datasourceCate": "prometheus", "datasourceValue": datasource,
                "targets": [{"expr": expr, "instant": True, "refId": "A", "legend": "{{signal}}"}],
                "custom": custom, "options": {"standardOptions": {"decimals": decimals}}}

    def chart(id, title, expr, y, x, width=12):
        return native(id, title, "barchart", expr, y, 8,
                      {"calc": "lastNotNull", "xAxisField": "step", "yAxisField": "Value", "colorField": "signal"},
                      x=x, width=width)

    def table(id, title, expr, fields, sort, y, height, description):
        item = evidence_table(id, title, expr, fields, sort, y, height, description)
        item["datasourceValue"] = datasource
        item["options"]["standardOptions"]["unit"] = "none"
        return item

    selectors = [
        variable("attempt", "调查轮次", f"label_values({PREFIX}summary,attempt)"),
        variable("scope", "筛查范围", f"label_values({metric('coverage')},scope)"),
        variable("rank", "候选 rank", f"label_values({metric('decision')},rank)"),
    ]
    for selector in selectors:
        selector["datasource"]["value"] = datasource
    heat = {"calc": "lastNotNull", "xAxisField": "step", "yAxisField": "row", "valueField": "Value"}
    panels = [
        table("rank-conclusion", "调查结论", metric("conclusion"),
              {"conclusion": "诊断判断", "window": "慢步窗口", "counts": "可比 / 预期 rank",
               "candidates": "候选数", "lead_rank": "首选候选", "hit_steps": "命中 Step", "asset": "事故时节点 / NPU"},
              "conclusion", 0, 5, "结论基于本轮次已保存的筛查结果。"),
        chart("rank-actual", "候选证据 · 实测同步前耗时与健康基线（ms）",
              metric("candidate", 'rank="${rank}",signal=~"实测同步前耗时|健康中位数"'), 5, 0),
        chart("rank-threshold", "候选证据 · 筛查偏差与本步阈值（ms）",
              metric("candidate", 'rank="${rank}",signal=~"筛查偏差|本步阈值"'), 5, 12),
        table("rank-decisions", "候选证据 · 逐步判定与历史设备绑定", metric("decision"),
              {"rank": "Rank", "step": "Step", "hit": "判定", "peer_median": "同组中位数 (%)",
               "peer_mad": "同组 MAD (%)", "node": "节点", "npu": "物理 NPU", "value": "筛查偏差 (ms)"},
              "step", 13, 7, "命中的 Step 达到筛查阈值。未命中和不可比样本应分别解释。"),
        chart("rank-wait", "对照证据 · 首选候选与等待对照的耗时变化（ms）",
              metric("wait"), 20, 0, width=24),
        table("rank-wait-status", "对照证据 · 等待样本状态", metric("wait_status"),
              {"status": "状态"}, "status", 28, 3,
              "等待对照使用独立等待指标，缺少可比样本时保留状态。"),
        native("rank-heat", "全作业证据 · 筛查偏差热力图（ms）", "heatmap", metric("heat", 'scope="${scope}"'), 31, 17,
               {**heat, "scheme": "Blues"}, width=12),
        native("rank-coverage", "全作业证据 · 各步覆盖率热力图（%）", "heatmap", metric("coverage", 'scope="${scope}"'), 31, 17,
               {**heat, "scheme": "Greens"}, x=12, width=12),
    ]
    by_id={p["id"]:p for p in panels}
    selectors[1]["label"]="范围 · 仅热力图"
    selectors[2]["label"]="候选 Rank · 仅两张候选曲线"
    by_id["rank-conclusion"]["name"]="独立历史回放 · 调查轮次与 Step 窗口（非千卡实时巡检）"
    for key in ("rank-wait","rank-wait-status"):
        by_id[key]["name"]="固定首选与等待对照 · 不随 Rank 切换"
    by_id["rank-wait-status"]["name"]+=" · 证据状态"
    by_id["rank-decisions"]["name"]="本轮全部候选 · 逐步判定与历史绑定"
    order=[("rank-conclusion",0,0),("rank-coverage",5,0),("rank-heat",5,12),
           ("rank-actual",22,0),("rank-threshold",22,12),("rank-decisions",30,0),
           ("rank-wait-status",37,0),("rank-wait",40,0)]
    for key,y,x in order:
        by_id[key]["layout"].update(x=x,y=y)
    return {"version":"3.0.0","var":selectors,"links":[],"panels":[by_id[key] for key,_,_ in order]}


def provision(db, group):
    if not db.execute("SELECT 1 FROM busi_group WHERE id=?", (group,)).fetchone():
        raise ValueError("Nightingale group does not exist")
    source = db.execute("SELECT id FROM datasource WHERE identifier='sre-topology-replay' AND plugin_type='prometheus'").fetchone()
    if source is None:
        raise ValueError("Nightingale replay datasource is missing")
    stamp = int(time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT id, group_id FROM board WHERE ident=?", (IDENT,)).fetchone()
        if existing:
            board, owner = existing
            if owner != group:
                raise ValueError("rank dashboard belongs to a different business group")
            db.execute("UPDATE board SET update_at=?, update_by='sre-a3' WHERE id=?", (stamp, board))
        else:
            board = db.execute(
                """INSERT INTO board(group_id,name,ident,tags,public,create_at,update_at,create_by,update_by)
                   VALUES (?,?,?,?,0,?,?,'sre-a3','sre-a3')""",
                (group, TITLE, IDENT, "SREAgent", stamp, stamp),
            ).lastrowid
        db.execute("INSERT INTO board_payload(id,payload) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                   (board, json.dumps(dashboard(source[0]), ensure_ascii=False)))
    return f"/dashboards/{board}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--group", type=int, default=1)
    parser.add_argument("--route-file", type=Path, required=True)
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=15) as db:
        route = provision(db, args.group)
    with NamedTemporaryFile(mode="w", dir=args.route_file.parent, delete=False) as output:
        output.write(route + "\n")
        temporary = Path(output.name)
    temporary.chmod(0o644)
    temporary.replace(args.route_file)
    print(route)


if __name__ == "__main__":
    main()
