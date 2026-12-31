"""Local management UI for importing operator-published Profile batches."""
import gzip
import hashlib
from html import escape
import json
import os
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from modules.admin.src.handoff import Handoff
from modules.admin.src.recovery import Policy
from modules.common.training_identity import IDENTIFIER
from modules.common.investigation_view import DASHBOARD_ROUTE, rank_visualization_link
from modules.profiling.src.import_mounted_profile import read_batch
from modules.profiling.src.import_training_profile import publish_profile


class ProfileAdmin:
    def __init__(self, root, registry, namespace, nightingale_url=None, replay_directory=None,
                 diagnosis_directory=None, investigation_db=None, handoff=None):
        self.root = root.resolve(strict=True)
        self.registry = registry.resolve()
        if not self.root.is_dir() or self.registry.is_relative_to(self.root):
            raise ValueError("configure a capture directory and a separate writable registry")
        self.namespace = namespace
        self.investigation_db = investigation_db
        self.handoff = handoff
        self.publication = None
        if nightingale_url:
            url = urlsplit(nightingale_url)
            if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
                raise ValueError("configure an HTTP(S) Nightingale URL")
        self.nightingale_url = nightingale_url
        self.simulation = None
        self.replay = None
        if replay_directory:
            from modules.simulation.src.replay_control import ReplayControl
            self.replay = ReplayControl(replay_directory, diagnosis_directory, namespace)

    def directory(self, value):
        if not isinstance(value, str) or not value or len(value) > 1024:
            raise ValueError("select a relative directory")
        path = Path(value)
        if path.is_absolute() or ".." in path.parts:
            raise PermissionError("directory is outside the capture root")
        candidate = self.root / path
        if candidate.resolve(strict=True) != candidate:
            raise PermissionError("symbolic links are outside the directory policy")
        if not candidate.is_dir():
            raise ValueError("path must be a directory")
        return candidate

    def rank_dashboard(self):
        if self.investigation_db is None or not self.nightingale_url:
            return None
        route_file = self.root / "live-evidence" / "rank-dashboard.route"
        try:
            route = route_file.read_text().strip()
        except OSError:
            return None
        if not DASHBOARD_ROUTE.fullmatch(route):
            return None
        configured = urlsplit(self.nightingale_url)
        return f"{configured.scheme}://{configured.netloc}", route, route_file

    def rank_investigations(self, task_id=None, attempt_id=None, step_id=None):
        if self.investigation_db is None:
            return {"enabled": False}
        uri = Path(self.investigation_db).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            query = """SELECT id, request, result FROM fault_investigations
                       WHERE namespace=? AND origin='alert' AND status='completed'
                         AND json_extract(request,'$.cluster_id')='synthetic-a3'
                         AND json_extract(request,'$.run_id')='a3-live'
                         AND json_type(result,'$.diagnosis.rank_visualization')='object'"""
            if task_id is None and attempt_id is None:
                rows = db.execute(query + " ORDER BY created_at DESC LIMIT 20", (self.namespace,))
                return {"enabled": True, "tasks": [
                    {"task_id": row["id"], "identity": json.loads(row["request"])} for row in rows
                ]}
            if task_id is not None:
                row = db.execute(query + " AND id=?", (self.namespace, task_id)).fetchone()
            else:
                row = db.execute(query + """ AND json_extract(request,'$.attempt_id')=?
                                            AND json_extract(request,'$.step_id')=?
                                            ORDER BY created_at DESC LIMIT 1""",
                                 (self.namespace, attempt_id, step_id)).fetchone()
        if row is None:
            return {"enabled": True, "status": "not_found"}
        diagnosis = json.loads(row["result"])["diagnosis"]
        return {"enabled": True, "status": "available", "task_id": row["id"],
                "identity": json.loads(row["request"]),
                "plot": diagnosis["rank_visualization"], "screening": diagnosis["report"]["diagnosis"]["rank_screening"],
                "candidates": diagnosis["report"]["diagnosis"]["candidates"]}

    def request(self, action, data):
        if action.startswith("inspection-"):
            if self.publication is None:
                raise PermissionError("inspection management disabled")
            return self.publication.request(action, data)
        if action.startswith("handoff-"):
            if self.handoff is None:
                raise PermissionError("handoff service disabled")
            return self.handoff.request(action, data)
        if action == "rank-investigations":
            task_id = data.get("task_id")
            if "task_id" in data and (not isinstance(task_id, str) or len(task_id) != 32
                                      or any(character not in "0123456789abcdef" for character in task_id)):
                raise ValueError("无效的调查任务编号")
            attempt_id, step_id = data.get("attempt_id"), data.get("step_id")
            if "attempt_id" in data or "step_id" in data:
                if (task_id is not None or not isinstance(attempt_id, str) or not IDENTIFIER.fullmatch(attempt_id)
                        or not isinstance(step_id, str) or not step_id.isascii() or not step_id.isdecimal()
                        or len(step_id) > 12):
                    raise ValueError("无效的运行轮次或 Step")
            return self.rank_investigations(task_id, attempt_id, step_id)
        if action in {"replay-status", "replay-start", "replay-stop", "replay-inject"}:
            if self.replay is None:
                return {"enabled": False}
            try:
                if action == "replay-inject":
                    fault = data.get("fault")
                    if not isinstance(fault, str):
                        raise ValueError("请选择模拟故障")
                    return {"enabled": True, **self.replay.inject(fault)}
                running = {"replay-status": None, "replay-start": True, "replay-stop": False}[action]
                return {"enabled": True, **self.replay.status(running)}
            except OSError as error:
                raise RuntimeError("无法更新模拟回放状态或写入诊断数据") from error
        batch = self.directory(data.get("path", "."))
        if action == "browse":
            children = sorted(entry.name for entry in batch.iterdir()
                              if not entry.name.startswith(".") and not entry.is_symlink() and entry.is_dir())
            manifest = batch / "profile-batch.json"
            return {"path": batch.relative_to(self.root).as_posix(), "directories": children[:200],
                    "truncated": len(children) > 200, "nightingale_url": self.nightingale_url,
                    "batch": not manifest.is_symlink() and manifest.is_file()}
        identity, encoded = read_batch(batch, self.registry, self.namespace)
        summary = json.loads(encoded)
        fingerprint = hashlib.sha256(encoded).hexdigest()
        result = {"identity": identity, "coverage": summary["coverage"],
                  "trace_ref": summary["trace_ref"], "fingerprint": fingerprint}
        if action == "import":
            if data.get("fingerprint") != fingerprint:
                raise FileExistsError("批次内容已变化，请重新预览后确认")
            _, created = publish_profile(self.registry, identity, encoded, mounted_batch=True)
            result["status"] = "imported" if created else "already_registered"
        return result


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def respond(self, status, mime, body, *, attachment=None, compressed=False):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        if compressed:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def json_response(self, status, data):
        self.respond(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode())

    def do_GET(self):
        assets = {"/": ("index.html", "text/html"),
                  "/simulation.html": ("simulation.html", "text/html"),
                  "/simulation.js": ("simulation.js", "text/javascript"),
                  "/admin-api.js": ("admin-api.js", "text/javascript"),
                  "/inspection.html": ("inspection.html", "text/html"),
                  "/inspection.js": ("inspection.js", "text/javascript"),
                  "/inspection.css": ("inspection.css", "text/css"),
                  "/handoff.html": ("handoff.html", "text/html"),
                  "/handoff.js": ("handoff.js", "text/javascript"),
                  "/handoff.css": ("handoff.css", "text/css"),
                  "/admin.js": ("admin.js", "text/javascript"),
                  "/admin.css": ("admin.css", "text/css"),
                  "/rank-analysis.js": ("rank-analysis.js", "text/javascript"),
                  "/rank-analysis.css": ("rank-analysis.css", "text/css")}
        requested = urlsplit(self.path)
        if requested.path.startswith(("/cluster-view.", "/api/cluster-view/")):
            if not self.server.local_demo or not self.server.admin.simulation:
                return self.json_response(404, {"error":"未启用巡检仿真"})
            from modules.cluster_view.src.api import serve
            return serve(self, requested)
        if requested.path == "/api/sim-rank-evidence":
            windows=getattr(self.server.admin.simulation,"rank_windows",None) if self.server.local_demo else None
            if not windows or not windows.info:
                return self.json_response(404, {"error":"尚无千卡窗口"})
            return self.respond(200,"application/gzip",windows.path.read_bytes(),attachment="a3-1024-rank.json.gz")
        if requested.path in ("/inspection-results.html","/inspection-results.js","/api/sim-results","/api/sim-latest-report"):
            sim = self.server.admin.simulation
            if not self.server.local_demo or not sim:
                return self.json_response(404, {"error":"未启用模拟环境"})
            if requested.path == "/api/sim-results":
                return self.json_response(200,dict(snapshot=sim.results.data,ok=sim.results.ok,
                                                    running=sim.control.read()["running"]))
            if requested.path == "/api/sim-latest-report":
                latest = sim.results.data
                end = parse_qs(requested.query).get("end",[str(latest["end_ms"]) if latest else "0"])[0]
                html = sim.results.report(int(end)) if end.isdecimal() and len(end)<=14 else None
                if not html:
                    return self.json_response(404, {"error":"暂无报告或该窗口已过期，请刷新证据页"})
                return self.respond(200,"text/html; charset=utf-8",html,attachment=f"inspection-{end}.html")
            assets["/inspection-results.html"]=("inspection-results.html","text/html")
            assets["/inspection-results.js"]=("inspection-results.js","text/javascript")
        if requested.path in ("/api/pc-sim-targets", "/api/pc-fixture-targets", "/api/pc-die-targets"):
            if not (self.server.local_demo and self.server.admin.simulation and
                    os.getenv("SRE_ADMIN_PC_SAMPLING") == "1"):
                return self.json_response(404, {"error":"未启用本机采集配置"})
            control = self.server.admin.simulation.control
            if not control.read()["running"]:
                return self.json_response(200, [])
            if requested.path == "/api/pc-die-targets":
                return self.json_response(200, [{"targets":[f"127.0.0.1:{self.server.server_port}"]}])
            if requested.path == "/api/pc-fixture-targets":
                return self.json_response(200, [{"targets":["127.0.0.1:18088"]}])
            targets = [{"targets":[f"127.0.0.1:{self.server.server_port}"],
                        "labels":{"__scrape_interval__":f"{control.pc_interval()}s"}}]
            return self.json_response(200, targets)
        if requested.path in ("/api/sim-metrics","/api/sim-die-base") and self.server.local_demo and self.server.admin.simulation:
            sim = self.server.admin.simulation
            body = sim.basic_metrics() if requested.path == "/api/sim-die-base" else sim.metrics()
            # Only the workstation scrape opts in. Preserve raw responses for other consumers.
            encodings = self.headers.get("Accept-Encoding", "").lower().split(",")
            if body and requested.query == "compact=1" and any(e.strip()=="gzip" for e in encodings):
                return self.respond(200, "text/plain; version=0.0.4",
                                    gzip.compress(body, compresslevel=1), compressed=True)
            return self.respond(200, "text/plain; version=0.0.4", body)
        simulation_enabled = self.server.admin.replay is not None or (
            self.server.local_demo and self.server.admin.simulation is not None)
        if requested.path == "/simulation.html" and not simulation_enabled:
            return self.json_response(404, {"error": "未启用模拟环境"})
        dashboard = self.server.admin.rank_dashboard() if requested.path in ("/", "/simulation.html") else None
        unified=self.server.local_demo and getattr(self.server.admin.simulation,"rank_windows",None)
        if unified:
            dashboard=None
        if dashboard and requested.query and self.server.local_demo:
            parameters = parse_qs(requested.query)
            identifiers = {key: parameters[value][0] for key, value in
                           (("task_id", "rank_task"), ("attempt_id", "rank_attempt"), ("step_id", "rank_step"))
                           if value in parameters}
            try:
                host = urlsplit("//" + self.headers.get("Host", "")).hostname
            except ValueError:
                host = None
            if identifiers and host in {"127.0.0.1", "localhost"}:
                try:
                    result = self.server.admin.request("rank-investigations", identifiers)
                    if result.get("status") == "available":
                        base, _, route_file = dashboard
                        location = rank_visualization_link(result["identity"], base, route_file)
                        if location:
                            self.send_response(302)
                            self.send_header("Location", location)
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                except (ValueError, OSError, sqlite3.Error):
                    pass
        asset = assets.get(requested.path)
        if asset is None:
            return self.json_response(404, {"error": "页面未找到"})
        name, mime = asset
        body = (Path(__file__).parent / "admin_ui" / name).read_bytes()
        if name in ("index.html", "simulation.html", "inspection.html"):
            if name == "simulation.html" and self.server.admin.nightingale_url:
                endpoint=urlsplit(self.server.admin.nightingale_url)
                base=escape(f"{endpoint.scheme}://{endpoint.netloc}",quote=True)
                body = body.replace(b"http://127.0.0.1:17086/dashboards/", (base+"/dashboards/").encode())
            if simulation_enabled:
                body = body.replace(b'id="simulation" hidden', b'id="simulation"')
            if self.server.admin.publication:
                body = body.replace(b'id="inspection" hidden', b'id="inspection"')
            if self.server.admin.handoff is not None:
                body = body.replace(b'id="handoff" hidden', b'id="handoff"')
            if self.server.admin.replay is not None and not unified:
                body = body.replace(b'id="replay" hidden', b'id="replay"')
                body = body.replace(b'id="fault-simulation" hidden', b'id="fault-simulation"')
            if unified:
                body=body.replace(b'id="rank-window" hidden',b'id="rank-window"')
                start=body.find(b'<details id="legacy-lab"')
                if start!=-1:
                    body=body[:start]+body[body.index(b'</details>',start)+len(b'</details>'):]
            elif dashboard:
                base, route, _ = dashboard
                link = escape(base + route, quote=True).encode()
                body = body.replace(b'id="rank-dashboard" hidden', b'id="rank-dashboard" href="' + link + b'"')
            elif self.server.admin.investigation_db is not None:
                body = body.replace(b'id="rank-analysis" hidden', b'id="rank-analysis"')
            if self.server.local_demo:
                if self.server.admin.simulation:
                    body = body.replace(b'id="cluster-view" hidden', b'id="cluster-view"')
                    body = body.replace(b'id="inspection-sim" hidden', b'id="inspection-sim"')
                body = body.replace(b'<body>', b'<body data-local-demo>')

        self.respond(200, mime + "; charset=utf-8", body)

    def do_POST(self):
        action = self.path.removeprefix("/api/")
        if action == self.path or action not in {
            "sim-rank-window", "sim-status", "sim-start", "sim-stop", "sim-inject", "sim-report", "sim-interval",
            "inspection-read", "inspection-preview", "inspection-publish",
            "browse", "preview", "import", "replay-status", "replay-start", "replay-stop", "replay-inject",
            "rank-investigations", "handoff-list", "handoff-detail", "handoff-confirm", "handoff-receipt",
        }:
            action = None
        if action is None or (action.startswith("sim-") and
                              not (self.server.local_demo and self.server.admin.simulation)):
            return self.json_response(404, {"error": "接口未找到"})
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if origin and origin not in (f"http://{host}", f"https://{host}"):
            return self.json_response(403, {"error": "请从当前后台页面提交"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            limit = 16 * 1024**2 if action.startswith("inspection-") else 8192
            if not 0 < size <= limit or self.headers.get_content_type() != "application/json":
                raise ValueError("无效的请求体")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("无效的请求体")
            if action == "sim-rank-window":
                sim=self.server.admin.simulation
                if not sim.rank_windows or data:
                    raise ValueError("仅支持当前千卡模拟窗口")
                return self.json_response(200,sim.rank_windows.capture(sim.control))
            if action == "sim-report":
                html = self.server.admin.simulation.report(data.get("seconds"))
                return self.respond(200, "text/html; charset=utf-8", html,
                                    attachment=f'inspection-{data["seconds"]}s.html')
            if action.startswith("sim-"):
                sim = self.server.admin.simulation
                pc = os.getenv("SRE_ADMIN_PC_SAMPLING") == "1"
                if action == "sim-interval":
                    if not pc:
                        return self.json_response(404, {"error":"未启用本机采集配置"})
                    sim.set_interval(data.get("seconds"))
                    action = "sim-status"
                result = sim.update(action, data)
                if pc:
                    result.update(sim.sampling_status())
                return self.json_response(200, result)
            result = self.server.admin.request(action, data)
        except PermissionError:
            self.json_response(403, {"error": "目录或命名空间未获授权"})
        except FileExistsError as error:
            self.json_response(409, {"error": str(error)})
        except FileNotFoundError:
            self.json_response(404, {"error": "目录或采集文件不存在"})
        except (ValueError, sqlite3.Error, RuntimeError) as error:
            self.json_response(400, {"error": str(error)})
        except OSError:
            self.json_response(500, {"error": "无法读取文件或写入登记目录"})
        else:
            self.json_response(200, result)


def main():
    local_demo = os.getenv("SRE_ADMIN_LOCAL_DEMO") == "1"
    replay_directory = os.getenv("SRE_ADMIN_REPLAY_DIRECTORY")
    diagnosis_directory = os.getenv("SRE_ADMIN_DIAGNOSIS_DIRECTORY")
    handoff = None
    if not local_demo and os.getenv("SRE_ADMIN_HANDOFF_DB"):
        handoff = Handoff(os.environ["SRE_ADMIN_INVESTIGATION_DB"], os.environ["SRE_ADMIN_HANDOFF_DB"],
                          os.environ["SRE_ADMIN_HANDOFF_ROOT"], os.environ["SRE_TOOLS_NAMESPACE"],
                          int(os.getenv("SRE_ADMIN_HANDOFF_MAX_AGE_SECONDS", "30")),
                          policy=Policy(
                              steps=int(os.getenv("SRE_ADMIN_RECOVERY_STEPS", "5")),
                              step_ratio=float(os.getenv("SRE_ADMIN_RECOVERY_STEP_RATIO", "1.10")),
                              throughput_ratio=float(os.getenv("SRE_ADMIN_RECOVERY_THROUGHPUT_RATIO", "0.90")),
                              max_age=int(os.getenv("SRE_ADMIN_RECOVERY_MAX_AGE_SECONDS", "60")),
                              sla_seconds=int(os.getenv("SRE_ADMIN_RECOVERY_SLA_SECONDS", "0"))))
    admin = ProfileAdmin(Path(os.environ["SRE_ADMIN_CAPTURE_ROOT"]),
                         Path(os.environ["SRE_PROFILE_ROOT"]), os.environ["SRE_TOOLS_NAMESPACE"],
                         os.getenv("SRE_ADMIN_NIGHTINGALE_URL"),
                         Path(replay_directory) if replay_directory else None,
                         Path(diagnosis_directory) if diagnosis_directory else None,
                         os.getenv("SRE_ADMIN_INVESTIGATION_DB") if local_demo else None, handoff=handoff)
    if local_demo and os.getenv("SRE_ADMIN_SIMULATION_DIRECTORY"):
        from modules.simulation.src.inspection_live import InspectionSimulation
        admin.simulation = InspectionSimulation(Path(os.environ["SRE_ADMIN_SIMULATION_DIRECTORY"]))
    if os.getenv("SRE_ADMIN_INSPECTION_ROOT") and (not local_demo or os.getenv("SRE_ADMIN_SIMULATION_DIRECTORY")):
        from modules.cluster_inspection.src.publication import Publication
        admin.publication = Publication(os.environ["SRE_ADMIN_INSPECTION_ROOT"],
                                        os.getenv("SRE_ADMIN_INSPECTION_NAMESPACE") or admin.namespace)
    address = (os.getenv("SRE_ADMIN_BIND", "127.0.0.1"), int(os.getenv("SRE_ADMIN_PORT", "8090")))
    with ThreadingHTTPServer(address, Handler) as server:
        server.local_demo = local_demo
        server.admin = admin
        server.serve_forever()


if __name__ == "__main__":
    main()
