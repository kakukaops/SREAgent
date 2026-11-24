"""Run a CPU scenario and ingest each Step while the Job is running."""
import argparse
import datetime as dt
import hashlib
import json
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if __package__:
    from .scenario import kubectl
else:
    from scenario import kubectl

PHASES = {"data_load", "compute", "collective"}
LOG_INDEX = "sre-training-steps-v1"
TOPOLOGY_INDEX = "sre-training-topology-v1"
CLUSTER = "local-kind"
NS = "sre-demo"


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def es(url, path, payload, method="POST"):
    ndjson = isinstance(payload, bytes)
    body = payload if ndjson else json.dumps(payload).encode()
    req = Request(url + path, body, {"Content-Type": "application/x-ndjson" if ndjson else "application/json"},
                  method=method)
    for attempt in range(3):
        try:
            with urlopen(req, timeout=10) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in {429, 502, 503, 504} or attempt == 2:
                raise
            error.close()
        except OSError:
            if attempt == 2:
                raise
        time.sleep(attempt + 1)


def create_index(url, name, fields):
    properties = {name: {"type": kind} for kind, names in fields.items() for name in names.split()}
    try:
        es(url, "/" + name, {"mappings": {"properties": properties}}, "PUT")
    except HTTPError as error:
        with error:
            if error.code != 400 or json.load(error)["error"]["type"] != "resource_already_exists_exception":
                raise


def bulk(url, index, documents, keys):
    lines = []
    for doc in documents:
        ident = hashlib.sha256(json.dumps([doc[key] for key in keys]).encode()).hexdigest()
        lines.extend((json.dumps({"index": {"_id": ident}}), json.dumps(doc)))
    if lines and es(url, f"/{index}/_bulk?refresh=wait_for", ("\n".join(lines) + "\n").encode())["errors"]:
        raise RuntimeError(f"Elasticsearch rejected documents in {index}")


def publish_metrics(directory, identity, latest, complete):
    labels = ",".join(f"{key}={json.dumps(value)}" for key, value in identity.items())
    lines = []
    if complete:
        lines.extend([
            f"sre_training_step_duration_seconds{{{labels}}} {max(row['step_duration_seconds'] for row in complete)}",
            f"sre_training_last_step_timestamp_seconds{{{labels}}} {max(dt.datetime.fromisoformat(row['@timestamp']).timestamp() for row in complete)}",
        ])
    for (rank, phase), row in sorted(latest.items()):
        dimensions = f'{labels},rank="{rank}",phase="{phase}"'
        lines.append(f'sre_training_phase_duration_seconds{{{dimensions}}} {row["duration_seconds"]}')
        lines.append(f'sre_training_phase_cpu_seconds{{{dimensions}}} {row["process_cpu_seconds"]}')
    path = directory / "slow"
    temporary = path.with_suffix(".tmp")
    temporary.write_text("\n".join(lines) + "\n")
    temporary.replace(path)


def run(state, url, healthy=False):
    shared = {"keyword": "cluster_id namespace run_id job_name job_uid attempt_id pod_uid node_name rank_role source",
              "integer": "rank"}
    create_index(url, LOG_INDEX, {**shared, "keyword": shared["keyword"] + " phase",
                 "integer": "rank step_id", "date": "@timestamp phase_start ingested_at",
                 "double": "duration_seconds step_duration_seconds process_cpu_seconds"})
    create_index(url, TOPOLOGY_INDEX, {**shared, "keyword": shared["keyword"] + " npu_device_id hccl_rank",
                 "date": "@timestamp valid_from ingested_at"})
    metrics = state / "metrics"
    metrics.mkdir(parents=True, exist_ok=True)
    run_id = "slow-" + uuid.uuid4().hex[:12]
    identity = {"cluster_id": CLUSTER, "namespace": NS, "run_id": run_id}
    worker = Path(__file__).with_name("slow_worker.py").read_text()
    job = json.loads(kubectl("create", "-o", "json", "-f", "-", body=json.dumps({
        "apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": run_id, "labels": {"run_id": run_id}},
        "spec": {"backoffLimit": 0, "activeDeadlineSeconds": 150, "template": {
            "metadata": {"labels": {"run_id": run_id}},
            "spec": {"restartPolicy": "Never", "containers": [{
                "name": "trainer", "image": "python:3.12.9-slim", "imagePullPolicy": "IfNotPresent",
                "command": ["python", "-u", "-c", worker],
                "env": [{"name": "HEALTHY", "value": "1" if healthy else "0"}],
            }]}},
        }
    })))
    uid = job["metadata"]["uid"]
    print(run_id, flush=True)
    deadline = time.monotonic() + 155
    base = None
    latest = {}
    steps = {}
    seen = 0
    while time.monotonic() < deadline:
        pods = json.loads(kubectl("get", "pods", "-l", f"batch.kubernetes.io/controller-uid={uid}",
                                  "-o", "json"))["items"]
        if not pods or pods[0]["status"].get("phase") == "Pending":
            time.sleep(1)
            continue
        pod = pods[0]
        containers = pod.get("status", {}).get("containerStatuses", [])
        if not containers or "waiting" in containers[0].get("state", {}):
            time.sleep(1)
            continue
        if base is None:
            metadata = pod["metadata"]
            base = dict(identity, job_name=run_id, job_uid=uid, pod_uid=metadata["uid"],
                        attempt_id=metadata["uid"] + ":initial", node_name=pod["spec"]["nodeName"],
                        rank_role="worker")
            bulk(url, TOPOLOGY_INDEX, [
                dict(base, rank=rank, npu_device_id=str(rank + 3), hccl_rank=str(rank),
                     source="synthetic", **{"@timestamp": now(), "valid_from": metadata["creationTimestamp"],
                                            "ingested_at": now()})
                for rank in range(2)
            ], ("cluster_id", "namespace", "run_id", "attempt_id", "rank"))
        lines = kubectl("logs", pod["metadata"]["name"]).splitlines()
        docs = []
        for line in lines[seen:]:
            row = json.loads(line)
            if row["phase"] not in PHASES or row["rank"] not in {0, 1}:
                raise RuntimeError("unexpected worker telemetry")
            docs.append(dict(base, **row, ingested_at=now(), source="cpu_measured"))
        bulk(url, LOG_INDEX, docs, ("cluster_id", "namespace", "run_id", "attempt_id", "rank", "step_id", "phase"))
        seen = len(lines)
        for row in docs:
            latest[row["rank"], row["phase"]] = row
            if row["phase"] == "collective":
                steps.setdefault(row["step_id"], {})[row["rank"]] = row
        completed = max((step for step, ranks in steps.items() if len(ranks) == 2), default=None)
        publish_metrics(metrics, identity, latest, list(steps[completed].values()) if completed else [])
        phase = pod["status"]["phase"]
        if phase in {"Succeeded", "Failed"}:
            if phase != "Succeeded" or completed != 90 or seen != 540:
                raise RuntimeError(f"incomplete telemetry: phase={phase}, records={seen}")
            print(f"{run_id}: {seen} phase events indexed", flush=True)
            return
        time.sleep(2)
    raise TimeoutError(f"run {run_id} did not finish")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--es", default="http://127.0.0.1:19200")
    parser.add_argument("--healthy", action="store_true")
    options = parser.parse_args()
    run(options.state, options.es, options.healthy)
