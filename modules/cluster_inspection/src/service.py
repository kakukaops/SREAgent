"""Operator-registered, fixed-window inspection jobs for the Nightingale 9.4 bridge."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import uuid
import zlib
import time
import threading
from collections import Counter
from functools import partial
from dataclasses import replace

from .domains.planner import Schedule
from .domains import coverage as domain_coverage
from modules.common.tool_contract import TASK_ID, ToolError
from . import alerts, batch, brief, fleet, inventory, joint, log_library, log_scan, metric_audit, nightingale, policy, site_mapping, workload, workflow, investigation

START = "start_cluster_inspection"
STATUS = "get_inspection_status"
SUMMARY = "get_inspection_summary"
EVIDENCE = "get_inspection_evidence"
DIAGNOSIS = "get_inspection_diagnosis"
PLANS = "list_inspection_plans"
BRIEF = "get_inspection_brief"
TOOLS = {BRIEF, PLANS, START, STATUS, SUMMARY, EVIDENCE, DIAGNOSIS, workflow.MANUAL, workflow.HISTORY}
DETAIL_KINDS = {"node_event", "domain_event", "baseline", "code_event", "log_event", "log_context"}
MAX_ACTIVE = 8
RESULT_VERSION = "inspection-die-v15"  # invalidate old summaries on rule/identity changes


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate inspection registry field")
    return fields


def fingerprint(item, result_version=RESULT_VERSION):
    if "nightingale" in item:
        item = dict(item, route=nightingale.binding(item))
    return hashlib.sha256(json.dumps([result_version, item], sort_keys=True).encode()).hexdigest()


def registry(path, namespace):
    config = json.loads(Path(path).read_text(), object_pairs_hook=_unique_fields)
    return validate_registry(config, namespace)


def validate_registry(config, namespace):
    if set(config) - {"site_policy"} != {"namespace", "plans"} or config["namespace"] != namespace:
        raise ValueError("inspection registry namespace mismatch")
    if "site_policy" in config:
        policy.validate_site(config["site_policy"])
    plans = {}
    for item in config["plans"]:
        if set(item) - {"domains", "switch_domains", "log_domains", "cross_checks", "nightingale", "site_mapping", "snapshot", "workload", "workflow", "alert_scan", "log_scan"} != {"users", "plan", "budget", "verified_prom"}:
            raise ValueError("invalid inspection registration")
        item = dict(item, plan=policy.resolve(item["plan"], config.get("site_policy")))
        if not isinstance(item["plan"], dict) or not isinstance(item["plan"].get("groups"), list):
            raise ValueError("invalid inspection plan")
        for group in item["plan"]["groups"]:
            if isinstance(group, dict) and isinstance(group.get("inventory"), list):
                if any(isinstance(r, dict) and r.get("namespace",namespace) != namespace for r in group["inventory"]):
                    raise ValueError("metric outside registered namespace")
        users = item["users"]
        if (not isinstance(users, list) or not users or type(item["verified_prom"]) is not bool
                or any(not isinstance(u, str) or not u.strip() for u in users)):
            raise ValueError("invalid inspection permissions")
        if type(item.get("cross_checks",False)) is not bool:
            raise ValueError("invalid cross_checks switch")
        if "alert_scan" in item:
            alerts.validate(item["alert_scan"])
        if "workflow" in item:
            workflow.validate(item)
        budget = fleet.Budget(**item["budget"])
        base, jobs, _, _ = fleet.prepare(item["plan"], budget.size)
        registered = {alerts.scope_key(s) for s in item.get("alert_scan", {}).get("sources", [])}
        for bindings in item["plan"].get("policy", {}).get("alert_rules", {}).values():
            if any(binding["source"] not in registered for binding in bindings):
                raise ValueError("metric alert mapping outside authorized sources")
        if any(ref["namespace"] != namespace for ref in item["plan"].get("diagnostic_refs", [])):
            raise ValueError("diagnostic reference outside registered namespace")
        plan_id = item["plan"]["inspection_id"]
        if plan_id in plans:
            raise ValueError("duplicate inspection plan")
        scan = item.get("log_scan")
        if isinstance(scan,dict) and isinstance(scan.get("sources"),list):
            item = dict(item,log_scan=dict(scan,sources=[log_library.expand(s) for s in scan["sources"]]))
        if ("nightingale" in item and isinstance(item["nightingale"], dict) and "es" not in item["nightingale"]
                and isinstance(item.get("site_mapping"), dict)):
            item = dict(item, site_mapping=dict(item["site_mapping"], logs=None))
        version = fingerprint(item)
        if "site_mapping" in item:
            site_mapping.validate(item["site_mapping"], jobs, item["plan"], item.get("workflow"))
        schedule = Schedule(item, jobs)
        requests = site_mapping.request_counts(jobs, item.get("site_mapping"))
        requests["prom"] = sum(schedule.used.values())
        if schedule.router.no_es:
            requests["es"] = 0
        if "snapshot" in item and item["snapshot"] is None:
            raise ValueError("empty snapshot")
        preview = inventory.preview(item["plan"], jobs, budget, item.get("site_mapping"), item.get("snapshot"),
                                    schedule=schedule)
        if "_references" in base:
            preview["history_request_cap"] = base["_references"].cost
            requests["prom"] += preview["history_request_cap"]
            preview["history_request_shortfall"] = max(0, requests["prom"]-budget.prom_requests)
        if "workload" in item:
            scope = item["plan"]
            if "valid_from_ms" in item.get("workflow", {}):
                # Synthetic fixtures explicitly register the entire placement interval.
                lo, hi = workflow.bounds(item)
                scope = dict(scope, start_ms=lo, end_ms=hi)
            binding = workload.Allocation(scope, namespace, item.get("snapshot"), item["workload"], base["_links"])
            preview["workload"] = binding.preview()
        if "alert_scan" in item:
            spec = item["alert_scan"]
            preview["alert_request_cap"] = sum(2*spec["max_pages"] + int(s.get("rules", False)) for s in spec["sources"])
        if "log_scan" in item:
            preview.update(log_scan.validate(item))
            requests["es"] += preview["log_queries"]
            preview["log_request_shortfall"] = max(0, requests["es"] - budget.es_requests)
        domain_coverage.plan_counts(item, schedule)
        plans[plan_id] = (item, version, sum(map(len, jobs.values())), requests, preview)
    return plans


class Inspections:
    """One process per state file. No user-provided paths or backend parameters."""
    def __init__(self, database, namespace, path, *, fetch=batch.post, selector=None, clock=time.time, alert_fetch=alerts.get, attachment=None):
        self.attachment = attachment
        self.database, self.namespace, self.path = database, namespace, Path(path)
        self.fetch, self.selector, self.clock = fetch, selector, clock
        self.lock = threading.RLock()
        self.stopped = threading.Event()
        self.alert_fetch = alert_fetch
        self.timer = None
        self.scheduled = {}
        self.stamp = None
        self.refresh()
        os.close(os.open(database, os.O_CREAT | os.O_RDWR, 0o600))
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS inspection_jobs (
                    id TEXT PRIMARY KEY, namespace TEXT, owner TEXT, plan TEXT, version TEXT,
                    state TEXT, total INTEGER, finished INTEGER DEFAULT 0, summary BLOB,
                    incomplete INTEGER DEFAULT 0, first_gap TEXT
                );
                CREATE INDEX IF NOT EXISTS inspection_lookup ON inspection_jobs(namespace,owner,version);
                CREATE TABLE IF NOT EXISTS inspection_details (
                    job TEXT, ref TEXT, data BLOB, PRIMARY KEY(job,ref)
                );
                CREATE TABLE IF NOT EXISTS inspection_runs (
                    job TEXT PRIMARY KEY, registration TEXT NOT NULL, request BLOB NOT NULL,
                    submitted REAL NOT NULL, deadline REAL NOT NULL, diagnosis BLOB
                );
                CREATE TABLE IF NOT EXISTS inspection_domains (
                    job TEXT PRIMARY KEY, data BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS joint_findings (
                    job TEXT, offset INTEGER, data BLOB NOT NULL, PRIMARY KEY(job,offset)
                );
                CREATE TABLE IF NOT EXISTS log_checks (
                    job TEXT, offset INTEGER, data BLOB NOT NULL, PRIMARY KEY(job,offset)
                );
                CREATE TABLE IF NOT EXISTS metric_checks (
                    job TEXT, offset INTEGER, data BLOB NOT NULL, PRIMARY KEY(job,offset)
                );
                CREATE TABLE IF NOT EXISTS inspection_alerts (
                    job TEXT PRIMARY KEY, summary BLOB NOT NULL, streams BLOB NOT NULL, events BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS inspection_policies (
                    registration TEXT PRIMARY KEY, spec BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS inspection_audit (
                    at REAL, namespace TEXT, actor TEXT, operation TEXT, target TEXT, status INTEGER
                );
            """)
            db.execute("CREATE TABLE IF NOT EXISTS inspection_expansions(job TEXT PRIMARY KEY, snapshot BLOB NOT NULL)")
            if attachment:
                db.execute("CREATE TABLE IF NOT EXISTS inspection_view_versions(job TEXT PRIMARY KEY, version TEXT)")
            pending = db.execute("""SELECT j.*,r.registration FROM inspection_jobs j
                LEFT JOIN inspection_runs r ON j.id=r.job WHERE namespace=? AND state IN ('queued','running')""",
                (namespace,)).fetchall()
            for row in pending:
                db.execute("UPDATE inspection_jobs SET state='interrupted' WHERE id=?", (row["id"],))
                if row["registration"] and self.allowed(row, row["registration"]):
                    db.execute("DELETE FROM inspection_domains WHERE job=?", (row["id"],))
                    db.execute("DELETE FROM joint_findings WHERE job=?", (row["id"],))
                    db.execute("DELETE FROM log_checks WHERE job=?", (row["id"],))
                    db.execute("DELETE FROM metric_checks WHERE job=?", (row["id"],))
                    db.execute("DELETE FROM inspection_alerts WHERE job=?", (row["id"],))
                    db.execute("DELETE FROM inspection_details WHERE job=?", (row["id"],))
                    db.execute("""UPDATE inspection_jobs SET state='queued',finished=0,incomplete=0,
                               summary=NULL,first_gap=NULL WHERE id=?""", (row["id"],))
        self.alert_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="alert-scan")
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="inspection")
        for row in pending:
            if row["registration"] and self.allowed(row, row["registration"]):
                self.pool.submit(self._run, row["id"])

    def refresh(self):
        with self.lock:
            st = self.path.stat()
            stamp = st.st_ino, st.st_mtime_ns, st.st_size
            if self.stamp != stamp:
                self.plans = registry(self.path, self.namespace)
                self.stamp = stamp

    def allowed(self, row, version):
        reg = self.plans.get(row["plan"])
        return reg and reg[1] == version and row["owner"] in reg[0]["users"]

    def connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def close(self):
        self.stopped.set()
        if self.timer:
            self.timer.join()
        self.pool.shutdown(wait=True)
        self.alert_pool.shutdown(wait=True)

    def audit(self, actor, operation, target, status):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO inspection_audit VALUES (?,?,?,?,?,?)",
                       (self.clock(), self.namespace, actor, operation, str(target)[:128], status))

    @staticmethod
    def _frozen(db, task, registration):
        # Called only after checking the original registered plan and its owner.
        row = db.execute("SELECT snapshot FROM inspection_expansions WHERE job=?", (task,)).fetchone()
        if not row:
            return registration
        item, total, requests, preview = json.loads(zlib.decompress(row[0]))
        return item, registration[1], total, requests, preview

    def _submit(self, owner, plan_id, request=None):
        plans = self.plans
        if not isinstance(plan_id, str) or plan_id not in plans or owner not in plans[plan_id][0]["users"]:
            raise ToolError(404, "inspection plan unavailable")
        item, registration, total, _, _ = plans[plan_id]
        now = self.clock()
        expanded = None
        if request:
            try:
                if self.attachment:
                    expanded = self.attachment.expand(item, request)
                    if expanded:
                        item, digest, total, costs, preview = expanded
                concrete = workflow.materialize(item, request)
                base, *_ = fleet.prepare(concrete["plan"], fleet.Budget(**item["budget"]).size)
                if "log_scan" in concrete:
                    log_scan.validate(concrete)
                if "workload" in concrete:
                    current = workload.Allocation(concrete["plan"], self.namespace, concrete["snapshot"],
                                                  concrete["workload"], base["_links"])
                    request = dict(request, preview=current.preview())
            except ValueError as exc:
                raise ToolError(400, "window incompatible with plan") from exc
        key = {k: v for k, v in request.items() if k != "preview"} if request else None
        if expanded:
            key = dict(key, sampled_inventory=digest)
        if request and request["trigger"] == "alert":
            key = ["alert", request["rule_id"], request["event_id"]]
        version = hashlib.sha256(batch.encode([registration, key])).hexdigest() if key else registration
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("""SELECT id FROM inspection_jobs WHERE namespace=? AND owner=?
                                 AND version=? AND state IN ('queued','running','completed')""",
                                  (self.namespace, owner, version)).fetchone()
            if existing:
                return existing[0]
            active = db.execute("SELECT count(*) FROM inspection_jobs WHERE state IN ('queued','running')").fetchone()[0]
            if active >= MAX_ACTIVE:
                raise ToolError(429, "inspection queue full")
            task = uuid.uuid4().hex
            if expanded:
                snapshot = zlib.compress(batch.encode([item, total, costs, preview]), level=1)
                db.execute("INSERT INTO inspection_expansions VALUES (?,?)", (task,snapshot))
            if self.attachment:
                bound = self.attachment.version(item)
                if bound:
                    db.execute("INSERT INTO inspection_view_versions VALUES (?,?)",(task,bound))
            if "policy" in item["plan"]:
                db.execute("INSERT OR IGNORE INTO inspection_policies VALUES (?,?)",
                           (registration, batch.encode(item["plan"]["policy"])))
            db.execute("""INSERT INTO inspection_jobs(id,namespace,owner,plan,version,state,total)
                          VALUES (?,?,?,?,?,'queued',?)""", (task, self.namespace, owner, plan_id, version, total))
            db.execute("INSERT INTO inspection_runs VALUES (?,?,?,?,?,NULL)",
                       (task, registration, batch.encode(request), now, now + fleet.Budget(**item["budget"]).seconds))
        self.pool.submit(self._run, task)
        return task

    def job_access(self, owner, name, uid=None):
        self.refresh()
        for item, *_ in self.plans.values():
            if (name and owner in item["users"] and (uid is None or item.get("workload", {}).get("job_uid") == uid)
                    and item.get("workflow", {}).get("job_name") == name):
                return
        raise ToolError(404, "job unavailable")

    def submit_alert(self, args):
        self.refresh()
        owner, pid, request = workflow.alert(self.plans, args)
        if request is None:
            self.audit(owner, "recovery_notification", pid, 200)
            return {"accepted": False, "reason": "recovered"}
        task = self._submit(owner, pid, request)
        self.audit(owner, "alert", task, 200)
        return {"task_id": task, "accepted": True}

    def tick(self):
        self.refresh()
        now = int(self.clock())
        tasks = []
        for pid, (item, version, *_) in self.plans.items():
            cfg = item.get("workflow", {})
            every = cfg.get("interval_seconds")
            if not every:
                continue
            end = (now // every) * every * 1000 - 1
            lo, hi = workflow.bounds(item)
            if not lo < end <= hi:
                continue
            key = (version, end)
            previous = self.scheduled.get(pid)
            if previous and previous[0] == key:
                tasks.append(previous[1])
                continue
            request = dict(trigger="schedule", symptom="周期健康巡检", **workflow.window(item, end))
            try:
                task = self._submit(cfg["automation_user"], pid, request)
            except ToolError as exc:
                self.audit(cfg["automation_user"], "schedule", pid, exc.status)
                continue
            self.scheduled[pid] = key, task
            self.audit(cfg["automation_user"], "schedule", task, 200)
            tasks.append(task)
        return tasks

    def schedule(self):
        def run():
            while not self.stopped.is_set():
                try:
                    self.tick()
                except Exception:
                    logging.exception("inspection scheduler tick failed")
                self.stopped.wait(1)
        self.timer = threading.Thread(target=run, daemon=True, name="inspection-scheduler")
        self.timer.start()

    def _alerts(self, task, item, request, deadline, row):
        def read(*args):
            self.refresh()
            if not self.allowed(row, row["registration"]):
                raise PermissionError("access revoked")
            return self.alert_fetch(*args)

        try:
            result = alerts.scan(item, self.namespace, request, int(self.clock()), deadline, read)
        except Exception:
            logging.exception("alert scan failed for task %s", task)
            result = dict(summary=dict(coverage="partial", count=0, issue="scan_failed"), streams=[], events=[])
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO inspection_alerts VALUES (?,?,?,?)",
                       (task, batch.encode(result["summary"]), batch.encode(result["streams"]), batch.encode(result["events"])))
        return result["summary"]

    def _run(self, task):
        with closing(self.connect()) as db:
            def save(row):
                if row["kind"] in DETAIL_KINDS:
                    db.execute("INSERT INTO inspection_details VALUES (?,?,?)", (task, row["ref"], batch.encode(row)))
                    return
                if row["kind"] != "batch":
                    return
                incomplete = (row["logs"]["query_status"] != "complete" if row["source"] == "es"
                              else any(not metric["complete"] for metric in row["metrics"]))
                with db:
                    db.execute("INSERT INTO inspection_details VALUES (?,?,?)", (task, row["ref"], batch.encode(row)))
                    db.execute("""UPDATE inspection_jobs SET finished=finished+1, incomplete=incomplete+?,
                                  first_gap=COALESCE(first_gap,?) WHERE id=?""",
                               (int(incomplete), row["ref"] if incomplete else None, task))
            try:
                self.refresh()
                row = db.execute("""SELECT j.*, r.registration, r.request, r.deadline FROM inspection_jobs j
                                    JOIN inspection_runs r ON r.job=j.id WHERE j.id=?""", (task,)).fetchone()
                if not self.allowed(row, row["registration"]):
                    raise PermissionError("registration revoked")
                request = json.loads(row["request"])
                registration = self._frozen(db, task, self.plans[row["plan"]])
                registered = registration[0]
                item = workflow.materialize(registered, request)
                deadline = time.monotonic() + (row["deadline"] - self.clock())
                cfg = item.get("workflow")
                fetch = self.fetch
                if "nightingale" in item:
                    fetch = nightingale.reader(item)
                elif cfg and fetch is batch.post:
                    fetch = partial(fetch, datasource=cfg["datasource"])
                used = Counter()
                counter_lock = threading.Lock()

                def read(source, *args):
                    self.refresh()
                    if not self.allowed(row, row["registration"]):
                        raise PermissionError("access revoked")
                    with counter_lock:
                        used[source] += 1
                    return fetch(source, *args)

                with db:
                    db.execute("UPDATE inspection_jobs SET state='running' WHERE id=?", (task,))
                budget = fleet.Budget(**item["budget"])
                scan = None
                if "alert_scan" in item:
                    scan = self.alert_pool.submit(self._alerts, task, item, request, deadline, row)
                # Keep the first ES page per planned entity slice ahead of extra pages and retries.
                first_pass = budget
                if "log_scan" in item:
                    raw_requests = registration[4]["log_queries"]
                    first_pages = registration[3]["es"] - raw_requests
                    reserve = min(raw_requests, max(0, budget.es_requests - max(1, first_pages)))
                    first_pass = replace(budget, es_requests=budget.es_requests-reserve)
                summary = fleet.inspect_fleet(item["plan"], budget=first_pass, fetch=read, until=deadline,
                                              trusted_prom=item["verified_prom"], emit=save,
                                              namespace=self.namespace, site=item.get("site_mapping"),
                                              snapshot=item.get("snapshot"), workload=item.get("workload"), registration=item)
                db.commit()
                log_result = None
                if "log_scan" in item:
                    samples = log_scan.collect(item, self.namespace, read, deadline, budget.es_requests-used["es"],
                                               registered_job=registered.get("workload"))
                    if scan:
                        scan.result()
                    log_result = log_scan.save(db, task, item, samples)
                diagnosis = None
                if cfg:
                    diagnosis = investigation.run(db, task, item, request, summary, deadline,
                                                  read, budget, used, self.namespace, self.selector, log_result)
                if log_result and diagnosis is not None:
                    diagnosis["log_scan"] = log_result
                if scan:
                    alert_summary = scan.result()
                    if diagnosis is not None:
                        diagnosis["alert_count"] = alert_summary["count"]
                        diagnosis["alert_coverage"] = alert_summary["coverage"]
                with db:
                    # Reserve the writer before iterating the evidence cursor. Otherwise
                    # a concurrent status audit can prevent upgrading the read snapshot.
                    if not db.in_transaction:
                        db.execute("BEGIN IMMEDIATE")
                    audit = metric_audit.save(db, task, item, summary)
                    domain_coverage.save(db, task, item, audit)
                    if (cfg or "log_scan" in item or scan or "reference_groups" in item["plan"]
                            or item.get("cross_checks")):
                        joint.save(db, task, item, summary, audit)
                    if diagnosis is not None:
                        diagnosis["metric_findings"] = audit["alerts"]
                        diagnosis["metric_judged"] = audit["judged"]
                    db.execute("UPDATE inspection_runs SET diagnosis=? WHERE job=?", (batch.encode(diagnosis), task))
                    db.execute("UPDATE inspection_jobs SET state='completed',summary=? WHERE id=?",
                               (batch.encode(summary), task))
                # Optional demo projection must never change a committed inspection result.
                publish = getattr(self.attachment, "publish_dashboard", None)
                if publish:
                    try:
                        publish(db, task, item, summary)
                    except Exception:
                        logging.exception("Could not publish simulation dashboard snapshot")
            except Exception:
                db.rollback()
                logging.exception("inspection task failed: %s", task)
                with db:
                    db.execute("UPDATE inspection_jobs SET state='failed' WHERE id=?", (task,))

    def _read_registration(self, db, row):
        current = self.plans.get(row["plan"])
        if not current or row["owner"] not in current[0]["users"]:
            return None
        original = row["registration"] or row["version"]
        if current[1] == original:
            return current
        if row["state"] == "completed" and any(fingerprint(current[0], v) == original
                                                  for v in ("inspection-review-v14", "inspection-step-history-v13", "inspection-reference-v12", "inspection-a3-v11", "inspection-catalog-v10", "inspection-library-v9", "inspection-rules-v8", "inspection-joint-v7", "inspection-metrics-v6", "inspection-policy-v5", "inspection-logs-v4")):
            # Exact legacy registration only. Do not reuse old summaries for a new run.
            return current
        # Old demo plans wrote the retired progress field. Accept only an exact
        # reconstruction of that completed v12 registration, never new work.
        plan = current[0]["plan"]
        if (row["state"] == "completed" and plan["source"] == "synthetic"
                and plan["inspection_id"] == "a3-inspection"
                and plan["cluster_id"] in ("synthetic-a3-1024", "synthetic-a3-inspection")
                and "progress_limit_ms" not in plan):
            legacy = dict(current[0], plan=dict(plan, progress_limit_ms=30000))
            if fingerprint(legacy, "inspection-reference-v12") == original:
                return (legacy, original, *current[2:])
        # Archived reports may only survive policy-only changes. Never relax a
        # changed user, source, inventory, workload or time-window authorization.
        if row["state"] != "completed" or "policy" not in current[0]["plan"]:
            return None
        stored = db.execute("SELECT spec FROM inspection_policies WHERE registration=?", (original,)).fetchone()
        if stored:
            item = dict(current[0], plan=dict(current[0]["plan"], policy=json.loads(stored[0])))
            if fingerprint(item) == original:
                return (item, original, *current[2:])
        return None

    def _authorized(self, db, task, owner):
        if not owner:
            raise ToolError(403, "authenticated Nightingale user required")
        if not isinstance(task, str) or not TASK_ID.fullmatch(task):
            raise ToolError(400, "invalid task_id")
        row = db.execute("""SELECT j.*,r.registration,r.request,r.diagnosis FROM inspection_jobs j
                         LEFT JOIN inspection_runs r ON j.id=r.job WHERE j.id=? AND namespace=? AND owner=?""",
                         (task, self.namespace, owner)).fetchone()
        registration = self._read_registration(db, row) if row else None
        if not registration:
            raise ToolError(404, "inspection task unavailable")
        registration = self._frozen(db, task, registration)
        if row["request"] and (request := json.loads(row["request"])):
            item = workflow.materialize(registration[0], request)
            preview = registration[4]
            if "preview" in request:
                preview = dict(preview, workload=request["preview"])
            registration = (item, *registration[1:4], preview)
        return row, registration

    def history(self, owner, args):
        if (set(args) - {"plan_id", "offset"} or type(args.get("offset", 0)) is not int
                or args.get("offset", 0) < 0 or ("plan_id" in args and not workflow.identifier(args["plan_id"]))):
            raise ToolError(400, "invalid history request")
        offset = args.get("offset", 0)
        with closing(self.connect()) as db:
            entries = []
            for row in db.execute("""SELECT j.id,j.state,j.plan,j.owner,j.version,r.registration,r.submitted,r.request FROM inspection_jobs j
                    JOIN inspection_runs r ON j.id=r.job WHERE namespace=? AND owner=? ORDER BY submitted DESC,j.rowid DESC""",
                    (self.namespace, owner)):
                if args.get("plan_id", row["plan"]) != row["plan"] or not self._read_registration(db, row):
                    continue
                if offset:
                    offset -= 1
                    continue
                req = json.loads(row["request"]) or {}
                plan = self.plans[row["plan"]][0]["plan"]
                entries.append(dict(task_id=row["id"], state=row["state"], plan_id=row["plan"],
                                    trigger=req.get("trigger", "fixed"), end_ms=req.get("end_ms", plan["end_ms"])))
                if len(entries) == 8:
                    break
        return dict(items=entries, next_offset=args.get("offset", 0)+8 if len(entries)==8 else None)

    def report(self, task, owner):
        try:
            self.refresh()
            data = self._report(task, owner)
        except ToolError as exc:
            self.audit(owner, "report", task, exc.status)
            raise
        self.audit(owner, "report", task, 200)
        return data

    def _report(self, task, owner):
        from .report import render, SCOPE, utc

        with closing(self.connect()) as db:
            row, registration = self._authorized(db, task, owner)
            if row["state"] != "completed" or not row["summary"] or row["finished"] != row["total"]:
                raise ToolError(409, "inspection report not ready")

            def records():
                plan = registration[0]["plan"]
                header = dict(kind="plan", **{k: plan[k] for k in SCOPE})
                if "policy" in plan:
                    header["policy"] = plan["policy"]
                if "site_mapping" in registration[0]:
                    header["mapping_revision"] = registration[0]["site_mapping"]["revision"]
                if "snapshot" in registration[0]:
                    header["snapshot"] = registration[0]["snapshot"]
                if "workload" in registration[0]:
                    header.update(namespace=self.namespace, workload=registration[0]["workload"])
                    if "network_inventory" in plan:
                        header["network_inventory"] = plan["network_inventory"]
                yield header
                for detail in db.execute("SELECT data FROM inspection_details WHERE job=? ORDER BY ref", (task,)):
                    yield json.loads(detail["data"])
                yield dict(kind="summary", **json.loads(row["summary"]))

            try:
                scan = None
                if "alert_scan" in registration[0]:
                    stored = db.execute("SELECT * FROM inspection_alerts WHERE job=?", (task,)).fetchone()
                    if not stored:
                        raise ValueError("alert scan missing")
                    scan = {k:json.loads(stored[k]) for k in ("summary", "events", "streams")}
                audit = metric_audit.summary(db, task)
                tables = None
                # Keep the plain fleet report layout when only built-ins were added.
                # Threshold evidence is already in the batch tables in both rendering paths.
                revision = registration[0]["plan"].get("policy", {}).get("revision")
                if audit and ("snapshot" in registration[0] or "faultdiag" in registration[0]["plan"] or revision not in (None, policy.LIBRARY_VERSION) or scan):
                    tables = metric_audit.sections(db, task, audit, utc)
                combined = joint.for_report(db, task, registration[0], json.loads(row["summary"]), audit)
                domains = domain_coverage.load(db, task)
                if domains and domains != domain_coverage.collect(db, task, registration[0]):
                    raise ValueError("inconsistent domain evidence")
                html = render(records(), task_id=task, domain_results=domains, metric_summary=audit, metric_tables=tables, combined=combined,
                              diagnosis=json.loads(row["diagnosis"] or "null"),
                              log_checks=log_scan.load(db, task) if "log_scan" in registration[0] else None,
                              alert_scan=scan).encode("utf-8")
                if self.attachment:
                    return self.attachment.attach(db,task,registration[0],json.loads(row["summary"]),combined,html)
                return html
            except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                raise ToolError(409, "inspection evidence inconsistent") from exc

    def call(self, tool, args, owner):
        target = args.get("task_id", args.get("plan_id", ""))
        try:
            self.refresh()
            result = self._call(tool, args, owner)
        except ToolError as exc:
            self.audit(owner, tool, target, exc.status)
            raise
        self.audit(owner, tool, result.get("task_id", target), 200)
        return result

    def _call(self, tool, args, owner):
        if not isinstance(owner, str) or not owner.strip():
            raise ToolError(403, "authenticated Nightingale user required")
        if tool not in TOOLS:
            raise ToolError(404, "unknown inspection tool")
        if tool == PLANS:
            if args:
                raise ToolError(400, "unexpected plan parameters")
            items = []
            for pid, (item, *_) in self.plans.items():
                if owner not in item["users"]:
                    continue
                plan = item["plan"]
                dynamic = "workflow" in item
                lo, hi = workflow.bounds(item) if dynamic else (plan["start_ms"], plan["end_ms"])
                items.append(dict(plan_id=pid, cluster_id=plan["cluster_id"], source=plan["source"],
                                  job_name=item.get("workflow", {}).get("job_name"),
                                  attempt_id=item.get("workload", {}).get("attempt_id"),
                                  dynamic=dynamic, start_ms=lo, end_ms=hi))
            return dict(items=items, now_ms=int(self.clock()*1000))
        if tool == START and "last_minutes" in args:
            minutes = args["last_minutes"]
            if (set(args) != {"plan_id", "last_minutes"} or args["plan_id"] != "a3-inspection"
                    or type(minutes) is not int or minutes not in (10, 15)):
                raise ToolError(400, "invalid A3 demo preset")
            with self.lock:
                reg = self.plans.get(args["plan_id"])
                if (not reg or owner not in reg[0]["users"] or reg[0]["plan"]["source"] != "synthetic"
                        or reg[0]["plan"]["cluster_id"] != "synthetic-a3-1024"):
                    raise ToolError(404, "A3 demo plan unavailable")
                end = int(self.clock()*1000)
                return self._call(START, dict(plan_id=args["plan_id"], start_ms=end-minutes*60000, end_ms=end), owner)
        if tool == START and set(args) != {"plan_id"}:
            if (set(args) != {"plan_id", "start_ms", "end_ms"} or not workflow.identifier(args["plan_id"])
                    or any(type(args[k]) is not int for k in ("start_ms", "end_ms"))
                    or args["end_ms"] > int(self.clock()*1000)):
                raise ToolError(400, "invalid inspection window")
            pid = args["plan_id"]
            with self.lock:
                registration = self.plans.get(pid)
                if not registration or owner not in registration[0]["users"]:
                    raise ToolError(404, "inspection plan unavailable")
                item = registration[0]
                if "workflow" not in item:
                    raise ToolError(400, "fixed plan has no dynamic window")
                if "workload" in item:
                    selected = workflow.resolve(self.plans, owner, dict(args, job_name=item["workflow"]["job_name"]))
                else:
                    span = workflow.window(item, args["end_ms"], args["start_ms"])
                    selected = pid, dict(trigger="manual", symptom="集群巡检", **span)
                args = {"task_id": self._submit(owner, *selected)}
            tool = STATUS
        if tool == workflow.HISTORY:
            return self.history(owner, args)
        if tool == workflow.MANUAL:
            selected = workflow.resolve(self.plans, owner, args)
            if isinstance(selected, dict):
                return selected
            args = {"task_id": self._submit(owner, *selected)}
            tool = STATUS
        required = {"plan_id"} if tool == START else {"task_id"}
        optional = {"ref", "position", "node_uid"} if tool == EVIDENCE else set()
        if tool == BRIEF:
            optional = {"position"}
        if not required <= set(args) or set(args) - required - optional:
            raise ToolError(400, "invalid inspection parameters")
        task = self._submit(owner, args["plan_id"]) if tool == START else args["task_id"]
        with closing(self.connect()) as db:
            row, registration = self._authorized(db, task, owner)
            if tool == BRIEF:
                return brief.render(db, task, registration[0], row, args.get("position"))
            response = dict(task_id=task, plan_id=row["plan"], state=row["state"],
                            processed_batches=row["finished"], planned_batches=row["total"])
            if "alert_scan" in registration[0] and tool in (START, STATUS, SUMMARY):
                stored = db.execute("SELECT summary FROM inspection_alerts WHERE job=?", (task,)).fetchone()
                response["alerts"] = json.loads(stored[0]) if stored else {"coverage": "pending"}
            if tool == STATUS:
                response.update(incomplete_batches=row["incomplete"], first_gap_ref=row["first_gap"])
            if tool in (START, STATUS):
                item = registration[0]
                response.update(planned_queries=registration[3], **{
                    k: item["plan"][k] for k in ("cluster_id", "source", "start_ms", "end_ms")})
                if "site_mapping" in item:
                    site = item["site_mapping"]
                    names = {n for group in item["plan"]["groups"] for n in group["metrics"]}
                    response.update(mapping_revision=site["revision"], missing_metric_mappings=len(names - site["metrics"].keys()),
                                    logs_mapped=site["logs"] is not None and ("nightingale" not in item or "es" in item["nightingale"]))
                budget = fleet.Budget(**item["budget"])
                if "snapshot" in item:
                    response["preflight"] = registration[4]
                response["vdie_id_scope"] = item["plan"].get("vdie_id_scope", "node")
                response["request_caps"] = {"prom": budget.prom_requests, "es": budget.es_requests}
            if tool == SUMMARY and row["summary"]:
                response["summary"] = json.loads(row["summary"])
                if "log_scan" in registration[0]:
                    response["log_checks"] = log_scan.summary(db, task)
                audit = metric_audit.summary(db, task)
                if audit:
                    response["metric_checks"] = audit
                    # Retain the legacy base-rule breakdown for existing consumers.
                    # The separate ledger is authoritative for the combined decision.
                response["report_path"] = f"/api/n9e/sre-inspections/{task}/report"
            if tool == DIAGNOSIS:
                response["diagnosis"] = json.loads(row["diagnosis"] or "null")
                info = joint.summary(db, task)
                if info is not None:
                    response["joint"] = info
                    room = 3800 - len(batch.encode(response)) - 20
                    page = joint.node_findings(db, task, registration[0].get("workload"), budget=min(room, 2100))
                    if len(batch.encode(page)) <= room:
                        response["node_findings"] = page
            if tool == EVIDENCE:
                response.update(self._evidence(db, task, args, registration[0].get("workload")))
                evidence = response["evidence"]
                version = evidence.get("product_version")
                if version:
                    spec = registration[0]["plan"].get("policy", {})
                    keys = {(family, code, version) for family, code in policy.codes(evidence)}
                    matches = [v for v in spec.get("knowledge", []) if policy.code_key(v) in keys]
                    if matches:
                        response["knowledge_revision"] = spec["revision"]
                        response["knowledge"] = []
                        for match in matches:
                            response["knowledge"].append(match)
                            if len(batch.encode(response)) > 3700:
                                response["knowledge"].pop()
                                response["knowledge_omitted"] = len(matches) - len(response["knowledge"])
                                break
        if "summary" in response:
            for group in (response["summary"], response["summary"].get("baseline", {})):
                while group.get("examples") and len(batch.encode(response)) > 3800:
                    group["examples"].pop()
                    group["omitted_nodes"] += 1
        if len(batch.encode(response)) > 3800 and "log_checks" in response:
            checks = response["log_checks"]
            response["log_checks"] = {k:checks[k] for k in ("coverage","checked","alerts","examples","ref")}
            response["log_checks"]["details_in_report"] = True
        if len(batch.encode(response)) > 3800:
            raise ToolError(413, "inspection response over budget")
        return response

    @staticmethod
    def _evidence(db, task, args, job):
        ref, pos, uid = args.get("ref"), args.get("position", 0), args.get("node_uid")
        if (not isinstance(ref, str) or type(pos) is not int or pos < 0 or
                ("node_uid" in args and (not isinstance(uid, str) or not batch.ID.fullmatch(uid)))):
            raise ToolError(400, "expected batch ref and nonnegative position")
        if ref == "inspection-domains":
            domains = domain_coverage.load(db, task)
            if uid or not domains or pos >= len(domains):
                raise ToolError(404, "domain evidence unavailable")
            key = list(domains)[pos]
            result = dict(ref=ref, position=pos, matches=len(domains), evidence=dict(domain=key, **domains[key]))
            if pos+1 < len(domains):
                result["next_position"] = pos+1
            return result
        if ref == "node-findings":
            if uid or joint.summary(db, task) is None:
                raise ToolError(404, "node findings unavailable")
            page = joint.node_findings(db, task, job, pos, budget=3000)
            if not page["items"]:
                raise ToolError(404, "node position unavailable")
            return dict(ref=ref, position=pos, evidence=page)
        if ref == "joint":
            if uid:
                raise ToolError(400, "joint findings use absolute positions")
            result = joint.evidence(db, task, pos)
            if not result:
                raise ToolError(404, "joint evidence unavailable")
            return result
        if ref == "log-sources":
            records = brief.log_sources(db, task)
            if uid or pos >= len(records):
                raise ToolError(404, "log source unavailable")
            result = dict(ref=ref, position=pos, matches=len(records), evidence=records[pos])
            if pos + 1 < len(records):
                result["next_position"] = pos + 1
            return result
        if ref == "log-checks":
            if uid:
                raise ToolError(400, "log checks use absolute positions")
            result = log_scan.evidence(db, task, pos)
            if not result:
                raise ToolError(404, "log check unavailable")
            return result
        if ref == "metric-checks":
            if uid:
                raise ToolError(400, "metric checks use absolute positions")
            result = metric_audit.evidence(db, task, pos)
            if not result:
                raise ToolError(404, "metric check unavailable")
            return result
        if ref in ("alerts", "alert-sources"):
            scan = db.execute("SELECT events,streams FROM inspection_alerts WHERE job=?", (task,)).fetchone()
            if not scan:
                raise ToolError(404, "alert scan unavailable")
            records = json.loads(scan["events" if ref == "alerts" else "streams"])
            if uid:
                records = [e for e in records if e.get("labels", {}).get("node_uid") == uid]
            if pos >= len(records):
                raise ToolError(404, "alert evidence unavailable")
            result = dict(ref=ref, position=pos, matches=len(records), evidence=records[pos])
            if pos + 1 < len(records):
                result["next_position"] = pos + 1
            return result
        stored = db.execute("SELECT data FROM inspection_details WHERE job=? AND ref=?", (task, ref)).fetchone()
        if not stored:
            raise ToolError(404, "batch unavailable")
        detail = json.loads(stored["data"])
        if detail.get("kind") in DETAIL_KINDS:
            items = detail.pop("evidence")
            if uid:
                items = [r for r in items if r.get("node_uid", detail.get("node_uid")) == uid]
        elif detail["source"] == "prom":
            if uid:
                items = [dict(r, query_status=m["query_status"]) for m in detail["metrics"]
                         for r in m["signals"] if r["labels"]["node_uid"] == uid]
                items.sort(key=lambda r: (not bool(r["evidence"].get("correlations")), r["metric"], r["labels"]["vdie_id"]))
            else:
                items = [dict(metric=m["metric"], query_status=m["query_status"], reason=m["reason"], **r)
                         for m in detail["metrics"] for r in m["resources"]]
        else:
            logs = detail["logs"]
            items = [dict(r, query_status=logs["query_status"]) for r in logs["events"]
                     if not uid or r.get("node_uid") == uid]
            if not items and not uid:
                items = [dict(query_status=logs["query_status"], reason=logs["reason"], events=0)]
        if pos >= len(items):
            raise ToolError(404, "evidence unavailable")
        result = dict(ref=ref, position=pos, matches=len(items), evidence=items[pos])
        if detail.get("kind") in DETAIL_KINDS:
            result["comparison" if detail["kind"] == "baseline" else "event"] = detail
        if pos+1 < len(items):
            result["next_position"] = pos+1
        return result
