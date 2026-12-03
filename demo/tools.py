"""HTTP tool service for the CPU training interruption demo."""
import hmac
import json
import os
import re
import sqlite3
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __package__:
    from .profile_analysis import ProfileAnalysis
    from .training_profile import read_profile
    from .clusterops import ClusterOps
    from .mindcluster import RESOURCES, ranktable_candidates
else:
    from profile_analysis import ProfileAnalysis
    from training_profile import read_profile
    from clusterops import ClusterOps
    from mindcluster import RESOURCES, ranktable_candidates

NAMESPACE = "sre-demo"
MAX_RESULT_BYTES = 240 * 1024
JOB_NAME = re.compile(r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?")
TASK_ID = re.compile(r"[a-f0-9]{32}")


class ToolError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Tools:
    def __init__(self, database, read_kubernetes, namespace=NAMESPACE, job_kind="batch", clusterops=None):
        self.database = database
        self.read = read_kubernetes
        self.namespace = namespace
        self.job_kind = job_kind
        self.clusterops = clusterops
        self.profile_analysis = ProfileAnalysis()
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS task (
                id TEXT PRIMARY KEY, job_uid TEXT, pod_uid TEXT, created REAL,
                evidence TEXT, UNIQUE(job_uid, pod_uid)
            )""")

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database, isolation_level="IMMEDIATE")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def context(self, name):
        resource, api_version, kind = RESOURCES.get(self.job_kind, ("jobs", "batch/v1", "Job"))
        job = self.read(resource, name)
        if self.job_kind != "batch" and (job.get("apiVersion"), job.get("kind")) != (api_version, kind):
            raise ToolError(502, "unexpected MindCluster job type")
        uid = job["metadata"]["uid"]
        pods = []
        labels = f"batch.kubernetes.io/controller-uid={uid}" if self.job_kind == "batch" else None
        owned = [pod for pod in self.read("pods", labels=labels)["items"]
                 if any(owner.get("uid") == uid for owner in pod["metadata"].get("ownerReferences", []))]
        configmap = None
        if self.job_kind != "batch":
            try:
                configmap = self.read("configmaps", f"rings-config-{name}")
            except ToolError as error:
                if error.status not in {403, 404}:
                    raise
        for pod in owned:
            metadata = pod["metadata"]
            status = pod.get("status", {})
            pods.append({
                "name": metadata["name"],
                "uid": metadata["uid"],
                "created_at": metadata["creationTimestamp"],
                "index": metadata.get("annotations", {}).get("batch.kubernetes.io/job-completion-index"),
                "node": pod.get("spec", {}).get("nodeName"),
                "phase": status.get("phase"),
                "containers": [{
                    "name": container["name"],
                    "restart_count": container.get("restartCount", 0),
                    "termination": container.get("state", {}).get("terminated"),
                    "previous_termination": container.get("lastState", {}).get("terminated"),
                } for container in status.get("containerStatuses", [])],
            })
            if self.job_kind != "batch":
                annotations = metadata.get("annotations", {})
                pods[-1].update(
                    pod_rank=annotations.get("ascend/job-rank", annotations.get("rank")),
                    host_ip=status.get("hostIP"),
                    ranktable_scope="current_host_candidates" if configmap and status.get("phase") == "Running" else "unavailable",
                    npu_rank_candidates=ranktable_candidates(configmap, pod, uid)
                    if configmap and status.get("phase") == "Running" else [],
                )
        pods.sort(key=lambda pod: (pod["created_at"], pod["uid"]))
        observed_attempts = {}
        for pod in pods:
            index = pod["index"]
            if index is not None:
                observed_attempts[index] = observed_attempts.get(index, 0) + 1
                pod["observed_attempt"] = observed_attempts[index]
        return {"source": "kubernetes", "namespace": self.namespace, "job_name": name,
                "job_kind": kind, "job_api_version": api_version,
                "historical_npu_mapping": "unavailable" if self.job_kind != "batch" else "not_applicable",
                "job_uid": uid, "job_status": job.get("status", {}), "pods": pods}

    def call(self, tool, args):
        if tool == "get_profile_analysis":
            task_id = args.get("task_id")
            if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
                raise ToolError(400, "invalid task_id")
            return self.profile_analysis.get(task_id)
        if tool in {"get_training_profile", "analyze_training_profile"}:
            try:
                if tool == "analyze_training_profile":
                    return self.profile_analysis.submit(args, self.namespace)
                return read_profile(os.getenv("SRE_PROFILE_ROOT"), self.namespace, args)
            except PermissionError as error:
                raise ToolError(403, str(error)) from error
            except ValueError as error:
                raise ToolError(400, str(error)) from error

        if tool == "get_faultdiag_result":
            task_id = args.get("task_id")
            if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
                raise ToolError(400, "invalid task_id")
            if self.clusterops:
                result = self.clusterops.get(task_id)
                if result is not None:
                    return result
            with self.connect() as db:
                row = db.execute("SELECT created, evidence FROM task WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise ToolError(404, "diagnostic task not found")
            created, evidence = row
            result = {"task_id": task_id, "source": "synthetic", "status": "running"}
            if time.time() >= created + 2:
                result.update(status="completed", report=json.loads(evidence))
            return result

        if tool not in {"get_training_context", "query_k8s", "start_faultdiag"}:
            raise ToolError(404, "unknown tool")
        name = args.get("job_name")
        if not isinstance(name, str) or not JOB_NAME.fullmatch(name):
            raise ToolError(400, "invalid job_name")
        context = self.context(name)
        if tool == "get_training_context":
            return context
        if tool == "query_k8s":
            uids = [context["job_uid"], *(pod["uid"] for pod in context["pods"])]
            events = []

            def read_events(uid):
                return self.read("events", fields=f"involvedObject.uid={uid}")["items"]

            with ThreadPoolExecutor(max_workers=4) as pool:
                for batch in pool.map(read_events, uids[:8]):
                    for event in batch:
                        events.append({key: event.get(key) for key in (
                            "involvedObject", "reason", "message", "firstTimestamp", "lastTimestamp", "eventTime",
                        )})
            return {"source": "kubernetes", "namespace": self.namespace, "events": events[:100],
                    "truncated": len(uids) > 8 or len(events) > 100}

        pod = next((pod for pod in context["pods"] if pod["uid"] == args.get("pod_uid")), None)
        if not pod or not any(
            (container["termination"] or {}).get("exitCode", 0) != 0
            for container in pod["containers"]
        ):
            raise ToolError(422, "diagnosis requires a verified failed Pod UID")
        if self.clusterops:
            # Recheck name-to-UID before handing the name-scoped request to ClusterOps.
            resource = RESOURCES.get(self.job_kind, ("jobs",))[0]
            if self.read(resource, name)["metadata"]["uid"] != context["job_uid"]:
                raise ToolError(409, "job name now resolves to a different UID")
            task_id = self.clusterops.submit({
                "job_name": name, "namespace": self.namespace, "job_uid": context["job_uid"],
                "pod_uid": pod["uid"], "pod_name": pod["name"], "node": pod["node"],
            })
            if task_id is None:
                raise ToolError(429, "ClusterOps is processing another investigation")
            return self.call("get_faultdiag_result", {"task_id": task_id})
        evidence = {"job_uid": context["job_uid"], "pod_uid": pod["uid"],
                    "node": pod["node"], "summary": "Synthetic diagnostic result for the CPU scenario. No Ascend hardware was examined."}
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO task VALUES (?, ?, ?, ?, ?)",
                       (uuid.uuid4().hex, context["job_uid"], pod["uid"], time.time(), json.dumps(evidence)))
            task_id, = db.execute("SELECT id FROM task WHERE job_uid=? AND pod_uid=?",
                                  (context["job_uid"], pod["uid"])).fetchone()
        return self.call("get_faultdiag_result", {"task_id": task_id})


def kubectl_read(resource, name=None, *, labels=None, fields=None, namespace=NAMESPACE):
    command = ["kubectl", "--namespace", namespace, "--request-timeout=4s", "get", resource]
    if name is not None:
        command.append(name)
    if labels is not None:
        command.extend(["--selector", labels])
    if fields is not None:
        command.extend(["--field-selector", fields])
    try:
        result = subprocess.run(command + ["-o", "json"], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ToolError(503, "Kubernetes query unavailable") from error
    if result.returncode:
        if b"(Forbidden)" in result.stderr:
            raise ToolError(403, "Kubernetes resource forbidden")
        if b"(NotFound)" in result.stderr:
            raise ToolError(404, "Kubernetes resource not found")
        raise ToolError(502, "Kubernetes query failed")
    return json.loads(result.stdout)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def send_json(self, status, response):
        body = json.dumps(response, ensure_ascii=False).encode()
        if len(body) > MAX_RESULT_BYTES:
            status = HTTPStatus.BAD_GATEWAY
            body = b'{"error":"query result too large"}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            expected = f"Bearer {self.server.token}".encode()
            supplied = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(supplied, expected):
                raise ToolError(401, "unauthorized")
            if not self.path.startswith("/tools/"):
                raise ToolError(404, "unknown endpoint")
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ToolError(400, "invalid request size")
            args = json.loads(self.rfile.read(size))
            if not isinstance(args, dict):
                raise ToolError(400, "expected a JSON object")
            result = self.server.tools.call(self.path.removeprefix("/tools/"), args)
        except ToolError as error:
            self.send_json(error.status, {"error": str(error)})
        except (ValueError, TimeoutError):
            self.send_json(400, {"error": "invalid request"})
        else:
            self.send_json(200, result)


def main():
    address = (os.getenv("SRE_TOOLS_BIND", "127.0.0.1"), int(os.getenv("SRE_TOOLS_PORT", "8086")))
    with ThreadingHTTPServer(address, Handler) as server:
        server.token = os.environ["SRE_TOOLS_TOKEN"]
        if not server.token:
            raise ValueError("set SRE_TOOLS_TOKEN")
        from functools import partial
        namespace = os.getenv("SRE_TOOLS_NAMESPACE", NAMESPACE)
        job_kind = os.getenv("SRE_TOOLS_JOB_KIND", "batch")
        database = os.getenv("SRE_TOOLS_DATABASE", "demo-tasks.sqlite3")
        url = os.getenv("SRE_CLUSTEROPS_URL")
        if not JOB_NAME.fullmatch(namespace) or job_kind not in {"batch", *RESOURCES}:
            raise ValueError("invalid tool namespace or job kind")
        if job_kind != "batch" and not url:
            raise ValueError("MindCluster job mode requires SRE_CLUSTEROPS_URL")
        backend = ClusterOps(database, url, int(os.getenv("SRE_CLUSTEROPS_TIMEOUT", "1200"))) if url else None
        server.tools = Tools(database, partial(kubectl_read, namespace=namespace), namespace, job_kind, backend)
        server.serve_forever()


if __name__ == "__main__":
    main()
