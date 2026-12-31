"""Optional synthetic topology attachment, produced after the normal report owner checks."""
import base64
import json
import os
from .inventory import inventory
from .evidence import inspection
from modules.simulation.src import inspection_data as sim, inspection_results


def version(item):
    plan=item["plan"]
    job=item.get("workload",{})
    if (plan.get("source")!="synthetic" or plan.get("cluster_id")!=sim.CLUSTER
            or plan.get("inspection_id")!="a3-inspection"
            or not all(job.get(k)==v for k,v in sim.JOB.items())
            or job.get("namespace")!=sim.NAMESPACE or "log_scan" not in item):
        return None
    inv=inventory()
    expected={(node,str(card),sim.fabric.demo_rank(host,card),host+f"/npu-{card}")
              for node,host in inv.hosts.items() for card in range(8)}
    if not job.get("segments") or any({(m.get("node_uid"),m.get("vdie_id"),m.get("rank"),m.get("physical_npu"))
            for m in seg["members"]}!=expected for seg in job["segments"]):
        return None
    return inv.version


def attach(db,task,item,summary,combined,html):
    saved=db.execute("SELECT version FROM inspection_view_versions WHERE job=?",(task,)).fetchone()
    if not saved or not combined or saved[0]!=version(item):
        return html
    inv=inventory()
    raw=inspection_results.snapshot(db,task,dict(start_ms=summary["start_ms"],end_ms=summary["end_ms"],
                                                  coverage=summary["coverage"],joint=combined[0]))
    view=inspection(inv,raw,True,raw["view_identity"])
    view.update(task=task,source="synthetic",cluster_id=sim.CLUSTER,topology_version=saved[0],
                job=sim.JOB,format=1)
    for obj in view["items"]:
        if obj["obj"]:
            obj.update(inv.locate(obj["obj"]))
            if obj["obj"] in inv.links or obj["obj"] in inv.dual.links:
                obj["edge"]=inv.edge(obj["obj"])
    payload=base64.b64encode(json.dumps(view,ensure_ascii=False,separators=(",",":")).encode())
    if len(payload)>4*1024*1024 or len(html)+len(payload)+100>32*1024*1024:
        return html
    return html+b"\n<!--sre-demo-view-v1:"+payload+b"-->"


def expand(item, request):
    """Only the bundled synthetic plan can opt into the local sampling ledger."""
    directory = os.getenv("SRE_DEMO_SAMPLING_DIR")
    if not directory or not version(item):
        return None
    from . import sampling
    from modules.simulation.src import assistant_registry
    from modules.cluster_inspection.src import service
    objects = sampling.window(directory, request["start_ms"], request["end_ms"])
    if not objects:
        return None
    def registration(targets):
        config = assistant_registry.build(**item["nightingale"],targets=targets)
        return service.validate_registry(config,sim.NAMESPACE)["a3-inspection"]
    # v12 bundled registries may still carry the retired progress field.
    # Normalize exactly that legacy value, never changed users or routing.
    comparable = item
    if item["plan"].get("progress_limit_ms")==30000:
        comparable = dict(item,plan={k:v for k,v in item["plan"].items() if k!="progress_limit_ms"})
    if registration(())[0] != comparable:
        raise ValueError("仅可扩展原始演示登记")
    return registration(objects)


def publish_dashboard(db, task, item, summary):
    """Publish only a bounded synthetic projection, never credentials or raw reports."""
    from pathlib import Path
    from modules.cluster_inspection.src import joint
    if not sim.fabric.FULL or not version(item) or not os.getenv("SRE_TOOLS_DATABASE"):
        return
    path=Path(os.environ["SRE_TOOLS_DATABASE"]+".dashboard")
    combined=joint.summary(db,task)
    if not combined:
        return
    raw=inspection_results.snapshot(db,task,dict(start_ms=summary["start_ms"],end_ms=summary["end_ms"],
                                                 coverage=summary["coverage"],joint=combined))
    inspection_results.publish_card(path,raw)
