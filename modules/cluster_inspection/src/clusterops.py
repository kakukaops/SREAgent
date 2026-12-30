"""Asynchronous bridge to the MindCluster 26.2.0 ClusterOps /diag API."""
import json
import logging
import sqlite3
import threading
import uuid
from contextlib import closing
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_RESPONSE = 4 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ClusterOps:
    def __init__(self, database, base_url, timeout=1200):
        url = urlsplit(base_url)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username
                or url.password or url.query or url.fragment or url.path not in {"", "/"}):
            raise ValueError("SRE_CLUSTEROPS_URL must be an HTTP(S) service origin")
        self.database = database
        self.endpoint = base_url.rstrip("/") + "/diag"
        if not 0 < timeout <= 1200:
            raise ValueError("SRE_CLUSTEROPS_TIMEOUT must be between 1 and 1200 seconds")
        self.timeout = timeout
        self.lock = threading.Lock()
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS clusterops_task (
                id TEXT PRIMARY KEY, status TEXT NOT NULL, target TEXT NOT NULL,
                result TEXT, job_uid TEXT NOT NULL, pod_uid TEXT NOT NULL
            )""")
            # Old tasks have no provable owner. Preserve them with NULL access fields.
            columns = {row[1] for row in db.execute("PRAGMA table_info(clusterops_task)")}
            for column in ("owner", "namespace"):
                if column not in columns:
                    db.execute(f"ALTER TABLE clusterops_task ADD COLUMN {column} TEXT")
            db.execute("UPDATE clusterops_task SET status='interrupted' WHERE status='running'")

    def connect(self):
        return sqlite3.connect(self.database, isolation_level="IMMEDIATE")

    def submit(self, target, *, owner):
        with self.lock, closing(self.connect()) as db, db:
            identity = (target["job_uid"], target["pod_uid"], owner, target["namespace"])
            existing = db.execute(
                """SELECT id FROM clusterops_task WHERE status='running'
                   AND job_uid=? AND pod_uid=? AND owner=? AND namespace=?""", identity,
            ).fetchone()
            if existing:
                return existing[0]
            if db.execute("SELECT 1 FROM clusterops_task WHERE status='running'").fetchone():
                return None
            task_id = uuid.uuid4().hex
            db.execute("""INSERT INTO clusterops_task (id,status,target,job_uid,pod_uid,owner,namespace)
                          VALUES (?, 'running', ?, ?, ?, ?, ?)""", (task_id, json.dumps(target), *identity))
        thread = threading.Thread(target=self.run, args=(task_id, target), daemon=True)
        thread.start()
        return task_id

    def run(self, task_id, target):
        status = "failed"
        result = {"error": "ClusterOps request failed or response was invalid"}
        payload = {"job": target["job_name"], "namespace": target["namespace"], "refresh": True}
        try:
            request = Request(self.endpoint, json.dumps(payload).encode(),
                              {"Content-Type": "application/json"})
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=self.timeout) as response:
                body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise ValueError("response exceeded size limit")
            upstream = json.loads(body)
            if not isinstance(upstream, dict):
                raise ValueError("expected a response object")
            if upstream.get("error"):
                result = {"error": "ClusterOps returned a diagnostic error",
                          "detail": str(upstream["error"])[:500]}
            else:
                report = upstream.get("diag_report_text") or upstream.get("diag_report")
                status = "partial" if (
                    upstream.get("incomplete_nodes") or upstream.get("empty_nodes") or not report
                ) else "completed"
                text = report if isinstance(report, str) else json.dumps(report, ensure_ascii=False) if report else ""
                result = {
                    "report_truncated": len(text) > 12000,
                    "scope": "job",
                    "requested_pod_attribution": "unverified",
                    "cached": upstream.get("cached"),
                    "cached_note": str(upstream.get("cached_note") or "")[:500],
                    "incomplete_nodes": str(upstream.get("incomplete_nodes") or "")[:2000],
                    "empty_nodes": str(upstream.get("empty_nodes") or "")[:2000],
                    "reported_pods": str(upstream.get("pods") or "")[:3000],
                    "report": text[:12000],
                    "evidence_note": "ClusterOps accepts a job name and namespace. Reported Pods alone do not prove that the requested Pod UID was collected.",
                }
            raw = json.dumps(upstream, ensure_ascii=False)
        except (OSError, ValueError) as error:
            logging.warning("ClusterOps diagnostic %s failed (%s)", task_id, type(error).__name__)
            raw = None
        with closing(self.connect()) as db, db:
            db.execute("UPDATE clusterops_task SET status=?, result=? WHERE id=?",
                       (status, json.dumps({"summary": result, "raw": raw}, ensure_ascii=False), task_id))

    def get(self, task_id, *, owner, namespace):
        with closing(self.connect()) as db:
            row = db.execute("""SELECT status, target, result FROM clusterops_task
                                WHERE id=? AND owner=? AND namespace=?""", (task_id, owner, namespace)).fetchone()
        if row is None:
            return None
        status, target, result = row
        response = {"task_id": task_id, "source": "clusterops", "status": status,
                    "requested_target": json.loads(target)}
        if result:
            response.update(json.loads(result)["summary"])
        return response
