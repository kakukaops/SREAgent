"""Serve evidence and diagnosis tools to the Nightingale assistant."""
import hmac
import json
import os
import sqlite3
from datetime import timedelta
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from modules.cluster_diagnostics.src.clusterops import ClusterOps
from modules.cluster_diagnostics.src.diagnostics import (
    ClusterDiagnostics, JOB_NAME, NAMESPACE, TASK_ID, ToolError, kubectl_read,
)
from modules.cluster_diagnostics.src.mindcluster import RESOURCES
from modules.fault_isolation.src.fault_isolation import read_fault_window
from modules.fault_isolation.src.investigations import Investigations, nightingale_alert, rank_visualization_link
from modules.fault_isolation.src.observed_window import LOOKBACK, read_observed_window
from modules.observability.src.a3_native_logs import INDEX as DEVICE_EVENT_INDEX
from modules.profiling.src.profile_analysis import ProfileAnalysis
from modules.profiling.src.training_profile import read_profile
from modules.simulation.src.live_diagnosis import INDEX as LIVE_TRAINING_INDEX, STEP_METRIC as LIVE_STEP_METRIC
from modules.topology.src.training_topology import read_topology

MAX_RESULT_BYTES = 240 * 1024


def read_evidence(reader, root_env, registry, namespace, args):
    if is_live_simulation(args) and registry == "topology":
        return reader(os.getenv("SRE_LIVE_DIAGNOSIS_TOPOLOGY"), namespace, args)
    diagnosis_root = os.getenv("SRE_SYNTHETIC_DIAGNOSIS_ROOT")
    if diagnosis_root and args.get("cluster_id") == "synthetic-a3":
        result = reader(Path(diagnosis_root) / registry, namespace, args)
        if result["status"] != "not_found":
            return result
    return reader(os.getenv(root_env), namespace, args)


def is_live_simulation(args):
    return args.get("cluster_id") == "synthetic-a3" and args.get("run_id") == "a3-live"


