"""Serve evidence and diagnosis tools to the Nightingale assistant."""
import hmac
from contextlib import ExitStack
import json
import os
import sqlite3
from datetime import timedelta
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from modules.common.tool_contract import JOB_NAME, NAMESPACE, TASK_ID, ToolError
from modules.profiling.src.profile_analysis import ProfileAnalysis
from modules.profiling.src.training_profile import read_profile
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


def kubectl_read(*args, **kwargs):
    from modules.cluster_inspection.src.diagnostics import kubectl_read as read
    return read(*args, **kwargs)


def enabled_modules():
    choices = {"cluster_inspection", "step_trace"}
    selected = {name.strip() for name in os.getenv("SRE_DIAGNOSIS_MODULES", "cluster_inspection,step_trace").split(",")}
    if not selected <= choices:
        raise ValueError("invalid SRE_DIAGNOSIS_MODULES")
    return selected


class Tools:
    def __init__(self, database, read_kubernetes, namespace=NAMESPACE, job_kind="batch", clusterops=None):
        self.namespace = namespace
        self.enabled = enabled_modules()
        self.cluster = None
        self.inspections = None
        if "cluster_inspection" in self.enabled:
            from modules.cluster_inspection.src.diagnostics import ClusterDiagnostics
            self.cluster = ClusterDiagnostics(database, read_kubernetes, namespace, job_kind, clusterops)
        self.profile_analysis = ProfileAnalysis()
        self.investigations = None

    @property
    def clusterops(self):
        return self.cluster.clusterops if self.cluster else None

    @clusterops.setter
    def clusterops(self, value):
        self.cluster.clusterops = value

    def context(self, name):
        if not self.cluster:
            raise ToolError(404, "cluster inspection disabled")
        return self.cluster.context(name)

    def call(self, tool, args, *, include_visualization=False, owner=None):
        if self.inspections is not None:
            from modules.cluster_inspection.src.service import TOOLS
            if tool in TOOLS:
                return self.inspections.call(tool, args, owner)
        if tool == "analyze_fault_window" and "step_trace" not in self.enabled:
            return {"status": "unconfigured"}
        if tool in {"submit_fault_alert", "submit_nightingale_fault_alert", "get_fault_investigation",
                    "list_fault_investigations"}:
            if "step_trace" not in self.enabled or self.investigations is None:
                return {"status": "unconfigured"}
            try:
                if tool == "submit_fault_alert":
                    return self.investigations.submit_alert(args)
                if tool == "submit_nightingale_fault_alert":
                    from modules.step_trace.src.investigation.investigations import nightingale_alert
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
                    from modules.step_trace.src.isolation.fault_isolation import read_fault_window
                    if "event_time" in args:
                        from modules.step_trace.src.evidence.observed_window import LOOKBACK, read_observed_window
                        from modules.observability.src.a3_native_logs import INDEX as DEVICE_EVENT_INDEX
                        live = is_live_simulation(args)
                        if live:
                            from modules.simulation.src.live_diagnosis import INDEX as LIVE_TRAINING_INDEX, STEP_METRIC as LIVE_STEP_METRIC
                            from modules.step_trace.src.investigation.investigations import rank_visualization_link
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

        if not self.cluster:
            raise ToolError(404, "cluster inspection disabled")
        if self.inspections and tool in {"start_faultdiag", "get_faultdiag_result", "get_training_context", "query_k8s"}:
            try:
                result = self.cluster.call_cluster_tool(tool, args, owner=owner, authorize=self.inspections.job_access)
            except ToolError as exc:
                self.inspections.audit(owner, tool, args.get("task_id", args.get("job_name", "")), exc.status)
                raise
            self.inspections.audit(owner, tool, result.get("task_id", args.get("job_name", "")), 200)
            return result
        return self.cluster.call_cluster_tool(tool, args, owner=owner)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def send_json(self, status, response):
        body = json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode()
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
            inspection_alert = self.path == "/inspections/alert"
            token = getattr(self.server, "inspection_alert_token", "") if inspection_alert else self.server.token
            if not token:
                raise ToolError(404, "endpoint disabled")
            expected = f"Bearer {token}".encode()
            supplied = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(supplied, expected):
                raise ToolError(401, "unauthorized")
            if not inspection_alert and self.path != "/inspections/report" and not self.path.startswith("/tools/"):
                raise ToolError(404, "unknown endpoint")
            alert_endpoint = self.path in {"/tools/submit_fault_alert", "/tools/submit_nightingale_fault_alert"}
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= (64 * 1024 if alert_endpoint or inspection_alert else 4096):
                raise ToolError(400, "invalid request size")
            args = json.loads(self.rfile.read(size))
            if not isinstance(args, dict):
                raise ToolError(400, "expected a JSON object")
            if inspection_alert:
                api = self.server.tools.inspections
                if not api:
                    raise ToolError(404, "inspection disabled")
                try:
                    result = api.submit_alert(args)
                except ToolError as exc:
                    api.audit("callback", "alert", args.get("event_id", ""), exc.status)
                    raise
                self.send_json(200, result)
                return
            tool = self.path.removeprefix("/tools/")
            owner = bytes.fromhex(self.headers.get("X-SRE-N9E-User", "")).decode("utf-8")
            if self.path == "/inspections/report":
                if set(args) != {"task_id"} or not self.server.tools.inspections:
                    raise ToolError(404, "inspection report unavailable")
                body = self.server.tools.inspections.report(args["task_id"], owner)
                if len(body) > 32 * 1024 * 1024:
                    raise ToolError(413, "use local JSONL report export")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename=inspection.html")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            result = self.server.tools.call(tool, args, owner=owner)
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
    with ExitStack() as stack, ThreadingHTTPServer(address, Handler) as server:
        server.token = os.environ["SRE_TOOLS_TOKEN"]
        if not server.token:
            raise ValueError("set SRE_TOOLS_TOKEN")
        namespace = os.getenv("SRE_TOOLS_NAMESPACE", NAMESPACE)
        job_kind = os.getenv("SRE_TOOLS_JOB_KIND", "batch")
        database = os.getenv("SRE_TOOLS_DATABASE", "demo-tasks.sqlite3")
        inspection_db = database
        tenant = os.getenv("SRE_INSPECTION_TENANT")
        if tenant:
            if not JOB_NAME.fullmatch(tenant):
                raise ValueError("invalid inspection tenant")
            inspection_db += "." + tenant
        url = os.getenv("SRE_CLUSTEROPS_URL")
        if not JOB_NAME.fullmatch(namespace):
            raise ValueError("invalid tool namespace")
        enabled = enabled_modules()
        backend = None
        if "cluster_inspection" in enabled:
            from modules.cluster_inspection.src.clusterops import ClusterOps
            from modules.cluster_inspection.src.mindcluster import RESOURCES
            if job_kind not in {"batch", *RESOURCES}:
                raise ValueError("invalid tool job kind")
            if url:
                backend = ClusterOps(inspection_db, url, int(os.getenv("SRE_CLUSTEROPS_TIMEOUT", "1200")))
        server.tools = Tools(inspection_db, partial(kubectl_read, namespace=namespace), namespace, job_kind, backend)
        registry = os.getenv("SRE_INSPECTION_REGISTRY")
        if "cluster_inspection" in enabled and registry:
            from modules.cluster_inspection.src.service import Inspections
            attachment = None
            if os.getenv("SRE_DEMO_VIEW_ATTACHMENT") == "1":
                from modules.cluster_view.src import attachment
            server.tools.inspections = Inspections(inspection_db + ".inspections", namespace, registry, attachment=attachment)
            stack.callback(server.tools.inspections.close)
        if "step_trace" not in enabled:
            server.serve_forever()
            return
        from modules.step_trace.src.investigation.investigations import Investigations
        from modules.step_trace.src.investigation.rolling import DEFAULT_BUDGET_SECONDS
        budget = int(os.getenv("SRE_FAULT_REVIEW_BUDGET_SECONDS", str(DEFAULT_BUDGET_SECONDS)))
        investigations = Investigations(database, namespace,
                                       partial(server.tools.call, "analyze_fault_window", include_visualization=True),
                                       budget_seconds=budget,
                                       visualization_url=os.getenv("SRE_RANK_VISUALIZATION_URL"),
                                       visualization_route=os.getenv("SRE_RANK_VISUALIZATION_ROUTE"))
        server.tools.investigations = investigations
        # Manual investigations only. Never start the manifest polling loop.
        stop = investigations.start()
        try:
            server.serve_forever()
        finally:
            stop.set()


if __name__ == "__main__":
    main()
