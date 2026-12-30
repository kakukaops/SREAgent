"""Read Kubernetes training evidence and dispatch diagnosis tasks."""
import json
import sqlite3
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from modules.cluster_inspection.src.mindcluster import RESOURCES, ranktable_candidates

from modules.common.tool_contract import JOB_NAME, NAMESPACE, TASK_ID, ToolError


class ClusterDiagnostics:
    def __init__(self, database, read_kubernetes, namespace=NAMESPACE, job_kind="batch", clusterops=None):
        self.database = database
        self.read = read_kubernetes
        self.namespace = namespace
        self.job_kind = job_kind
        self.clusterops = clusterops
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS synthetic_faultdiag (
                id TEXT PRIMARY KEY, job_uid TEXT, pod_uid TEXT, created REAL,
                evidence TEXT, owner TEXT NOT NULL, namespace TEXT NOT NULL,
                UNIQUE(namespace, owner, job_uid, pod_uid)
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

    def call_cluster_tool(self, tool, args, *, owner=None, authorize=None):
        if tool in {"start_faultdiag", "get_faultdiag_result"}:
            if not isinstance(owner, str) or not owner.strip():
                raise ToolError(403, "authenticated Nightingale user required")
            expected = {"task_id"} if tool == "get_faultdiag_result" else {"job_name", "pod_uid"}
            if set(args) != expected:
                raise ToolError(400, "invalid diagnostic parameters")
        if tool == "get_faultdiag_result":
            task_id = args.get("task_id")
            if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
                raise ToolError(400, "invalid task_id")
            if self.clusterops:
                result = self.clusterops.get(task_id, owner=owner, namespace=self.namespace)
                if result is not None:
                    if authorize:
                        target = result["requested_target"]
                        authorize(owner, target["job_name"], target["job_uid"])
                    return result
            with self.connect() as db:
                row = db.execute(
                    "SELECT created, evidence FROM synthetic_faultdiag WHERE id=? AND owner=? AND namespace=?",
                    (task_id, owner, self.namespace),
                ).fetchone()
            if row is None:
                raise ToolError(404, "diagnostic task not found")
            created, evidence = row
            if authorize:
                stored = json.loads(evidence)
                authorize(owner, stored.get("job_name"), stored["job_uid"])
            result = {"task_id": task_id, "source": "synthetic", "status": "running"}
            if time.time() >= created + 2:
                result.update(status="completed", report=json.loads(evidence))
            return result

        if tool not in {"get_training_context", "query_k8s", "start_faultdiag"}:
            raise ToolError(404, "unknown tool")
        name = args.get("job_name")
        if not isinstance(name, str) or not JOB_NAME.fullmatch(name):
            raise ToolError(400, "invalid job_name")
        if authorize:
            authorize(owner, name)
        context = self.context(name)
        if authorize:
            authorize(owner, name, context["job_uid"])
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
            }, owner=owner)
            if task_id is None:
                raise ToolError(429, "ClusterOps is processing another investigation")
            return self.call_cluster_tool("get_faultdiag_result", {"task_id": task_id}, owner=owner, authorize=authorize)
        if self.job_kind != "batch":
            raise ToolError(503, "FaultDiag requires a configured ClusterOps backend")
        evidence = {"job_name": name, "job_uid": context["job_uid"], "pod_uid": pod["uid"],
                    "node": pod["node"], "summary": "Synthetic diagnostic result for the CPU scenario. No Ascend hardware was examined."}
        with self.connect() as db:
            identity = (self.namespace, owner, context["job_uid"], pod["uid"])
            db.execute("""INSERT OR IGNORE INTO synthetic_faultdiag
                          (id, created, evidence, namespace, owner, job_uid, pod_uid) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                       (uuid.uuid4().hex, time.time(), json.dumps(evidence), *identity))
            task_id, = db.execute("""SELECT id FROM synthetic_faultdiag
                                     WHERE namespace=? AND owner=? AND job_uid=? AND pod_uid=?""", identity).fetchone()
        return self.call_cluster_tool("get_faultdiag_result", {"task_id": task_id}, owner=owner, authorize=authorize)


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
