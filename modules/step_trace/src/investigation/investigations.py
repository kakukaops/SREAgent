"""Persistent, read-only alert investigation and periodic patrol."""
import hashlib
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Thread

from modules.common.investigation_view import DASHBOARD_ROUTE, rank_visualization_link
from modules.common.tool_contract import TASK_ID
from modules.common.training_identity import IDENTITY, profile_identity
from modules.step_trace.src.investigation import rolling
from modules.topology.src.training_topology import timestamp

TRANSIENT = {"backend_unavailable"}
ATTEMPTS = 3
LEASE_SECONDS = 120
QUEUE_LIMIT = 200
PATROL_RETENTION_SECONDS = 7 * 24 * 60 * 60


def nightingale_alert(event):
    """Normalize a single Nightingale v9.4 webhook event."""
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
        if "sre_evidence_revision" in annotations:
            value = str(annotations["sre_evidence_revision"])
            if not re.fullmatch(r"[0-9]{1,18}", value):
                raise ValueError("invalid evidence revision")
            alert["evidence_revision"] = int(value)
    return alert


def summarize(result):
    if result["status"] != "available":
        return {"state": "evidence_gap" if result["status"] == "not_found" else "check_failed"}
    report = result["report"]
    baseline = report["baseline"]["status"]
    if baseline != "confirmed" and not report["baseline"].get("diagnostic_steps"):
        states = {"normal": "normal", "excluded_stage": "excluded_stage", "pending": "pending"}
        return {"state": states.get(baseline, "evidence_gap")}

    recovery = report["recovery"]
    simulated = {"state": recovery["status"], "executed": False, "stable_verified": False}
    if recovery.get("observation_source") == "live_fault_cleared":
        gain = recovery["observed_recovery_fraction"]
        simulated.update(state="single_step_improvement" if gain >= .9 else "single_step_below_target",
                         observed_recovery_fraction=gain)
        return {"state": "anomalous", "recovery_review": simulated}
    if recovery["status"] == "eligible_for_operator_review":
        gain = recovery.get("observed_recovery_fraction")
        simulated["steps"] = ["validate_checkpoint", "validate_placement", "review_resume"]
        if gain is None:
            simulated["state"] = "awaiting_verification"
        else:
            simulated.update(state="single_step_improvement" if gain >= .9 else "single_step_below_target",
                             observed_recovery_fraction=gain)
            simulated["steps"].append("verify_same_workload")
    return {"state": "anomalous", "recovery_review": simulated}


