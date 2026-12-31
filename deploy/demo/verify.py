"""Read-only readiness checks. Never start an inspection or inject a fault."""
import json
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import urlopen

from bootstrap import BASE, request


def check():
    ids=json.loads(Path("/config/demo.json").read_text())
    status=request("http://admin:18090/api/sim-status",{})
    replay=request("http://admin:18090/api/replay-status",{})
    def prom(expr):
        url=BASE+"/proxy/"+str(ids["prom"])+"/api/v1/query?"+urlencode({"query":expr})
        with urlopen(url,timeout=10) as r:
            rows=json.load(r)["data"]["result"]
        return int(float(rows[0]["value"][1])) if rows else 0
    cards=prom('count(npu_chip_info_health_status{cluster_id="synthetic-a3-1024",vdie_id=~"[0-7]"})')
    targets=prom('count(up{job=~"a3-inspection|a3-live-status|a3-live-evidence|a3-rank-diagnostic-evidence"}==1)')
    delivery=prom("sre_inspection_log_delivery_ok")
    with urlopen(BASE+"/proxy/"+str(ids["es"])+"/sre-sim-a3-1024/_count",timeout=10) as resp:
        logs=json.load(resp)["count"]
    if not status["running"] or not replay["running"]:
        raise RuntimeError("模拟已暂停，请从后台恢复所需的模拟采集")
    if cards!=1024 or targets!=4 or not delivery or not logs:
        raise RuntimeError(f"卡数 {cards}，采集目标 {targets}/4，ES 投递 {delivery}，文档数 {logs}")
    with urlopen("http://admin:18090/api/cluster-view/topology",timeout=10) as resp:
        view=json.load(resp)
    if len(view.get("chips",[])) != 448 or len(view.get("uplinks",{})) != 64:
        raise RuntimeError("灵衢芯片或 RoCE 上联清单不符")
    if view["dual"]["dies"]!=2048 or view["dual"]["sio"]!=1024:
        raise RuntimeError("双 Die 库存不符")
    if len(view["nodes"])!=128 or view["links"]!=22592 or view["sampled"]!=3840:
        raise RuntimeError("集群仿真库存不符")
    with urlopen("http://admin:18090/simulation.html",timeout=10) as resp:
        assert "故障模拟" in resp.read().decode()
    print(f'千卡模拟已就绪。NPU {cards}，采集目标 {targets}/4，ES 文档 {logs}，巡检场景 {len(status["scenes"])-1}，当前 {status["fault"]}。')
    print("这里只验证数据通路，不发起巡检。请按手册预热。")


if __name__=="__main__":
    for attempt in range(40):
        try:
            check()
            break
        except (OSError,ValueError,KeyError,RuntimeError) as e:
            if attempt==39:
                raise
            if attempt%6==0:
                print("等待采集及代理就绪",e)
            time.sleep(3)
