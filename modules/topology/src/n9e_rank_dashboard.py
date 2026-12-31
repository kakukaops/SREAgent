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


def dashboard(datasource,admin_port=18090):
    cluster='cluster_id="synthetic-a3-1024"'
    current=PREFIX+"current{"+cluster+"}"

    def selector(name,filters=""):
        return PREFIX+name+'{'+cluster+',attempt_id="sim-attempt",job_uid="sim-training",run_id="sim-run"'+(
            ","+filters if filters else "")+"}"

    def metric(name,filters=""):
        # Only the last manually prepared window can match the fresh marker.
        return 'last_over_time('+selector(name,filters)+'[30m]) and on(window_id) '+current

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
        variable("scope","范围 · all 或 CP 组",f"label_values({selector('coverage')},scope)"),
        variable("rank","候选 Rank · auto 首选或参考",f"label_values({selector('choice')},rank)"),
    ]
    for var in selectors:
        var["datasource"]["value"] = datasource
    heat = {"calc": "lastNotNull", "xAxisField": "step", "yAxisField": "row", "valueField": "Value"}
    panels = [
        table("rank-conclusion", "调查结论", metric("conclusion"),
              {"sampled":"窗口生成时间","scenario":"模拟场景","step_state":"Step 判定","common_groups":"整体偏移组","nodes":"候选主机数","conclusion": "筛查结论", "window": "慢步窗口", "counts": "可比 / 预期 rank",
               "candidates": "候选数", "lead_rank": "首选候选", "hit_steps": "命中 Step", "asset": "事故时节点 / NPU"},
              "conclusion", 0, 5, "手动合成的 5 步参考与 3 步观察。按同角色 CP 组比较，未验证客户训练并行组或真实 Trace。"),
        chart("rank-actual", "同步前耗时与合成基线 · auto 无候选时用 Rank 0 对照（ms）",
              metric("candidate", 'rank="${rank}",signal=~"实测同步前耗时|健康中位数"'), 5, 0),
        chart("rank-threshold", "候选偏差与阈值 · 无候选时留空（ms）",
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
    by_id["rank-conclusion"]["name"]="4 × 256 卡 · 空白请先在故障模拟页生成窗口并等待采集"
    for key in ("rank-wait","rank-wait-status"):
        by_id[key]["name"]="首选与同步阻塞对照 · 不随 Rank 切换"
    by_id["rank-wait-status"]["name"]+=" · 证据状态"
    by_id["rank-decisions"]["name"]="前 8 个候选 · 无候选时留空"
    by_id["rank-wait"]["name"]+=" · 无对照时留空"
    order=[("rank-conclusion",0,0),("rank-coverage",5,0),("rank-heat",5,12),
           ("rank-actual",22,0),("rank-threshold",22,12),("rank-decisions",30,0),
           ("rank-wait-status",37,0),("rank-wait",40,0)]
    for key,y,x in order:
        by_id[key]["layout"].update(x=x,y=y)
    extra=[
        table("rank-state","窗口状态 · 更换场景后请重新生成",current,{"alignment":"与当前模拟场景的关系","window_id":"窗口 ID"},"window_id",48,4,"未生成或采集暂停时不显示当前窗口。"),
        chart("rank-step","观察窗口 · Step 总耗时 ms",metric("step"),52,0,24),
        table("rank-hosts","所有候选 · 无候选时留空",metric("node"),
              {"node":"节点 UID","npu":"物理卡","rank":"Rank"},"node",60,8,"候选不等同于节点定界，纯等待不计入同步前退化。"),
    ]
    for panel in panels:
        if panel["id"]=="rank-conclusion":
            panel["targets"][0]["expr"]=panel["targets"][0]["expr"].replace(" and on(window_id) "," * on(window_id) group_left(alignment) ")
            panel["custom"]["columns"].insert(0,"alignment")
            panel["transformations"][0]["options"]["renameByName"]["alignment"]="场景一致性"
    return {"version":"3.0.0","var":selectors,"links":[
        dict(title="手动生成千卡窗口",url=f"http://127.0.0.1:{admin_port}/simulation.html#rank-window",targetBlank=True),
        dict(title="静态拓扑",url=f"http://127.0.0.1:{admin_port}/cluster-view.html",targetBlank=True),
        dict(title="千卡巡检全景",url="/dashboards/11",targetBlank=False)],
        "panels":[by_id[key] for key,_,_ in order]+extra}


def provision(db, group):
    if not db.execute("SELECT 1 FROM busi_group WHERE id=?", (group,)).fetchone():
        raise ValueError("Nightingale group does not exist")
    source = db.execute("SELECT id FROM datasource WHERE identifier='sre-demo-prometheus' AND plugin_type='prometheus'").fetchone()
    if source is None:
        raise ValueError("Nightingale 1024 datasource is missing")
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