class Investigations:
    def __init__(self, database, namespace, analyze, visualization_url=None, visualization_route=None,
                 *, budget_seconds=rolling.DEFAULT_BUDGET_SECONDS):
        if type(budget_seconds) is not int or not 1 <= budget_seconds <= 86400:
            raise ValueError("investigation budget must be between 1 and 86400 seconds")
        self.budget_seconds = budget_seconds
        self.database = database
        self.namespace = namespace
        self.analyze = analyze
        self.visualization_url = visualization_url
        self.visualization_route = visualization_route
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS fault_investigations (
                id TEXT PRIMARY KEY, origin TEXT NOT NULL, namespace TEXT NOT NULL, request TEXT NOT NULL,
                status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL, updated_at REAL NOT NULL, available_at REAL NOT NULL,
                resolved_at TEXT, result TEXT
            )""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(fault_investigations)")}
            for column, kind in (("revision", "INTEGER NOT NULL DEFAULT 1"), ("deadline_at", "REAL"),
                                 ("checks", "INTEGER NOT NULL DEFAULT 0"), ("last_observation", "TEXT"),
                                 ("stop_reason", "TEXT"), ("detail_pages", "TEXT")):
                if column not in columns:
                    db.execute(f"ALTER TABLE fault_investigations ADD COLUMN {column} {kind}")
            if "deadline_at" not in columns:
                db.execute("""UPDATE fault_investigations SET deadline_at = created_at + ?, checks = attempts
                              WHERE origin = 'alert' AND json_type(request, '$.event_time') = 'text'""",
                           (self.budget_seconds,))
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
        args = self.arguments(data, identity)
        if "evidence_revision" in data:
            revision = data["evidence_revision"]
            if "event_time" not in args or type(revision) is not int or not 0 <= revision < 10**18:
                raise ValueError("invalid evidence revision")
            args["evidence_revision"] = revision
        return self.enqueue("alert", key, args)

    @staticmethod
    def arguments(data, identity):
        if "event_time" in data:
            return dict(identity, event_time=timestamp(data["event_time"]).isoformat())
        return identity

    @staticmethod
    def task_id(trigger, key):
        return hashlib.sha256(json.dumps([trigger, key]).encode()).hexdigest()[:32]

    def expire(self, db, now):
        db.execute("""UPDATE fault_investigations SET status='timed_out', updated_at=?, stop_reason='deadline'
                      WHERE namespace=? AND status IN ('queued','running','blocked') AND deadline_at <= ?""",
                   (now, self.namespace, now))

    def enqueue(self, trigger, key, args):
        task_id = self.task_id(trigger, key)
        request = json.dumps(args, sort_keys=True)
        observed = trigger == "alert" and "event_time" in args
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            self.expire(db, now)
            previous = db.execute("SELECT request, status, revision, deadline_at, resolved_at, checks "
                                  "FROM fault_investigations WHERE id = ?", (task_id,)).fetchone()
            revision = 1
            if previous:
                old = json.loads(previous["request"])
                duplicate = dict(task_id=task_id, duplicate=True, status=previous["status"],
                                 revision=previous["revision"])
                if not observed or previous["deadline_at"] is None:
                    if old["step_id"] != args["step_id"] or ("event_time" in old) != ("event_time" in args):
                        raise ValueError("inconsistent investigation target")
                    return duplicate
                if previous["resolved_at"]:
                    return dict(duplicate, status="resolved")
                if rolling.expired(previous, now):
                    return dict(duplicate, status="timed_out")
                advance = rolling.newer(old, args)
                if not advance and not (previous["status"] == "blocked" and old == args):
                    return duplicate
                revision = previous["revision"] + int(advance)
                if previous["checks"] >= rolling.MAX_CHECKS:
                    db.execute("""UPDATE fault_investigations SET status='exhausted', updated_at=?,
                                  stop_reason='check_limit' WHERE id=?""", (now, task_id))
                    return dict(duplicate, status="exhausted")

            # Replacing a pending request consumes no additional queue slot.
            if not previous or previous["status"] not in {"queued", "running"}:
                pending = db.execute("""SELECT count(*) FROM fault_investigations
                                        WHERE namespace = ? AND status IN ('queued', 'running')""",
                                     (self.namespace,)).fetchone()[0]
                if pending >= QUEUE_LIMIT:
                    if previous:
                        db.execute("""UPDATE fault_investigations SET status='blocked', stop_reason='queue_full',
                                      revision=?, request=?, attempts=0, updated_at=?, result=NULL WHERE id=?""",
                                   (revision, request, now, task_id))
                    return {"status": "queue_full"}
            if previous:
                db.execute("""UPDATE fault_investigations SET status='queued', revision=?, request=?, attempts=0,
                              result=NULL, detail_pages=NULL, updated_at=?, available_at=?, stop_reason=NULL WHERE id=?""",
                           (revision, request, now, now, task_id))
            else:
                deadline = now + self.budget_seconds if observed else None
                db.execute("""INSERT INTO fault_investigations
                              (id, origin, namespace, request, status, created_at, updated_at, available_at, deadline_at)
                              VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?)""",
                           (task_id, trigger, self.namespace, request, now, now, now, deadline))
        return dict(task_id=task_id, duplicate=False, status="queued", revision=revision)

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
                if "event_time" in request and timestamp(ended) < timestamp(request["event_time"]):
                    raise ValueError("resolution precedes current cutoff")
                db.execute("UPDATE fault_investigations SET resolved_at = ?, updated_at = ? WHERE id = ?",
                           (ended, time.time(), task_id))
                db.execute("""UPDATE fault_investigations SET status='completed', stop_reason='resolved'
                              WHERE id=? AND deadline_at IS NOT NULL
                                AND ((status='queued' AND attempts>0) OR status='blocked')""", (task_id,))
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
        now = time.time()
        fields = ("origin", "revision", "attempts", "created_at", "updated_at", "resolved_at")
        payload = json.loads(row["result"]) if row["result"] else {}
        result = dict(task_id=task_id, request=json.loads(row["request"]), status=rolling.public_status(row, now),
                      **{key: row[key] for key in fields}, **rolling.summary(row, now, payload.get("check_attempt")))
        if payload:
            result["result"] = payload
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
            rows = db.execute("""SELECT id, origin, status, request, updated_at, resolved_at, revision,
                                        deadline_at, checks, last_observation, stop_reason, available_at,
                                        json_extract(result, '$.state') AS state,
                                        json_extract(result, '$.check_attempt') AS check_attempt
                                 FROM fault_investigations WHERE namespace = ?
                                 ORDER BY updated_at DESC, id LIMIT 20""", (self.namespace,)).fetchall()
        now = time.time()
        return {"tasks": [{
            "task_id": row["id"], "origin": row["origin"], "status": rolling.public_status(row, now),
            "revision": row["revision"], **rolling.summary(row, now, row["check_attempt"], compact=True),
            "request": json.loads(row["request"]), "updated_at": row["updated_at"],
            "resolved_at": row["resolved_at"],
            "state": row["state"],
        } for row in rows]}

    def run_one(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            self.expire(db, now)
            db.execute("""UPDATE fault_investigations SET status = 'failed', updated_at = ?, result = ?
                          WHERE namespace = ? AND status = 'running' AND available_at <= ? AND (attempts >= ? OR checks >= ?)""",
                       (now, json.dumps({"state": "check_failed", "diagnosis": {"status": "worker_interrupted"}}),
                        self.namespace, now, ATTEMPTS, rolling.MAX_CHECKS))
            row = db.execute("""SELECT id, request, attempts, revision, deadline_at, detail_pages FROM fault_investigations
                                WHERE namespace = ? AND status IN ('queued', 'running') AND available_at <= ?
                                ORDER BY CASE origin WHEN 'patrol' THEN 1 ELSE 0 END, created_at, id LIMIT 1""",
                             (self.namespace, now)).fetchone()
            if row is None:
                return False
            attempt = row["attempts"] + 1
            lease = LEASE_SECONDS
            if row["deadline_at"] is not None:
                # Leave time to reclaim a crashed worker inside the original budget.
                lease = min(lease, max(1, (row["deadline_at"] - now) / (ATTEMPTS - attempt + 1)))
            db.execute("""UPDATE fault_investigations SET status = 'running', attempts = ?, checks = checks + 1,
                          updated_at = ?, available_at = ? WHERE id = ?""",
                       (attempt, now, now + lease, row["id"]))
        pages = {}
        try:
            if attempt > 1 and row["detail_pages"]:
                pages = json.loads(row["detail_pages"])
            token = rolling.detail_pages.set(pages)
            try:
                diagnosis = self.analyze(json.loads(row["request"]))
            finally:
                rolling.detail_pages.reset(token)
            result = dict(summarize(diagnosis), diagnosis=diagnosis)
        except (ValueError, PermissionError):
            result = {"state": "check_failed", "diagnosis": {"status": "invalid_request"}}
        except Exception:
            logging.exception("fault investigation %s failed", row["id"])
            result = {"state": "check_failed", "diagnosis": {"status": "worker_error"}}
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            finished = time.time()
            current = db.execute("""SELECT request, revision, deadline_at, resolved_at, checks, last_observation
                                    FROM fault_investigations WHERE id=? AND revision=?
                                    AND attempts=? AND status='running'""",
                                 (row["id"], row["revision"], attempt)).fetchone()
            if not current:
                return True  # A newer Step or lease has superseded this worker.
            if rolling.expired(current, finished):
                self.expire(db, finished)
                return True
            observed = current["deadline_at"] is not None
            retry = result["diagnosis"]["status"] in TRANSIENT or (observed and rolling.retryable(result))
            reason = None
            due = finished + 2 ** attempt
            if observed:
                result["check_attempt"] = attempt
                if current["resolved_at"]:
                    reason = "resolved"
                elif retry and current["checks"] >= rolling.MAX_CHECKS:
                    reason = "check_limit"
                elif retry and attempt >= ATTEMPTS:
                    reason = "retry_limit"
                elif retry and due >= current["deadline_at"]:
                    reason = "insufficient_budget"
            retry = retry and attempt < ATTEMPTS and not reason
            status = "queued" if retry else "failed" if result["state"] == "check_failed" else "completed"
            last = rolling.observation(current, result, attempt, finished) if observed else None
            db.execute("""UPDATE fault_investigations SET status=?, updated_at=?, available_at=?, result=?,
                          last_observation=?, stop_reason=?, detail_pages=? WHERE id=?""",
                       (status, finished, due if retry else finished, json.dumps(result), last, reason,
                        json.dumps(pages) if retry and pages else None, row["id"]))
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
