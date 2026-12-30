"""A3 normalized ES fixture. Run --capture only in a disposable empty local ES."""
from datetime import datetime, timezone
import json
import sys
from urllib.request import Request, urlopen

from . import log_incident as demo
from ..src import service

EXTRA = {
    "kubernetes": {
        "FailedMount": ("卷挂载失败", "核对 PVC、CSI、挂载点和重复事件。"),
        "FailedAttachVolume": ("卷附加失败", "核对 VolumeAttachment 和原节点解绑时间。"),
        "Unhealthy": ("容器探针异常", "区分启动、存活与就绪探针，复核探针超时配置。"),
        "BackOff": ("容器退避", "结合容器状态区分启动失败与镜像拉取。"),
        "Evicted": ("Pod 被驱逐", "关联节点压力和事件消息，不能直接判硬件异常。")},
    "kube-node": {
        "NodeNotReady": ("节点未就绪", "核对 NodeNotReady 的 Node UID 和 Ready 状态。"),
    },
    "kernel": {
        "block-io-error": ("块设备读写错误", "对齐块设备、挂载和内核错误时间。"),
        "memory-ecc": ("主机内存纠错事件", "区分可纠正与不可纠正，核对 DIMM。")},
    "storage": {
        "nfs-unresponsive": ("NFS 服务无响应", "按服务端和挂载聚合，排除已恢复消息。"),
        "filesystem-readonly": ("文件系统变为只读", "确认原挂载可写，排除策略性只读。"),
        "no-space": ("写入空间不足", "区分配额、空间和 inode 耗尽。")},
    "framework": {
        "checkpoint-failure": ("检查点保存失败", "核对路径权限、写入时延及重试。"),
        "data-worker-exit": ("数据进程退出", "核对 worker、数据分片与作业退出顺序。"),
        "nonfinite-loss": ("损失值非有限", "核对精度策略和输入，不单凭该事件判设备异常。"),
        "skipped-update": ("跳过参数更新", "核对混合精度策略与跳步计数。")},
}


def config():
    data = demo.config()
    item = data["plans"][0]
    item["plan"]["inspection_id"] = "a3-log-incident"
    item["log_scan"]["revision"] = "a3-events-v1"
    sources = item["log_scan"]["sources"]
    sources.append(dict(name="kube-node",index=demo.INDEX,scope="node",targets=sources[0]["targets"],rules=[],verified=True))
    for src in item["log_scan"]["sources"]:
        for key in EXTRA.get(src["name"], {}):
            src["rules"].append(dict(id=key,mode="signal",match=dict(template=key,action="raise")))
    service.validate_registry(data, "training")
    return data


def event_row(base, event):
    """Fixture contract for an already bound Kubernetes event, not a live watch."""
    obj = event.get("regarding") or event["involvedObject"]
    scope = {"Node":"kube-node", "Pod":"kubernetes"}[obj["kind"]]
    uid = base["node_uid"] if scope=="kube-node" else base["pod_uid"]
    if (base["log_source"]!=scope or obj["uid"]!=uid or event["reason"] not in EXTRA[scope]
            or (scope=="kubernetes" and obj["namespace"]!=base["namespace"])):
        raise ValueError("event binding mismatch")
    ts = event.get("series",{}).get("lastObservedTime") or event.get("lastTimestamp") or event["eventTime"]
    dt = datetime.fromisoformat(ts.replace("Z","+00:00"))
    if dt.tzinfo is None or not event["metadata"]["uid"]:
        raise ValueError("missing event time zone or UID")
    return dict(base,kind="log",template=event["reason"],action="raise",origin_id=event["metadata"]["uid"],
                **{"@timestamp":int(dt.timestamp()*1000)})


def documents():
    # Use the same heartbeat, request and retry populations as the reference incident.
    def streams():
        for d in demo.documents():
            yield d
            if d["kind"]=="heartbeat" and d["log_source"]=="kernel" and d["@timestamp"]>demo.END-demo.WINDOW:
                yield dict(d,log_source="kube-node")
    sources = {s["name"]:s for s in config()["plans"][0]["log_scan"]["sources"]}
    for record in streams():
        yield record
        if record["kind"] != "heartbeat" or record["@timestamp"] != demo.END-demo.WINDOW+50001:
            continue
        name = record["log_source"]
        src = sources[name]
        for i,rule in enumerate(src["rules"]):
            if rule["mode"] != "signal":
                continue
            row = dict(record, kind="log", expected=False, origin_id="event-"+rule["id"], **rule["match"])
            row["@timestamp"] += 20000+i*1000
            if name in ("kubernetes","kube-node") and rule["id"] in EXTRA[name]:
                obj = (dict(kind="Pod",uid=row["pod_uid"],namespace=row["namespace"]) if name=="kubernetes"
                       else dict(kind="Node",uid=row["node_uid"]))
                stamp = datetime.fromtimestamp(row["@timestamp"]/1000,timezone.utc).isoformat()
                row = event_row(dict(record,expected=False),dict(regarding=obj,reason=rule["id"],
                                metadata=dict(uid=row["origin_id"]),series=dict(count=4,lastObservedTime=stamp)))
            if row.get("node_uid","node-a")=="node-a":
                yield row
                yield row.copy()
                if src["scope"]=="pod":
                    yield dict(row,pod_uid="pod-old",origin_id="old")
            yield dict(row,expected=True,origin_id="planned")
            yield dict(row,action="recovered",origin_id="clear")


CAPTURE = demo.ROOT/"lab/a3-log-responses.json"


def capture(records=documents, registration=config, output=CAPTURE):
    def send(path, payload, method="POST"):
        request = Request("http://127.0.0.1:9200"+path, data=payload.encode(), method=method,
                          headers={"Content-Type":"application/x-ndjson" if "_bulk" in path else "application/json"})
        with urlopen(request,timeout=15) as response:
            return json.load(response)
    docs = list(records())
    props = {key:dict(type="keyword") for doc in docs for key in doc}
    for key,kind in [("body","text"),("@timestamp","date"),("expected","boolean")]:
        props[key] = dict(type=kind)
    index = "/"+demo.INDEX
    send(index,json.dumps(dict(mappings=dict(properties=props),settings=dict(number_of_replicas=0))),"PUT")
    bulk = "".join(json.dumps({"index":{"_id":str(i)}})+"\n"+json.dumps(d)+"\n" for i,d in enumerate(docs))
    if send(index+"/_bulk?refresh=true",bulk)["errors"]:
        raise ValueError("bulk ingestion failed")
    responses = {}
    def fetch(source,path,fields,timeout):
        if source!="es" or "aggs" not in fields:
            return demo.recorded(source,path,fields,timeout)
        response = send(path,json.dumps(fields))
        responses[key_for(fields)] = response
        return response
    summary, checks, _ = demo.replay(fetch,registration())
    print(len(docs),summary["log_checks"],checks[0])
    output.write_text(json.dumps(responses,separators=(",",":"))+"\n")


def key_for(fields):
    from hashlib import sha256
    return sha256(json.dumps(fields,sort_keys=True).encode()).hexdigest()


def recorded(source,path,fields,timeout):
    if source!="es" or "aggs" not in fields:
        return demo.recorded(source,path,fields,timeout)
    return json.loads(CAPTURE.read_text())[key_for(fields)]


if __name__=="__main__":
    if sys.argv[1:]==["--capture"]:
        capture()
    else:
        (demo.ROOT/"examples/a3-log-incident.json").write_text(json.dumps(config(),ensure_ascii=False,indent=2)+"\n")
