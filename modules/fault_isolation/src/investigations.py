"""Persistent, read-only alert investigation and periodic patrol."""
import hashlib
import json
import logging
import re
import sqlite3
import time
from urllib.parse import urlencode
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Thread

from modules.common.training_identity import IDENTITY, profile_identity
from modules.topology.src.training_topology import timestamp

TRANSIENT = {"backend_unavailable"}
ATTEMPTS = 3
LEASE_SECONDS = 120
QUEUE_LIMIT = 200
TASK_ID = re.compile(r"[a-f0-9]{32}")
DASHBOARD_ROUTE = re.compile(r"/dashboards/[1-9][0-9]*")


def rank_visualization_link(identity, dashboard_base, route_file):
    if not dashboard_base or not route_file:
        return None
    try:
        route = Path(route_file).read_text().strip()
    except OSError:
        return None
    if not DASHBOARD_ROUTE.fullmatch(route):
        return None
    return dashboard_base.rstrip("/") + route + "?" + urlencode({
        "attempt": identity["attempt_id"], "scope": "all",
    })
PATROL_RETENTION_SECONDS = 7 * 24 * 60 * 60


def nightingale_alert(event):
    """Normalize a single Nightingale v9.3 webhook event."""
    labels = event.get("tags_map")
    annotations = event.get("annotations") or event.get("annotations_json") or {}
    recovered = event.get("is_recovered")
    if not isinstance(labels, dict) or not isinstance(annotations, dict) or type(recovered) is not bool:
        raise ValueError("expected a single Nightingale alert event")

    def event_time(key):
        value = event.get(key)
        if type(value) is not int or not 0 < value <= 253402300799:
            raise ValueError(f"invalid Nightingale {key}")
        return datetime.fromtimestamp(value, timezone.utc).isoformat()

    alert = {key: labels.get(key) for key in IDENTITY[:-1]}
    alert.update(fingerprint=event.get("hash"), starts_at=event_time("first_trigger_time"),
                 status="resolved" if recovered else "firing")
    if recovered:
        alert["ends_at"] = event_time("recover_time")
    else:
        alert["step_id"] = annotations.get("sre_step_id", labels.get("step_id"))
        alert["event_time"] = event_time("trigger_time")
    return alert


def summarize(result):
    if result["status"] != "available":
        return {"state": "evidence_gap" if result["status"] == "not_found" else "check_failed"}
    report = result["report"]
    baseline = report["baseline"]["status"]
    if baseline != "confirmed":
        states = {"normal": "normal", "excluded_stage": "excluded_stage", "pending": "pending"}
        return {"state": states.get(baseline, "evidence_gap")}

    recovery = report["recovery"]
    simulated = {"state": recovery["status"], "executed": False}
    if recovery.get("observation_source") == "live_fault_cleared":
        gain = recovery["observed_recovery_fraction"]
        simulated.update(state="recovery_verified" if gain >= .9 else "recovery_below_target",
                         observed_recovery_fraction=gain)
        return {"state": "anomalous", "recovery_review": simulated}
    if recovery["status"] == "eligible_for_operator_review":
        gain = recovery.get("observed_recovery_fraction")
        simulated["steps"] = ["validate_checkpoint", "validate_placement", "review_resume"]
        if gain is None:
            simulated["state"] = "awaiting_verification"
        else:
            simulated.update(state="recovery_verified" if gain >= .9 else "rollback_recommended",
                             observed_recovery_fraction=gain)
            simulated["steps"].append("verify_same_workload")
            if gain < .9:
                simulated["steps"].append("propose_rollback_to_last_valid_checkpoint")
    return {"state": "anomalous", "recovery_review": simulated}


