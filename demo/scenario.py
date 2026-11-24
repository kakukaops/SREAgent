"""Run a CPU Job and copy its structured training logs to the demo data sources."""
import argparse
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.request import Request, urlopen

NAMESPACE = "sre-demo"
TRAINER = """
import datetime
import json
import os
import sys
import time

pod = os.environ["POD_NAME"]
uid = os.environ["POD_UID"]
rank = int(os.environ["JOB_COMPLETION_INDEX"])
failing = os.environ["FAIL_RANK_ONE"] == "true" and rank == 1
for step in range(1, 5):
    latency = 0.4 if failing and step == 4 else 0.1
    time.sleep(latency)
    print(json.dumps({
        "@timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "pod": pod, "pod_uid": uid, "rank": rank, "step": step, "step_seconds": latency,
        "message": "simulated data loader failure" if failing and step == 4 else "step completed",
        "level": "ERROR" if failing and step == 4 else "INFO"
    }), flush=True)
sys.exit(42 if failing else 0)
"""


def kubectl(*args, body=None):
    return subprocess.check_output(
        ["kubectl", "-n", NAMESPACE, *args], input=body, text=True, timeout=30,
    )


def run(workdir, elasticsearch, healthy=False):
    pod_variables = [
        {"name": name, "valueFrom": {"fieldRef": {"fieldPath": field}}}
        for name, field in [("POD_NAME", "metadata.name"), ("POD_UID", "metadata.uid")]
    ]
    pod_variables.append({"name": "FAIL_RANK_ONE", "value": str(not healthy).lower()})
    job = json.loads(kubectl("create", "-o", "json", "-f", "-", body=json.dumps({
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"generateName": "demo-train-"},
        "spec": {
            "parallelism": 2, "completions": 2, "completionMode": "Indexed",
            "backoffLimitPerIndex": 1, "activeDeadlineSeconds": 120,
            "template": {"spec": {
                "restartPolicy": "Never",
                "containers": [{
                    "name": "trainer", "image": "python:3.12.9-slim",
                    "command": ["python", "-c", TRAINER], "env": pod_variables,
                }],
            }},
        },
    })))
    name = job["metadata"]["name"]
    uid = job["metadata"]["uid"]
    print(f"Created Job {name} ({uid})", flush=True)
    deadline = time.monotonic() + 150
    expected = "Complete" if healthy else "Failed"
    while time.monotonic() < deadline:
        current = json.loads(kubectl("get", "job", name, "-o", "json"))
        conditions = current.get("status", {}).get("conditions", [])
        if any(condition["type"] == expected and condition["status"] == "True" for condition in conditions):
            break
        time.sleep(2)
    else:
        raise RuntimeError(f"Job {name} did not reach {expected}")

    pods = json.loads(kubectl("get", "pods", "-l", f"batch.kubernetes.io/controller-uid={uid}", "-o", "json"))
    samples = []
    documents = []
    for pod in pods["items"]:
        pod_name = pod["metadata"]["name"]
        lines = kubectl("logs", pod_name).splitlines()
        if not lines:
            raise RuntimeError(f"Pod {pod_name} emitted no training events")
        for line in lines:
            document = json.loads(line)
            document.update(job_name=name, job_uid=uid, namespace=NAMESPACE, source="cpu_demo")
            documents.append(document)
        last = documents[-1]
        labels = f'job_name="{name}",pod="{pod_name}",rank="{last["rank"]}",pod_uid="{last["pod_uid"]}"'
        samples.append(f'sre_demo_last_step_seconds{{{labels}}} {last["step_seconds"]}')
        samples.append(f'sre_demo_worker_failed{{{labels}}} {int(last["level"] == "ERROR")}')

    ndjson = "\n".join(
        line for document in documents for line in (
            json.dumps({"index": {"_index": "sre-demo-training",
                                  "_id": f'{document["pod_uid"]}-{document["step"]}'}}),
            json.dumps(document),
        )
    ) + "\n"
    request = Request(elasticsearch + "/_bulk?refresh=wait_for", data=ndjson.encode(),
                      headers={"Content-Type": "application/x-ndjson"})
    with urlopen(request, timeout=30) as response:
        if json.load(response)["errors"]:
            raise RuntimeError("Elasticsearch rejected one or more training events")
    metrics = workdir / "metrics"
    metrics.mkdir(parents=True, exist_ok=True)
    temporary = metrics / "metrics.tmp"
    temporary.write_text("\n".join(samples) + "\n")
    temporary.replace(metrics / "metrics")
    print(f"在夜莺助手输入：{name} 是否正常结束？" if healthy else
          f"在夜莺助手输入：{name} 刚才为什么中断？查找最早异常的 Pod 和 rank。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--elasticsearch", default=os.getenv("SRE_DEMO_ES", "http://127.0.0.1:19200"))
    parser.add_argument("--healthy", action="store_true")
    options = parser.parse_args()
    run(options.workdir, options.elasticsearch, options.healthy)
