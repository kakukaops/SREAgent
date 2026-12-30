"""Version and lifetime of a single observed slow-Step alert, independent of worker leases."""
import json
from contextvars import ContextVar

from modules.common.investigation_view import expired, public_status, summary
from modules.topology.src.training_topology import timestamp

DEFAULT_BUDGET_SECONDS = 60
MAX_CHECKS = 12
SUMMARY_LIMIT = 32

# Worker-local access, never taken from tool arguments or returned in a report.
detail_pages = ContextVar("detail_pages", default=None)


def newer(previous, current):
    """Neither the target nor the evidence cutoff may go backwards."""
    old_step, step = int(previous["step_id"]), int(current["step_id"])
    before, cutoff = timestamp(previous["event_time"]), timestamp(current["event_time"])
    if step < old_step or cutoff < before:
        return False
    if step > old_step or cutoff > before:
        return True
    return current.get("evidence_revision", 0) > previous.get("evidence_revision", 0)


def retryable(result):
    if result["state"] in {"pending", "evidence_gap"}:
        return True
    report = result["diagnosis"].get("report", {})
    scope = report.get("diagnosis", {}).get("node_scope", {})
    return scope.get("status") in {"partial", "undetermined"}


def observation(row, result, attempt, now):
    """Remember one bounded snapshot, not a history of full backend payloads."""
    if result["state"] not in {"anomalous", "normal", "excluded_stage"}:
        return row["last_observation"]
    scope = result["diagnosis"]["report"].get("diagnosis", {}).get("node_scope", {})
    previous = json.loads(row["last_observation"] or "{}")
    request = json.loads(row["request"])
    old = set(previous.get("review_node_uids", []))
    nodes = set(scope.get("review_node_uids", [])) if result["state"] == "anomalous" else set()
    incident = scope.get("incident_review_node_uids", sorted(nodes))
    truncated = len(nodes) > SUMMARY_LIMIT
    comparable = not truncated and not previous.get("truncated")
    return json.dumps(dict(
        revision=row["revision"], attempt=attempt, step_id=request["step_id"],
        event_time=request["event_time"], checked_at=now, status=scope.get("status", result["state"]),
        incident_review_node_uids=incident[:SUMMARY_LIMIT], incident_truncated=len(incident) > SUMMARY_LIMIT,
        review_node_uids=sorted(nodes)[:SUMMARY_LIMIT], review_count=len(nodes), truncated=truncated,
        added=sorted(nodes - old) if comparable else None, removed=sorted(old - nodes) if comparable else None,
    ))
