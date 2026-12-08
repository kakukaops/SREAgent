"""Replay an A5 SuperPod DeviceInfo fault through Nightingale."""
import argparse
import getpass
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from demos.live_slow_step import bulk, create_index, now
from modules.assistant.src.provision_datasources import request
from demos.slow_demo import get_event, get_recovery, provision, write_record
from modules.assistant.src.tools import Tools, kubectl_read

NODE = "kwok-node-a5x8-superpod-0-0-0"
CARD = "Ascend910-0"
NAMESPACE = "sre-demo"
INDEX = "sre-a5-device-events-v1"
ES = "http://127.0.0.1:19200"


def kubectl(config, *args, payload=None):
    return subprocess.check_output(
        ["kubectl", "--kubeconfig", str(config), "--request-timeout=5s", *args],
        input=payload, text=True, timeout=10,
    )


def wait_for(check, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(2)
    raise TimeoutError("timed out waiting for drill milestone")


def run(args, token):
    if kubectl(args.admin, "config", "current-context").strip() != "kind-sreagent-npu-sim":
        raise ValueError("this drill requires the isolated simulator")
    node = json.loads(kubectl(args.admin, "get", "node", NODE, "-o", "json"))
    if node["metadata"]["labels"]["accelerator-type"] != "900SuperPod-A5-8":
        raise ValueError("target is not an A5 simulator node")
    rule = provision(token, args.group_id, "SREDemoA5NPUFault", Path(__file__).with_name("a5_alert.yaml"))
    create_index(ES, INDEX, {
        "keyword": "run_id node device fault_code fault_level phase source pod assignment",
        "date": "@timestamp",
    })
    run_id = "a5-" + uuid.uuid4().hex[:12]
    print(f"Drill {run_id}, rule {rule}", flush=True)
    output = args.state / f"{run_id}-result.json"
    record = {"run_id": run_id, "rule_id": rule}
    metrics = args.state / "metrics" / "a5"
    cm = "mindx-dl-deviceinfo-" + NODE
    job = {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": run_id, "namespace": NAMESPACE},
        "spec": {"backoffLimit": 0, "template": {
            "metadata": {"annotations": {"huawei.com/Ascend910": CARD}},
            "spec": {"nodeName": NODE, "restartPolicy": "Never", "containers": [{
                "name": "training", "image": "python:3.12.9-slim",
                "resources": {"limits": {"huawei.com/Ascend910": "1"}},
            }]},
        }},
    }
    kubectl(args.admin, "create", "-f", "-", payload=json.dumps(job))
    os.environ["KUBECONFIG"] = str(args.reader)
    tools = Tools(args.state / "a5-tools.sqlite3", kubectl_read)
    context = wait_for(lambda: (value if (value := tools.context(run_id))["pods"] else None), 25)
    pod_name = context["pods"][0]["name"]
    # The reader's event list and Job access are used independently of the injector.
    events = tools.call("query_k8s", {"job_name": run_id})
    pod = json.loads(kubectl(args.reader, "-n", NAMESPACE, "get", "pods", "-o", "json"))
    pod = next(item for item in pod["items"] if item["metadata"]["name"] == pod_name)
    assignment = pod["metadata"]["annotations"].get("huawei.com/Ascend910", "")
    write_record(output, record, status="collecting", context=context, events=events)

    def snapshot(phase):
        raw = kubectl(args.reader, "-n", "kube-system", "get", "configmap", cm,
                      "-o", "jsonpath={.data.DeviceInfoCfg}")
        faults = json.loads(json.loads(raw)["DeviceInfo"]["DeviceList"]["huawei.com/Ascend910-Fault"])
        fault = next((item for item in faults if item["npu_name"] == CARD), {})
        expected = phase == "fault"
        if bool(fault) != expected:
            raise RuntimeError(f"unexpected fault state during {phase}")
        doc = {"@timestamp": now(), "run_id": run_id, "phase": phase,
               "source": "kwok_simulator", "node": NODE, "device": CARD,
               "configmap": cm, "pod": pod_name, "assignment": assignment,
               "fault_code": fault.get("fault_code"), "fault_level": fault.get("fault_level"),
               "fault_time": fault.get("fault_time_and_level_map")}
        bulk(ES, INDEX, [doc], ("run_id", "phase"))
        labels = f'run_id="{run_id}",node="{NODE}",device="{CARD}"'
        pending = metrics.with_suffix(".tmp")
        pending.write_text(f"sre_simulated_npu_fault{{{labels}}} {int(expected)}\n"
                           f"sre_simulated_npu_snapshot_timestamp_seconds{{{labels}}} {time.time()}\n")
        pending.replace(metrics)
        print("Evidence", phase, doc["fault_code"], flush=True)
        return doc

    def inject(level):
        subprocess.run(
            [sys.executable, str(args.simulator / "inject_fault.py"), "--node", NODE,
             "--cards", CARD, "--level", level],
            env=dict(os.environ, KUBECONFIG=str(args.admin)), check=True,
            stdout=subprocess.DEVNULL, timeout=15,
        )

    snapshot("baseline")
    active = lambda: get_event(token, "/alert-cur-events/list", rule, run_id)
    time.sleep(8)
    if active():
        raise RuntimeError("healthy baseline generated an alert")
    inject("SubHealthFault")
    try:
        fault = snapshot("fault")
        event = wait_for(active, 80)
        write_record(output, record, alert=event, status="triggered")
        print(f"Alert {event['id']} fired", flush=True)
        chat = request("/assistant/chat/new", {"page": "explorer"}, token)
        turn = request("/assistant/message/new", {
            "chat_id": chat["chat_id"],
            "query": {"content": (
                f"调查模拟 A5 NPU 告警，run_id={run_id}，指纹={event['hash']}。"
                f"用 sre-demo-elasticsearch 查询索引 {INDEX}，run_id 是 keyword，"
                "查询该 run_id 的 phase=fault 文档。引用实际的节点、设备、故障码、时间、"
                "Pod 和分配记录，区分模拟设备证据与真实硬件故障。不要根据告警摘要猜测。"
            ), "action": {"key": "general_chat"}},
        }, token)
        write_record(output, record, turn=turn, status="submitted")
        print(f"Investigation chat {chat['chat_id']} submitted", flush=True)
    finally:
        inject("Recover")
        snapshot("recovered")

    recovery = wait_for(lambda: get_recovery(token, rule, run_id, event), 55)
    write_record(output, record, recovery=recovery, status="recovered")
    print("Alert recovered", recovery["hash"], flush=True)

    def completed():
        result = request("/assistant/message/detail", turn, token)
        return result if result.get("is_finish") else None

    result = wait_for(completed, 150)
    write_record(output, record, assistant_result=result)
    answers = [item["content"] for item in result.get("response", []) if item.get("content_type") == "markdown"]
    if (result.get("err_msg") or not result.get("executed_tools") or not answers
            or not all(value in answers[-1] for value in (NODE, CARD, fault["fault_code"]))):
        write_record(output, record, status="failed")
        raise RuntimeError(f"assistant did not return matching evidence: {output}")
    report = args.state / f"{run_id}-report.md"
    report.write_text(answers[-1] + "\n")
    write_record(output, record, report=report.name, status="completed")
    print(f"Verified report: {report}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("state", "admin", "reader", "simulator"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--group-id", type=int, default=1)
    args = parser.parse_args()
    password = os.getenv("SRE_DEMO_N9E_PASSWORD") or getpass.getpass("夜莺密码：")
    token = request("/auth/login", {"username": os.getenv("SRE_DEMO_N9E_USER", "root"),
                                    "password": password})["access_token"]
    run(args, token)
