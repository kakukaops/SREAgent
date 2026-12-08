"""Exercise real Volcano topology scheduling using two simulated A5 nodes."""
import argparse
import getpass
import json
import os
import re
import time
import uuid
from pathlib import Path

from demos.a5_demo import ES, kubectl, wait_for
from demos.live_slow_step import bulk, create_index, now
from modules.assistant.src.provision_datasources import request
from demos.slow_demo import get_event, get_recovery, provision, write_record

NAMESPACE = "sre-topology-poc"
RESOURCE = "huawei.com/Ascend910"
NODES = [f"kwok-node-a5x8-superpod-0-{rack}-0" for rack in range(2)]
INDEX = "sre-topology-poc-v1"


def hypernode(name, tier, member_type, members):
    return {
        "apiVersion": "topology.volcano.sh/v1alpha1", "kind": "HyperNode",
        "metadata": {"name": name},
        "spec": {"tier": tier, "members": [
            {"type": member_type, "selector": {"exactMatch": {"name": member}}}
            for member in members
        ]},
    }


def workload(name):
    return {
        "apiVersion": "batch.volcano.sh/v1alpha1", "kind": "Job",
        "metadata": {"name": name, "namespace": NAMESPACE},
        "spec": {"minAvailable": 2, "schedulerName": "volcano", "queue": "default",
                 "networkTopology": {"mode": "hard", "highestTierAllowed": 2},
                 "tasks": [{"name": "worker", "replicas": 2, "template": {"spec": {
                     "restartPolicy": "Never",
                     "containers": [{"name": "worker", "image": "python:3.12.9-slim",
                                     "resources": {"requests": {RESOURCE: "6"}, "limits": {RESOURCE: "6"}}}],
                 }}}]},
    }


