"""Local management UI for importing operator-published Profile batches."""
import hashlib
import hmac
from html import escape
import json
import os
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from modules.common.training_identity import IDENTIFIER
from modules.fault_isolation.src.investigations import DASHBOARD_ROUTE, rank_visualization_link
from modules.simulation.src.replay_control import ReplayControl
from modules.profiling.src.import_mounted_profile import read_batch
from modules.profiling.src.import_training_profile import publish_profile


class ProfileAdmin:
    def __init__(self, root, registry, namespace, nightingale_url=None, replay_directory=None,
                 diagnosis_directory=None, investigation_db=None):
        self.root = root.resolve(strict=True)
        self.registry = registry.resolve()
        if not self.root.is_dir() or self.registry.is_relative_to(self.root):
            raise ValueError("configure a capture directory and a separate writable registry")
        self.namespace = namespace
        self.investigation_db = investigation_db
        if nightingale_url:
            url = urlsplit(nightingale_url)
            if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
                raise ValueError("configure an HTTP(S) Nightingale URL")
        self.nightingale_url = nightingale_url
        self.replay = ReplayControl(replay_directory, diagnosis_directory, namespace) if replay_directory else None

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

    def respond(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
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
                  "/admin.js": ("admin.js", "text/javascript"),
                  "/admin.css": ("admin.css", "text/css"),
                  "/rank-analysis.js": ("rank-analysis.js", "text/javascript"),
                  "/rank-analysis.css": ("rank-analysis.css", "text/css")}
        requested = urlsplit(self.path)
        dashboard = self.server.admin.rank_dashboard() if requested.path == "/" else None
        if dashboard and requested.query and self.server.authorization is None:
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
        if name == "index.html":
            if self.server.admin.replay is not None:
                body = body.replace(b'id="replay" hidden', b'id="replay"')
                body = body.replace(b'id="fault-simulation" hidden', b'id="fault-simulation"')
            if dashboard:
                base, route, _ = dashboard
                link = escape(base + route, quote=True).encode()
                body = body.replace(b'id="rank-dashboard" hidden', b'id="rank-dashboard" href="' + link + b'"')
            elif self.server.admin.investigation_db is not None:
                body = body.replace(b'id="rank-analysis" hidden', b'id="rank-analysis"')
            if self.server.authorization is None:
                body = body.replace(b'<body>', b'<body data-local-demo>')
                body = body.replace(b'id="admin-credentials"', b'id="admin-credentials" hidden')

        self.respond(200, mime + "; charset=utf-8", body)

    def do_POST(self):
        action = self.path.removeprefix("/api/")
        if action == self.path or action not in {
            "browse", "preview", "import", "replay-status", "replay-start", "replay-stop", "replay-inject",
            "rank-investigations",
        }:
            action = None
        if action is None:
            return self.json_response(404, {"error": "接口未找到"})
        supplied = self.headers.get("Authorization", "").encode()
        if self.server.authorization is None:
            host = self.headers.get("Host", "")
            origin = self.headers.get("Origin")
            try:
                allowed = urlsplit("//" + host).hostname in {"127.0.0.1", "localhost"}
            except ValueError:
                allowed = False
            if not allowed or (origin and origin != f"http://{host}"):
                return self.json_response(403, {"error": "请从本机打开演示后台"})
        elif not hmac.compare_digest(supplied, self.server.authorization):
            return self.json_response(401, {"error": "管理凭据无效"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192 or self.headers.get_content_type() != "application/json":
                raise ValueError("无效的请求体")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("无效的请求体")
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
    token = os.getenv("SRE_ADMIN_TOKEN", "")
    if not local_demo and (len(token) < 32 or hmac.compare_digest(token, os.getenv("SRE_TOOLS_TOKEN", ""))):
        raise ValueError("use an independent management token with at least 32 characters")
    replay_directory = os.getenv("SRE_ADMIN_REPLAY_DIRECTORY")
    diagnosis_directory = os.getenv("SRE_ADMIN_DIAGNOSIS_DIRECTORY")
    admin = ProfileAdmin(Path(os.environ["SRE_ADMIN_CAPTURE_ROOT"]),
                         Path(os.environ["SRE_PROFILE_ROOT"]), os.environ["SRE_TOOLS_NAMESPACE"],
                         os.getenv("SRE_ADMIN_NIGHTINGALE_URL"),
                         Path(replay_directory) if replay_directory else None,
                         Path(diagnosis_directory) if diagnosis_directory else None,
                         os.getenv("SRE_ADMIN_INVESTIGATION_DB") if local_demo else None)
    address = (os.getenv("SRE_ADMIN_BIND", "127.0.0.1"), int(os.getenv("SRE_ADMIN_PORT", "8090")))
    with ThreadingHTTPServer(address, Handler) as server:
        server.authorization = None if local_demo else ("Bearer " + token).encode()
        server.admin = admin
        server.serve_forever()


if __name__ == "__main__":
    main()
