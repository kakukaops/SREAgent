"""Operator handoff. Investigation and scheduler evidence are read-only; only the journal is writable."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time

from modules.admin.src import recovery
from modules.common.training_identity import IDENTIFIER, MAX_BYTES, profile_identity
from modules.common import investigation_view as rolling
from modules.common.tool_contract import TASK_ID
from modules.topology.src.training_topology import timestamp

BINDING = ("node_uid", "node", "pod_uid", "physical_npu")


def identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def references(value):
    return (isinstance(value, list) and all(map(identifier, value))
            and len(value) == len(set(value)))


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def checks_for(snapshot, now, task, target, placements, max_age):
    observed = None
    try:
        observed = timestamp(snapshot.get("observed_at")).timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    expires = observed + max_age if observed is not None else None
    assigned = snapshot.get("placements")
    spares = snapshot.get("spare_node_uids")
    proposed = snapshot.get("target_node_uids")
    exact = (references(proposed) and bool(target) and sorted(proposed) == target)
    supplied = snapshot.get("identity")
    return {
        "snapshot": bool(snapshot) and snapshot.get("source") == "customer_observed",
        "fresh": observed is not None and task["checked_at"] <= observed <= now < expires,
        "identity": supplied == task["identity"],
        "version": (snapshot.get("task_id") == task["task_id"]
                    and type(snapshot.get("revision")) is int and snapshot["revision"] == task["revision"]
                    and type(snapshot.get("check_attempt")) is int and snapshot["check_attempt"] == task["check_attempt"]),
        "bindings": (exact and bool(placements) and isinstance(assigned, dict)
                     and all(isinstance(assigned.get(rank), dict)
                             and all(identifier(asset[k]) and assigned[rank].get(k) == asset[k] for k in BINDING)
                             for rank, asset in placements.items())),
        "impact": snapshot.get("impact_verified") is True,
        "checkpoint": snapshot.get("checkpoint_valid") is True and identifier(snapshot.get("checkpoint_id")),
        "capacity": (exact and references(spares) and len(spares) >= len(target)
                     and not set(spares).intersection(target) and snapshot.get("spare_capacity") is True),
        "placement": exact and snapshot.get("compatible_placement") is True,
        "approval": snapshot.get("operator_approved") is True and identifier(snapshot.get("approval_ref")),
        "rollback": identifier(snapshot.get("rollback_ref")),
    }, expires


class Handoff:
    def __init__(self, investigations, journal, root, namespace, max_age=30, *, policy=recovery.Policy()):
        if not 1 <= max_age <= 3600:
            raise ValueError("invalid handoff snapshot lifetime")
        self.namespace = namespace
        self.source = Path(investigations).resolve().as_uri() + "?mode=ro"
        self.root = Path(root).resolve()
        self.max_age = max_age
        self.policy = policy
        self.journal = Path(journal)
        if self.journal.resolve() == Path(investigations).resolve():
            raise ValueError("use a separate handoff journal")
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS handoff_log (
                namespace TEXT NOT NULL, task_id TEXT NOT NULL, operation_id TEXT NOT NULL,
                kind TEXT NOT NULL, recorded_at REAL NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(namespace, operation_id, kind),
                UNIQUE(namespace, task_id, kind))""")

    def connect(self):
        db = sqlite3.connect(self.journal, timeout=3, uri=True)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def snapshot(path):
        try:
            if path.resolve(strict=True) != path or not path.is_file():
                return {}
            with path.open("rb") as handle:
                body = handle.read(MAX_BYTES + 1)
            record = json.loads(body) if len(body) <= MAX_BYTES else None
            return record if isinstance(record, dict) else {}
        except (ValueError, OSError, RuntimeError):
            return {}

    def tasks(self, db):
        rows = db.execute("""SELECT id, request, revision, status, deadline_at, resolved_at FROM src.fault_investigations
                             WHERE namespace=? AND origin='alert' AND deadline_at IS NOT NULL
                             ORDER BY updated_at DESC, id LIMIT 20""", (self.namespace,))
        return {"tasks": [dict(task_id=row["id"], identity=profile_identity(json.loads(row["request"])),
                               revision=row["revision"], status=rolling.public_status(row, time.time())) for row in rows]}

    def detail(self, db, task_id):
        row = db.execute("""SELECT * FROM src.fault_investigations WHERE namespace=? AND id=?
                            AND origin='alert' AND deadline_at IS NOT NULL""", (self.namespace, task_id)).fetchone()
        if not row:
            raise FileNotFoundError("未找到观测告警")
        request = json.loads(row["request"])
        identity = profile_identity(request)
        if identity["namespace"] != self.namespace:
            raise PermissionError("namespace mismatch")
        payload = json.loads(row["result"] or "{}")
        report = payload.get("diagnosis", {}).get("report", {})
        diagnosis = report.get("diagnosis", {})
        scope = diagnosis.get("node_scope", {})
        directory = self.root / identity["cluster_id"] / identity["namespace"]
        snapshot = self.snapshot(directory / (identity["run_id"] + ".json"))
        now = time.time()
        attempt = payload.get("check_attempt")
        live = rolling.summary(row, now, attempt)["rolling"]
        target = live["current_review_node_uids"]
        last = live["last_observation"] or {}
        task = dict(task_id=task_id, revision=row["revision"], check_attempt=attempt,
                    identity=identity, checked_at=last.get("checked_at", row["updated_at"]))
        placements, nodes = {}, []
        candidates = {c["rank"]: c for c in diagnosis.get("candidates", []) if "rank" in c}
        phase_extra = {(r["rank"], r["phase"]): r["extra_ms"] for r in diagnosis.get("rank_phase_regressions", [])}
        consistent = True
        for node in scope.get("nodes", []):
            members = []
            for rank in node["ranks"]:
                c = candidates.get(rank, {})
                asset = {k: c.get(k) for k in BINDING}
                if node["node_uid"] in target:
                    if (asset["node_uid"] != node["node_uid"] or asset["node"] != node["node"]
                            or str(rank) in placements):
                        consistent = False
                    placements[str(rank)] = asset
                members.append(dict(rank=rank, **asset, evidence=c.get("evidence"),
                                    confidence=c.get("resource_evidence", {}).get("confidence")))
            support = []
            for item in node["support"]:
                rank, phase = item["rank"], item["phase"]
                signals = candidates.get(rank, {}).get("resource_evidence", {}).get("signals", [])
                signal = next((sig for sig in signals if sig["phase"] == phase and sig["metric"] == item["metric"]
                               and sig["relation"] == "supports"), {})
                support.append(dict(item, extra_ms=phase_extra.get((rank, phase)),
                                    healthy_median=signal.get("healthy_median"),
                                    incident_value=signal.get("incident_value")))
            nodes.append(dict(node, members=members, support=support))
        checks, expires = checks_for(snapshot, now, task, target, placements, self.max_age)
        complete = (bool(target) and scope.get("status") == "review" and consistent
                    and sorted(n["node_uid"] for n in nodes) == target == scope.get("review_node_uids")
                    and all(n["status"] == "review" and n["support"] and n["ranks"] for n in nodes))
        checks = dict(current=(live["validity"] == "current" and row["status"] == "completed"
                               and report.get("identity") == identity and payload.get("state") == "anomalous"),
                      production=report.get("source") == "customer_observed" and identity["cluster_id"] != "synthetic-a3",
                      complete=complete, **checks)
        history = [dict(kind=r["kind"], recorded_at=r["recorded_at"], **json.loads(r["payload"]))
                   for r in db.execute("""SELECT * FROM handoff_log WHERE namespace=? AND task_id=?
                                          ORDER BY recorded_at, kind""", (self.namespace, task_id))]
        proof = {k: snapshot.get(k) for k in ("observed_at", "checkpoint_id", "approval_ref",
                                               "rollback_ref", "spare_node_uids")} if checks["identity"] else {}
        if not references(proof.get("spare_node_uids")):
            proof.pop("spare_node_uids", None)
        reference = dict(report.get("recovery_baseline", {}), alert_at=row["created_at"])
        version = digest([task, target, placements, snapshot, reference])
        post = {}
        if len(history) == 2 and history[1]["outcome"] == "executed":
            post = self.snapshot(directory / identity["run_id"] / (task_id + ".recovery.json"))
        assessment = recovery.assess(history, task_id, post, now, self.policy)
        return dict(**task, version=version, rolling=live, source=report.get("source"),
                    state=payload.get("state"), scope_status=scope.get("status"), nodes=nodes,
                    baseline=report.get("baseline", {}), coverage=scope.get("coverage", {}),
                    waiting_ranks=scope.get("waiting_ranks", []), unresolved_ranks=scope.get("unresolved_ranks", []),
                    shared_groups=scope.get("shared_groups", []), common_shifts=scope.get("common_shifts", []),
                    recovery_baseline=reference, recovery=assessment,
                    checks=checks, proof=proof, history=history, server_time=now,
                    valid_until=min(row["deadline_at"], expires) if expires is not None else row["deadline_at"],
                    can_confirm=all(checks.values()) and not history, eviction_authorized=False)

    def record(self, db, data, task_id, receipt):
        op, operator = data.get("operation_id"), data.get("operator")
        if not identifier(op) or not identifier(operator):
            raise ValueError("请填写操作单号和经办人工号")
        kind = "receipt" if receipt else "confirmed"
        entry = dict(operation_id=op, operator=operator)
        if receipt:
            outcome = data.get("outcome")
            actual = data.get("actual_node_uids")
            if (outcome not in ("executed", "failed", "cancelled") or not references(actual)
                    or not identifier(data.get("receipt_ref"))):
                raise ValueError("无效的执行回执")
            entry.update(outcome=outcome, actual_node_uids=sorted(actual), receipt_ref=data["receipt_ref"])
        else:
            if data.get("acknowledged") is not True or not isinstance(data.get("version"), str):
                raise ValueError("请先核对本次交接内容")
            entry.update(version=data["version"])
        previous = db.execute("""SELECT * FROM handoff_log WHERE namespace=? AND operation_id=? AND kind=?""",
                              (self.namespace, op, kind)).fetchone()
        if previous:
            saved = json.loads(previous["payload"])
            if previous["task_id"] != task_id or any(saved.get(k) != v for k, v in entry.items()):
                raise FileExistsError("操作单号已使用，不能覆盖原记录")
            return dict(status="already_recorded", kind=kind, operation_id=op, eviction_authorized=False)

        if receipt:
            original = db.execute("""SELECT payload FROM handoff_log WHERE namespace=? AND task_id=?
                                     AND operation_id=? AND kind='confirmed'""",
                                  (self.namespace, task_id, op)).fetchone()
            if not original:
                raise ValueError("缺少原交接记录")
            planned = set(json.loads(original["payload"])["node_uids"])
            if (not set(actual) <= planned or (outcome == "executed" and set(actual) != planned)
                    or (outcome == "cancelled" and actual)):
                raise ValueError("回执节点与原交接范围不符，部分执行请登记失败及实际节点")
        else:
            view = self.detail(db, task_id)
            if not view["can_confirm"] or view["version"] != entry["version"] or time.time() >= view["valid_until"]:
                raise FileExistsError("调查或快照已变化、已交接或仍有缺口，请刷新")
            entry.update(node_uids=view["rolling"]["current_review_node_uids"],
                         **{k: view[k] for k in ("identity", "revision", "check_attempt", "proof", "valid_until",
                                                  "nodes", "checks", "recovery_baseline")})
        try:
            db.execute("INSERT INTO handoff_log VALUES (?,?,?,?,?,?)",
                       (self.namespace, task_id, op, kind, time.time(), json.dumps(entry)))
        except sqlite3.IntegrityError as exc:
            raise FileExistsError("该调查已登记，请刷新") from exc
        return dict(status="recorded", kind=kind, operation_id=op, eviction_authorized=False)

    def request(self, action, data):
        with closing(self.connect()) as db, db:
            db.execute("ATTACH DATABASE ? AS src", (self.source,))
            if action == "handoff-list":
                return self.tasks(db)
            task_id = data.get("task_id")
            if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
                raise ValueError("无效的调查任务编号")
            if action == "handoff-detail":
                return self.detail(db, task_id)
            if action not in {"handoff-confirm", "handoff-receipt"}:
                raise ValueError("无效的交接操作")
            # Reserve the journal writer before reading the attached, read-only investigation state.
            db.execute("BEGIN IMMEDIATE")
            return self.record(db, data, task_id, action == "handoff-receipt")