class Investigations:
    def __init__(self, database, namespace, analyze, visualization_url=None, visualization_route=None):
        self.database = database
        self.namespace = namespace
        self.analyze = analyze
        self.visualization_url = visualization_url
        self.visualization_route = visualization_route
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS fault_investigations (
                id TEXT PRIMARY KEY, origin TEXT NOT NULL, namespace TEXT NOT NULL, request TEXT NOT NULL,
                status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL, updated_at REAL NOT NULL, available_at REAL NOT NULL,
                resolved_at TEXT, result TEXT
            )""")
            db.execute("""CREATE INDEX IF NOT EXISTS fault_investigation_queue
                          ON fault_investigations(namespace, status, available_at)""")

    def connect(self):
        db = sqlite3.connect(self.database, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def identity(self, data):
        identity = profile_identity(data)
        if identity["namespace"] != self.namespace:
            raise PermissionError("investigation namespace is outside tool scope")
        return identity

    def submit_alert(self, data):
        status = data.get("status")
        step_optional = status == "resolved" and "step_id" not in data
        identity = self.identity(dict(data, step_id="0") if step_optional else data)
        fingerprint = data.get("fingerprint")
        if not isinstance(fingerprint, str) or not fingerprint.strip() or len(fingerprint) > 128:
            raise ValueError("invalid alert fingerprint")
        started = timestamp(data.get("starts_at")).timestamp()
        key = (identity["cluster_id"], identity["namespace"], identity["run_id"], identity["attempt_id"],
               fingerprint, started)
        if status == "resolved":
            ended = timestamp(data.get("ends_at"))
            if ended.timestamp() < started:
                raise ValueError("alert resolution precedes firing")
            return self.resolve(key, None if step_optional else identity["step_id"], ended.isoformat())
        if status != "firing":
            raise ValueError("alert status must be firing or resolved")
        return self.enqueue("alert", key, self.arguments(data, identity))

    @staticmethod
    def arguments(data, identity):
        if "event_time" in data:
            return dict(identity, event_time=timestamp(data["event_time"]).isoformat())
        return identity

    @staticmethod
    def task_id(trigger, key):
        return hashlib.sha256(json.dumps([trigger, key]).encode()).hexdigest()[:32]

    def enqueue(self, trigger, key, args):
        task_id = self.task_id(trigger, key)
        request = json.dumps(args, sort_keys=True)
        now = time.time()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT request, status FROM fault_investigations WHERE id = ?", (task_id,)).fetchone()
            if previous:
                if json.loads(previous["request"])["step_id"] != args["step_id"]:
                    raise ValueError("same alert points to a different Step")
                return {"task_id": task_id, "duplicate": True, "status": previous["status"]}
            pending = db.execute("""SELECT count(*) FROM fault_investigations
                                    WHERE namespace = ? AND status IN ('queued', 'running')""",
                                 (self.namespace,)).fetchone()[0]
            if pending >= QUEUE_LIMIT:
                return {"status": "queue_full"}
            db.execute("""INSERT INTO fault_investigations
                        (id, origin, namespace, request, status, created_at, updated_at, available_at)
                        VALUES (?, ?, ?, ?, 'queued', ?, ?, ?)""",
                       (task_id, trigger, self.namespace, request, now, now, now))
        return {"task_id": task_id, "duplicate": False, "status": "queued"}

    def resolve(self, key, step_id, ended):
        task_id = self.task_id("alert", key)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT request, resolved_at FROM fault_investigations WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return {"status": "not_found"}
            request = json.loads(row["request"])
            if step_id is not None and request["step_id"] != step_id:
                raise ValueError("resolution points to a different Step")
            if row["resolved_at"] is None:
                db.execute("UPDATE fault_investigations SET resolved_at = ?, updated_at = ? WHERE id = ?",
                           (ended, time.time(), task_id))
        result = {"task_id": task_id, "status": "resolved", "duplicate": row["resolved_at"] is not None}
        if "event_time" in request:
            followup = self.enqueue("recovery", (task_id,), dict(request, event_time=row["resolved_at"] or ended))
            if "task_id" not in followup:
                return dict(result, status=followup["status"])
            result["recovery_task_id"] = followup["task_id"]
        return result

    def get(self, task_id):
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
            raise ValueError("invalid investigation task ID")
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM fault_investigations WHERE id = ?", (task_id,)).fetchone()
            followup = db.execute("SELECT id FROM fault_investigations WHERE id = ?",
                                  (self.task_id("recovery", (task_id,)),)).fetchone()
        if row is None or row["namespace"] != self.namespace:
            return {"status": "not_found"}
        fields = ("origin", "status", "attempts", "created_at", "updated_at", "resolved_at")
        result = dict({"task_id": task_id, "request": json.loads(row["request"])},
                      **{key: row[key] for key in fields})
        if row["result"]:
            result["result"] = json.loads(row["result"])
            plot = result["result"].get("diagnosis", {}).pop("rank_visualization", None)
            if plot is not None and row["origin"] == "alert":
                link = rank_visualization_link(result["request"], self.visualization_url, self.visualization_route)
                if link:
                    result["rank_visualization_url"] = link
        if followup:
            result["recovery_task_id"] = followup["id"]
        return result

    def recent(self):
        with closing(self.connect()) as db:
            rows = db.execute("""SELECT id, origin, status, request, updated_at, resolved_at, result
                                 FROM fault_investigations WHERE namespace = ?
                                 ORDER BY updated_at DESC, id LIMIT 20""", (self.namespace,)).fetchall()
        return {"tasks": [{
            "task_id": row["id"], "origin": row["origin"], "status": row["status"],
            "request": json.loads(row["request"]), "updated_at": row["updated_at"],
            "resolved_at": row["resolved_at"],
            "state": json.loads(row["result"])["state"] if row["result"] else None,
        } for row in rows]}

    def run_one(self):
        now = time.time()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""UPDATE fault_investigations SET status = 'failed', updated_at = ?, result = ?
                          WHERE namespace = ? AND status = 'running' AND available_at <= ? AND attempts >= ?""",
                       (now, json.dumps({"state": "check_failed", "diagnosis": {"status": "worker_interrupted"}}),
                        self.namespace, now, ATTEMPTS))
            row = db.execute("""SELECT * FROM fault_investigations
                                WHERE namespace = ? AND status IN ('queued', 'running') AND available_at <= ?
                                ORDER BY CASE origin WHEN 'patrol' THEN 1 ELSE 0 END, created_at, id LIMIT 1""",
                             (self.namespace, now)).fetchone()
            if row is None:
                return False
            attempt = row["attempts"] + 1
            db.execute("""UPDATE fault_investigations SET status = 'running', attempts = ?,
                          updated_at = ?, available_at = ? WHERE id = ?""",
                       (attempt, now, now + LEASE_SECONDS, row["id"]))
        try:
            diagnosis = self.analyze(json.loads(row["request"]))
        except (ValueError, PermissionError):
            diagnosis = {"status": "invalid_request"}
        except Exception:
            logging.exception("fault investigation %s failed", row["id"])
            diagnosis = {"status": "worker_error"}
        result = dict(summarize(diagnosis), diagnosis=diagnosis)
        finished = time.time()
        retry = diagnosis["status"] in TRANSIENT and attempt < ATTEMPTS
        status = "queued" if retry else "failed" if result["state"] == "check_failed" else "completed"
        with closing(self.connect()) as db, db:
            db.execute("""UPDATE fault_investigations SET status = ?, updated_at = ?, available_at = ?, result = ?
                          WHERE id = ? AND attempts = ? AND status = 'running'""",
                       (status, finished, finished + 2 ** attempt if retry else finished,
                        json.dumps(result), row["id"], attempt))
        return True

    def patrol(self, manifest, interval, now):
        rows = json.loads(Path(manifest).read_text())["cases"]
        bucket = int(now // interval)
        targets = []
        for row in rows:
            identity = self.identity(row["identity"])
            evidence = {"event_time": row["event_time"]} if row.get("use_observed") is True else {}
            targets.append(((*identity.values(), bucket), self.arguments(evidence, identity)))
        with closing(self.connect()) as db, db:
            db.execute("""DELETE FROM fault_investigations WHERE namespace = ? AND origin = 'patrol'
                          AND status IN ('completed', 'failed') AND updated_at < ?""",
                       (self.namespace, now - PATROL_RETENTION_SECONDS))
        return [self.enqueue("patrol", key, args) for key, args in targets]

    def start(self, manifest=None, interval=300):
        stop = Event()

        def worker():
            while not stop.is_set():
                try:
                    if self.run_one():
                        continue
                except sqlite3.Error as error:
                    print(f"fault investigation database error: {error}", flush=True)
                stop.wait(1)

        def patrol_loop():
            while not stop.is_set():
                try:
                    self.patrol(manifest, interval, time.time())
                except FileNotFoundError:
                    pass
                except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
                    print(f"fault patrol failed: {error}", flush=True)
                stop.wait(interval)

        for _ in range(2):
            Thread(target=worker, daemon=True).start()
        if manifest:
            Thread(target=patrol_loop, daemon=True).start()
        return stop