def run(args, token):
    if kubectl(args.admin, "config", "current-context").strip() != "kind-sreagent-topology-poc":
        raise ValueError("requires the isolated topology PoC cluster")
    run_id = args.run_id or "topo-" + uuid.uuid4().hex[:10]
    if not re.fullmatch(r"topo-[a-f0-9]{10}", run_id):
        raise ValueError("invalid topology run ID")
    leaves = ["sre-poc-rack-0", "sre-poc-rack-1"]
    parent = "sre-poc-" + run_id
    output = args.state / f"{run_id}-result.json"
    record = {"run_id": run_id}
    metrics = args.state / "metrics/topology"

    def apply(doc):
        return kubectl(args.admin, "apply", "-f", "-", payload=json.dumps(doc))

    def get(resource, *options, cluster=False):
        scope = [] if cluster else ["-n", NAMESPACE]
        return json.loads(kubectl(args.admin, *scope, "get", resource, *options, "-o", "json"))

    def snapshot(phase):
        job = get("jobs.batch.volcano.sh", run_id)
        uid = job["metadata"]["uid"]
        pods = [pod for pod in get("pods")["items"] if any(
            owner.get("uid") == uid for owner in pod["metadata"].get("ownerReferences", [])
        )]
        groups = [group for group in get("podgroups.scheduling.volcano.sh")["items"]
                  if any(owner.get("uid") == uid for owner in group["metadata"].get("ownerReferences", []))
                  or group["metadata"]["name"] in {
                      pod["metadata"].get("annotations", {}).get("scheduling.k8s.io/group-name") for pod in pods
                  }]
        owners = {uid, *(item["metadata"]["uid"] for item in pods + groups)}
        events = [event for event in get("events")["items"] if event["involvedObject"]["uid"] in owners]
        return {
            "@timestamp": now(), "run_id": run_id, "phase": phase, "namespace": NAMESPACE,
            "job_uid": uid, "job_state": job.get("status", {}).get("state"),
            "constraint": job["spec"].get("networkTopology"),
            "pods": [{"name": pod["metadata"]["name"], "phase": pod.get("status", {}).get("phase"),
                      "node": pod["spec"].get("nodeName")} for pod in pods],
            "groups": [{"name": group["metadata"]["name"], "spec": group["spec"],
                        "status": group.get("status", {})} for group in groups],
            "hypernodes": [{"name": item["metadata"]["name"], "spec": item["spec"]}
                           for item in get("hypernodes", cluster=True)["items"]],
            "allocatable": {name: get("node", name, cluster=True)["status"]["allocatable"][RESOURCE]
                            for name in NODES},
            "requested_per_pod": 6, "replicas": 2,
            "events": [{"object": event["involvedObject"]["name"], "reason": event.get("reason"),
                        "message": event.get("message"), "component": event.get("source", {}).get("component"),
                        "event_time": event.get("eventTime") or event.get("lastTimestamp")
                        or event["metadata"].get("creationTimestamp")}
                       for event in events],
        }

    def publish(evidence, pending):
        bulk(ES, INDEX, [evidence], ("run_id", "phase"))
        labels = f'run_id="{run_id}",namespace="{NAMESPACE}"'
        tmp = metrics.with_suffix(".tmp")
        tmp.write_text(f"sre_topology_job_pending{{{labels}}} {pending}\n"
                       f"sre_topology_snapshot_timestamp_seconds{{{labels}}} {time.time()}\n")
        tmp.replace(metrics)

    apply({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE}})
    for name, node in zip(leaves, NODES):
        apply(hypernode(name, 1, "Node", [node]))
    rule = provision(token, args.group_id, "SREDemoTopologyPending", Path(__file__).with_name("topology_alert.yaml"))
    create_index(ES, INDEX, {"keyword": "run_id phase", "date": "@timestamp"})
    apply(workload(run_id))
    print(run_id, flush=True)

    def blocked():
        evidence = snapshot("blocked")
        return evidence if (len(evidence["pods"]) == 2 and evidence["groups"]
                            and not any(pod["node"] for pod in evidence["pods"])
                            and any(event["reason"] == "Unschedulable" and "0/1 nodes" in (event["message"] or "")
                                    and RESOURCE in (event["message"] or "") for event in evidence["events"])
                            and all(any(node in (event["message"] or "") for event in evidence["events"])
                                    for node in NODES)) else None

    before = wait_for(blocked, 50)
    publish(before, 1)
    write_record(output, record, blocked=before)
    event = wait_for(lambda: get_event(token, "/alert-cur-events/list", rule, run_id), 75)
    chat = request("/assistant/chat/new", {"page": "explorer"}, token)
    turn = request("/assistant/message/new", {"chat_id": chat["chat_id"], "query": {
        "content": f"用 sre-demo-elasticsearch 查询 {INDEX} 索引的 run_id={run_id}（keyword）和 phase=blocked。"
                   "根据实际 Volcano Job、PodGroup、HyperNode、Events 及节点容量，解释为何 Pods Pending。"
                   "引用具体事件，区分整体资源不足与拓扑约束。隔离集群证据来自该索引，直接使用快照完成调查。"
                   "时间只引用快照中明确给出的字段。Pod 状态来自仿真。",
        "action": {"key": "general_chat"},
    }}, token)
    write_record(output, record, alert=event, turn=turn)
    apply(hypernode(parent, 2, "HyperNode", leaves))

    def scheduled():
        evidence = snapshot("scheduled")
        return evidence if len(evidence["pods"]) == 2 and {
            pod["node"] for pod in evidence["pods"]
        } == set(NODES) else None

    after = wait_for(scheduled, 50)
    if after["job_uid"] != before["job_uid"] or after["allocatable"] != before["allocatable"]:
        raise RuntimeError("job identity or node capacity changed during the topology control")
    publish(after, 0)
    recovery = wait_for(lambda: get_recovery(token, rule, run_id, event), 55)
    if recovery["hash"] != event["hash"]:
        raise RuntimeError("recovery fingerprint differs from the triggering alert")
    write_record(output, record, scheduled=after, recovery=recovery)

    def completed():
        result = request("/assistant/message/detail", turn, token)
        return result if result.get("is_finish") else None

    result = wait_for(completed, 150)
    write_record(output, record, assistant_result=result)
    answers = [x["content"] for x in result.get("response", []) if x.get("content_type") == "markdown"]
    if not answers or not result.get("executed_tools") or "max iterations reached" in answers[-1]:
        raise RuntimeError(f"assistant diagnosis did not finish: {output}")
    report = args.state / f"{run_id}-report.md"
    report.write_text(answers[-1] + "\n")
    write_record(output, record, report=report.name)
    print("Recovered and reported:", output, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--run-id", help="resume an unmodified Pending workload")
    parser.add_argument("--group-id", type=int, default=1)
    args = parser.parse_args()
    password = os.getenv("SRE_DEMO_N9E_PASSWORD") or getpass.getpass("夜莺密码：")
    token = request("/auth/login", {"username": os.getenv("SRE_DEMO_N9E_USER", "root"),
                                    "password": password})["access_token"]
    run(args, token)
