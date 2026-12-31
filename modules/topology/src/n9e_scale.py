"""Publish the local four-domain Nightingale 9.4 demo, with reversible board migration."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from time import time

from .n9e_inspection_dashboard import dashboards
from .n9e_server_dashboard import variable, panel, drilldown_link
from modules.observability.src.npu_metric_catalog import BY_KEY

SCOPE='cluster_id="synthetic-a3-1024",source="synthetic"'
NAMES={8:"SREAgent A3 拖尾筛查证据",11:"A3 智能巡检 · 千卡全景",12:"A3 服务器 · 八卡与主机",7:"A3 NPU · 单卡详情",
       4:"A3 灵衢 · L1 与 L2",6:"A3 RoCE · Leaf 与 Spine"}
IDENTS={1:"sreagent-server-detail",2:"sreagent-server-fleet",4:"sreagent-a3-fabric-l1",
        5:"sreagent-a3-fabric-l2",6:"sreagent-a3-fabric-roce",7:"sreagent-npu-detail",
        8:"sreagent-a3-rank-evidence",9:"sre-xing-lab-v1",10:"sre-step-dag-v1",
        11:"sreagent-inspection-fleet",12:"sreagent-inspection-node"}
ARCHIVE={1,2,5,9,10}


def link(title,url):
    return dict(title=title,url=url,targetBlank=False)


def arrange(items):
    y=0
    half=False
    for p in items:
        r=p["layout"]
        if half and r["w"]==24:
            y+=8
            half=False
        r.update(x=12 if half else 0,y=y)
        if r["w"]==12:
            half=not half
        if not half:
            y+=r["h"]
    return items


def build(source,admin_port=18090):
    overview,node=json.loads(json.dumps(dashboards(source,11,12,admin_port)).replace(
        "synthetic-a3-inspection","synthetic-a3-1024"))
    original={p["id"]:p for p in node["panels"]}
    overview["links"]+=[link("拖尾筛查 · 千卡手动窗口","/dashboards/8?scope=all&rank=auto")]
    tiles=[]
    for n in range(1,5):
        domain=f"A3-{n:02}"
        expr=('sre_patrol_node_findings{'+SCOPE+'} * on(node_uid) group_left(superpod) '
              'sre_patrol_host_info{'+SCOPE+',superpod="'+domain+'"}')
        tile=panel("domain-"+str(n),domain+" · 32 台主机，点击下钻",expr,"{{node_uid}}",0,0,
                   detail_url=drilldown_link("/dashboards/12",["node_uid"]).replace("?node_uid=","?node="),height=8)
        tile.update(datasourceValue=source,description="橙色有巡检线索，灰色未命中。无数据请查覆盖。")
        tile["options"]["thresholds"]["steps"]=[dict(value=1,color="#da7318",type=""),
                                                  dict(value=None,color="#718999",type="base")]
        tiles.append(tile)
    overview["panels"][3:3]=tiles
    for p in overview["panels"]:
        if p["id"]=="peers":
            p["custom"]["content"]="### 四域比较 · 每个时刻各域最需复核的读数"
        if p["id"]=="fabric-summary":
            p["custom"]["content"]="### 四个超节点 · 灵衢和共享上联"
        if p["id"] in {"load","mem","delay","clock","retry","restart"}:
            op="min" if p["id"] in ("mem","clock") else "max"
            p["name"]=("各域最低 · " if op=="min" else "各域最高 · ")+p["name"]
            t=p["targets"][0]
            t.update(expr=op+' by(superpod) (('+t["expr"]+') * on(node_uid) group_left(superpod) sre_patrol_host_info{'+SCOPE+'})',legend="{{superpod}}")
        if p["id"]=="leaf-queues":
            t=p["targets"][0]
            t["expr"]="topk(8,"+t["expr"]+")"
            p["name"]+=" · 前 8"
    timeline=deepcopy(original["power"])
    timeline.update(id="scene-history",name="演练场景时间线 · 仅用于对照")
    timeline["layout"].update(i="scene-history",w=24)
    timeline["targets"][0].update(expr='sre_patrol_scene{'+SCOPE+'}',legend="{{scene}}")
    overview["panels"].append(timeline)
    arrange(overview["panels"])
    node["links"]+=[link(NAMES[i],f"/dashboards/{i}?node=${{node}}") for i in (7,4,6)]
    cards=panel("cards","八卡健康位 · 0 异常，点击查看单卡",
                'npu_chip_info_health_status{'+SCOPE+',node_uid="$node",vdie_id=~"[0-7]"}',"卡 {{vdie_id}}",0,0,width=24,height=4,
                detail_url="/dashboards/7?node=${__field.labels.node_uid}&card=${__field.labels.vdie_id}")
    cards.update(datasourceValue=source)
    cards["options"]["thresholds"]["steps"]=[dict(value=1,color="#168376",type=""),dict(value=None,color="#cc503e",type="base")]
    ids="node-current wiring host-binding map-leaf_down map-leaf_up map-l1_down map-l1_up detail psi cfs working oom host-net network nfs rw bandwidth iops busy disk-count capacity k8s ready phase"
    node["panels"]=[original[k] for k in ids.split()]
    node["panels"].insert(1,cards)
    arrange(node["panels"])
    boards={11:overview,12:node}
    for i,keys in [(7,"compute temperature power ecc npu-retry roce"),
                   (4,"map-l1_down map-l1_up ub l1-width l1-snr l1-power l2-power l2-crc l2-fec"),
                   (6,"map-leaf_down map-leaf_up net link queue uplink-ecn spine crc light")]:
        b=deepcopy(node)
        b["links"]=[link("返回服务器","/dashboards/12?node=${node}"),link("千卡全景","/dashboards/11")]
        items=[deepcopy(original[k]) for k in keys.split()]
        if i==7:
            v=variable("card","卡序号",'label_values(npu_chip_info_health_status{'+SCOPE+',node_uid="$node",vdie_id=~"[0-7]"},vdie_id)')
            v["datasource"]["value"]=source
            b["var"].append(v)
            for p in items:
                p["name"]=p["name"].replace("八卡拥塞反馈合计","单卡拥塞反馈").replace("分卡重传","重传")
                for t in p["targets"]:
                    t["expr"]=t["expr"].replace('node_uid="$node"','node_uid="$node",vdie_id="$card"')
            for k,title,fields in [("clock","AI Core · MHz",["frequency_mhz"]),("hbm","HBM · %",["hbm_util"]),
                                   ("health","健康状态 · 1 正常",["health","network_health"]),("packets","RoCE 发送包速率",["roce_tx_total"])]:
                chart=deepcopy(items[0])
                chart.update(id=k,name=title)
                chart["layout"]["i"]=k
                chart["targets"]=[]
                for idx,f in enumerate(fields):
                    q=BY_KEY[f].official+'{'+SCOPE+',node_uid="$node",vdie_id="$card"}'
                    chart["targets"].append(dict(items[0]["targets"][0],expr=f"rate({q}[1m])" if k=="packets" else q,
                                                 legend=f,refId=chr(65+idx)))
                items.append(chart)
        else:
            roles="l1_down|l1_up|l2_down" if i==4 else "leaf_down|leaf_up|spine_down"
            binding='sre_patrol_port_binding{'+SCOPE+',node_uid="$node",role=~"'+roles+'"'
            for key,label,expr in [("switch","交换设备",binding+"}"),
                                   ("port","物理端口",binding+',switch_uid="$switch"}')]:
                v=variable(key,label,f"label_values({expr},"+("switch_uid" if key=="switch" else "port")+")")
                v["datasource"]["value"]=source
                b["var"].append(v)
            for k,title,field,op in [("port-load","指定端口 · 接收吞吐 MiB/s","live_port_rx_bytes_per_second",False),
                                     ("port-errors","指定端口 · CRC 近一分钟新增","trend_crc_errors_total",True)]:
                chart=deepcopy(original["power"])
                chart.update(id=k,name=title)
                chart["layout"]["i"]=k
                tags=',switch_uid="$switch",port="$port"}'
                q="sre_sim_a3_"+field+"{"+SCOPE+tags
                value=f"increase({q}[1m])" if op else f"({q} / 1048576)"
                chart["targets"][0].update(expr=value+" * on(switch_uid,port) group_left(node_uid) "+binding+tags,
                                            legend="{{switch_uid}} · {{port}}")
                items.insert(0,chart)
        b["panels"]=arrange(items)
        boards[i]=b
    from .panel_sections import refine
    from .n9e_rank_dashboard import dashboard
    boards=refine(boards, source, SCOPE, arrange, admin_port)
    boards[8]=dashboard(source,admin_port)
    return boards


def move_archived(db, restore=False):
    """Preserve exact local demo rows, including original IDs and ownership."""
    for table in ("board","board_payload"):
        db.execute(f"CREATE TABLE IF NOT EXISTS sre_demo_archive_{table} AS SELECT * FROM {table} WHERE 0")
    for i in sorted(ARCHIVE):
        active=db.execute("select ident,group_id from board where id=?",(i,)).fetchone()
        saved=db.execute("select ident,group_id from sre_demo_archive_board where id=?",(i,)).fetchall()
        if (restore and not saved) or (not restore and not active):
            continue
        if (saved and active) or (saved or [active])!=[(IDENTS[i],1)]:
            raise ValueError("conflicting archive identity")
        for table in ("board_busigroup","dash_annotation","chart_group"):
            key="board_id" if table=="board_busigroup" else "dashboard_id"
            if db.execute(f"SELECT 1 FROM {table} WHERE {key}=?",(i,)).fetchone():
                raise ValueError("linked dashboard must be migrated separately")
        for table in ("board","board_payload"):
            src,dst=table,"sre_demo_archive_"+table
            if restore:
                src,dst=dst,src
            if db.execute(f"INSERT INTO {dst} SELECT * FROM {src} WHERE id=?",(i,)).rowcount!=1:
                raise ValueError("missing or duplicate dashboard record")
            db.execute(f"DELETE FROM {src} WHERE id=?",(i,))


def rollback(db,backup):
    data=json.loads(backup.read_text())
    with db:
        db.execute("BEGIN IMMEDIATE")
        move_archived(db,True)
        for i in NAMES:
            row=data[str(i)]
            if row["ident"]!=IDENTS[i] or db.execute("select ident,group_id from board where id=?",(i,)).fetchone()!=(IDENTS[i],1):
                raise ValueError("unexpected demo dashboard")
            db.execute("update board set name=?,hide=?,update_at=? where id=?",(row["name"],row["hide"],int(time()),i))
            db.execute("update board_payload set payload=? where id=?",(row["payload"],i))


def install(db,backup,archive=False):
    with db:
        db.execute("BEGIN IMMEDIATE")
        records={i:dict(name=n,ident=k,hide=h,payload=p) for i,n,k,h,p in db.execute(
            "select b.id,b.name,b.ident,b.hide,p.payload from board b join board_payload p on p.id=b.id where b.group_id=1")}
        required=set(NAMES)|{8}
        if not required<=records.keys() or any(i in records and records[i]["ident"]!=key for i,key in IDENTS.items()):
            raise ValueError("unexpected local demo inventory")
        with backup.open("x") as f:
            json.dump({i:records[i] for i in IDENTS if i in records},f,ensure_ascii=False)
        source,=db.execute("select id from datasource where identifier='sre-demo-prometheus'").fetchone()
        for i,config in build(source).items():
            db.execute("update board_payload set payload=? where id=?",(json.dumps(config,ensure_ascii=False),i))
            db.execute("update board set name=?,hide=0,update_at=?,update_by='sre-demo' where id=?",(NAMES[i],int(time()),i))
        if archive:
            move_archived(db)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database",type=Path)
    parser.add_argument("--backup",required=True,type=Path)
    parser.add_argument("--archive",action="store_true")
    parser.add_argument("--restore",action="store_true")
    args=parser.parse_args()
    with sqlite3.connect(args.database.resolve().as_uri()+"?mode=rw",uri=True) as db:
        if args.restore:
            rollback(db,args.backup)
        else:
            install(db,args.backup,args.archive)
