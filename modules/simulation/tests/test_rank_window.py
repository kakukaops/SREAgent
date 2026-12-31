"""The synthetic step window is isolated from customer inputs and the old replay DB."""
import os
from pathlib import Path
import subprocess
import sys


def test_thousand_rank_window():
    code = r"""
from pathlib import Path
import tempfile, time, gzip, json
from modules.simulation.src import rank_window as rw, inspection_live, inspection_data as sim
from modules.cluster_view.src.inventory import inventory
from modules.topology.src.n9e_scale import build

t=1790000000000
inv=inventory()
target=sim.fabric.HOSTS[-1]+"/npu-7/die-1"
cases=[
    ("healthy",None,[],1024,0), ("card-slow",target,[sim.NODES[-1]],1024,1),
    ("rank-mild",None,sim.NODES[:1],1024,1),("rank-intermittent",None,sim.NODES[:1],1024,1),
    ("rank-shared-node",None,sim.NODES[:1],1024,8), ("mixed",None,sim.NODES[:2],1024,16),
    ("rank-concurrent",None,[sim.NODES[0],sim.NODES[-1]],1024,2),
    ("rank-uniform",None,[],1024,0), ("rank-sparse",None,[],768,0),
    ("rank-pure-wait",None,[],1024,0),("roce-link",target,[],1024,0),
    ("module-down",target.rsplit("/",1)[0]+"/optic",[],1024,0)]
for fault,obj,nodes,comparable,hits in cases:
    data=rw.generate(dict(fault=fault,target=obj),t)
    info=rw.summary(data)
    assert info["nodes"]==list(nodes) and info["candidates"]==hits,info
    assert info["comparable"]==comparable,info
    assert len(data["mesh"]["views"]["cp"]["members"])==32
    assert data["mesh"]["missing_views"]==["ep"]
    assert all(len(g["rows"])==32 for g in data["plot"]["groups"])
    assert all(len(step["phases"])==comparable for step in data["steps"][-3:])
    if fault=="card-slow":
        c,=data["report"]["candidates"]
        assert c["rank"]==1023 and c["node"]==sim.NODES[-1]
        assert c["endpoints"][1]["ip"]==inv.dual.dies[target]["parameter_ip"]
        assert c["optic"]==inv.dual.dies[target]["optic"]
        assert data["plot"]["wait_comparison"]["status"]=="available"
    if fault in ("roce-link","module-down","rank-pure-wait"):
        assert data["plot"]["wait_comparison"]["status"]=="available"
    if fault=="rank-sparse":
        assert data["report"]["rank_screening"]["status"]=="insufficient_coverage"
    for step in data["steps"]:
        for row in step["phases"].values():
            assert row["ready_ms"]+row["blocked_ms"]<=step["duration_ms"]
            assert abs(row["release_ms"]+row["tail_ms"]-step["duration_ms"])<1e-5
with tempfile.TemporaryDirectory() as folder:
    runtime=inspection_live.InspectionSimulation(Path(folder))
    runtime.update("sim-inject",dict(fault="card-slow",target=target,version=inv.version))
    windows=runtime.rank_windows
    assert not windows.metrics(t,"initial")
    from unittest.mock import patch
    with patch.object(rw,"time",return_value=time.time()+10):
        info=windows.capture(runtime.control)
    stamp=info["created_ms"]
    overview=windows.metrics(stamp,info["event_id"])
    assert 'cluster_id="synthetic-a3-1024"' in overview
    assert 'rank="1023"' in overview and "1536卡" not in overview
    assert len(overview.splitlines())==len({r.rsplit(" ",1)[0] for r in overview.splitlines()})
    assert windows.metrics(stamp+60000,"other").count("\n")==1
    assert "历史窗口" in windows.metrics(stamp+60000,"other")
    assert windows.metrics(stamp+900000,"other")==rw.Windows(Path(folder)).metrics(stamp,"other")
    assert json.loads(gzip.decompress(windows.path.read_bytes()))["identity"]["attempt_id"]==sim.JOB["attempt_id"]
    runtime.update("sim-inject",dict(fault="healthy"))
    with patch.object(rw,"time",return_value=time.time()+20):
        w=windows.capture(runtime.control)
    restored=rw.Windows(Path(folder))
    assert restored.info==w and restored.payload==windows.payload
    runtime.update("sim-stop",{})
    assert runtime.metrics()==b""
    try:windows.capture(runtime.control)
    except ValueError:pass
    else:raise AssertionError("paused window")
board=build(2)[8]
for p in board['panels']:
    assert p['datasourceValue']==2
    assert all("synthetic-a3-1024" in x["expr"] for x in p["targets"])
"""
    subprocess.run([sys.executable,"-B","-c",code],check=True,env=dict(os.environ,SRE_SIM_SCALE="1024"))