class Tools(ClusterDiagnostics):
    def __init__(self, database, read_kubernetes, namespace=NAMESPACE, job_kind="batch", clusterops=None):
        super().__init__(database, read_kubernetes, namespace, job_kind, clusterops)
        self.profile_analysis = ProfileAnalysis()
        self.investigations = None

    def call(self, tool, args, *, include_visualization=False):
        if tool in {"submit_fault_alert", "submit_nightingale_fault_alert", "get_fault_investigation",
                    "list_fault_investigations"}:
            if self.investigations is None:
                return {"status": "unconfigured"}
            try:
                if tool == "submit_fault_alert":
                    return self.investigations.submit_alert(args)
                if tool == "submit_nightingale_fault_alert":
                    return self.investigations.submit_alert(nightingale_alert(args))
                if tool == "list_fault_investigations":
                    return self.investigations.recent()
                return self.investigations.get(args.get("task_id"))
            except PermissionError as error:
                raise ToolError(403, str(error)) from error
            except ValueError as error:
                raise ToolError(400, str(error)) from error
        if tool == "get_profile_analysis":
            task_id = args.get("task_id")
            if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
                raise ToolError(400, "invalid task_id")
            return self.profile_analysis.get(task_id)
        if tool in {"get_training_profile", "analyze_training_profile", "get_training_topology",
                    "analyze_fault_window"}:
            try:
                if tool == "analyze_training_profile":
                    return self.profile_analysis.submit(args, self.namespace)
                if tool == "analyze_fault_window":
                    if "event_time" in args:
                        live = is_live_simulation(args)
                        prometheus = os.getenv("SRE_LIVE_DIAGNOSIS_PROMETHEUS_URL" if live
                                               else "SRE_DIAGNOSIS_PROMETHEUS_URL")
                        elasticsearch = os.getenv("SRE_LIVE_DIAGNOSIS_ELASTICSEARCH_URL" if live
                                                  else "SRE_DIAGNOSIS_ELASTICSEARCH_URL")
                        observed = read_observed_window(
                            prometheus, elasticsearch,
                            LIVE_TRAINING_INDEX if live else os.getenv("SRE_DIAGNOSIS_ES_INDEX", "sre-training-evidence-v1"),
                            LIVE_STEP_METRIC if live else os.getenv("SRE_DIAGNOSIS_STEP_METRIC", "sre_training_step_duration_seconds"),
                            self.namespace, args,
                            lambda identity: read_evidence(
                                read_topology, "SRE_TOPOLOGY_ROOT", "topology", self.namespace, identity),
                            resource_prefix=os.getenv("SRE_DIAGNOSIS_RESOURCE_PREFIX"),
                            device_event_index=os.getenv("SRE_DIAGNOSIS_DEVICE_EVENT_INDEX", DEVICE_EVENT_INDEX),
                            lookback=timedelta(days=1) if live else LOOKBACK,
                            include_visualization=include_visualization and live,
                        )
                        if live and observed.get("report", {}).get("diagnosis", {}).get("rank_screening"):
                            link = rank_visualization_link(args, os.getenv("SRE_RANK_VISUALIZATION_URL"),
                                                           os.getenv("SRE_RANK_VISUALIZATION_ROUTE"))
                            if link:
                                observed["rank_visualization_url"] = link
                        return observed
                    return read_evidence(read_fault_window, "SRE_FAULT_WINDOW_ROOT", "fault-windows", self.namespace, args)
                if tool == "get_training_topology":
                    return read_evidence(read_topology, "SRE_TOPOLOGY_ROOT", "topology", self.namespace, args)
                return read_profile(os.getenv("SRE_PROFILE_ROOT"), self.namespace, args)
            except PermissionError as error:
                raise ToolError(403, str(error)) from error
            except ValueError as error:
                raise ToolError(400, str(error)) from error

        return self.call_cluster_tool(tool, args)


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
            alert_endpoint = self.path in {"/tools/submit_fault_alert", "/tools/submit_nightingale_fault_alert"}
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= (64 * 1024 if alert_endpoint else 4096):
                raise ToolError(400, "invalid request size")
            args = json.loads(self.rfile.read(size))
            if not isinstance(args, dict):
                raise ToolError(400, "expected a JSON object")
            result = self.server.tools.call(self.path.removeprefix("/tools/"), args)
        except ToolError as error:
            self.send_json(error.status, {"error": str(error)})
        except (ValueError, TimeoutError):
            self.send_json(400, {"error": "invalid request"})
        except sqlite3.Error:
            code = 429 if self.path == "/tools/submit_nightingale_fault_alert" else 503
            self.send_json(code, {"error": "investigation storage unavailable"})
        else:
            code = 429 if result.get("status") == "queue_full" else 200
            if self.path == "/tools/submit_fault_alert" and result.get("status") == "queued":
                code = 202
            elif alert_endpoint and result.get("status") == "not_found":
                code = 429 if self.path == "/tools/submit_nightingale_fault_alert" else 404
            self.send_json(code, result)


def main():
    address = (os.getenv("SRE_TOOLS_BIND", "127.0.0.1"), int(os.getenv("SRE_TOOLS_PORT", "8086")))
    with ThreadingHTTPServer(address, Handler) as server:
        server.token = os.environ["SRE_TOOLS_TOKEN"]
        if not server.token:
            raise ValueError("set SRE_TOOLS_TOKEN")
        namespace = os.getenv("SRE_TOOLS_NAMESPACE", NAMESPACE)
        job_kind = os.getenv("SRE_TOOLS_JOB_KIND", "batch")
        database = os.getenv("SRE_TOOLS_DATABASE", "demo-tasks.sqlite3")
        url = os.getenv("SRE_CLUSTEROPS_URL")
        if not JOB_NAME.fullmatch(namespace) or job_kind not in {"batch", *RESOURCES}:
            raise ValueError("invalid tool namespace or job kind")
        backend = ClusterOps(database, url, int(os.getenv("SRE_CLUSTEROPS_TIMEOUT", "1200"))) if url else None
        server.tools = Tools(database, partial(kubectl_read, namespace=namespace), namespace, job_kind, backend)
        investigations = Investigations(database, namespace,
                                       partial(server.tools.call, "analyze_fault_window", include_visualization=True),
                                       visualization_url=os.getenv("SRE_RANK_VISUALIZATION_URL"),
                                       visualization_route=os.getenv("SRE_RANK_VISUALIZATION_ROUTE"))
        server.tools.investigations = investigations
        interval = int(os.getenv("SRE_FAULT_PATROL_INTERVAL_SECONDS", "300"))
        if interval < 1:
            raise ValueError("patrol interval must be positive")
        stop = investigations.start(os.getenv("SRE_FAULT_PATROL_MANIFEST"), interval)
        try:
            server.serve_forever()
        finally:
            stop.set()


if __name__ == "__main__":
    main()
