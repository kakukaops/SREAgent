"""Read-only task and dashboard views shared by the console and diagnostics."""
import json
import re
from pathlib import Path
from urllib.parse import urlencode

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


def expired(row, now):
    return row["deadline_at"] is not None and now >= row["deadline_at"]


def public_status(row, now):
    if expired(row, now) and row["status"] in ("queued", "running", "blocked"):
        return "timed_out"
    return row["status"]


def summary(row, now, check_attempt, *, compact=False):
    """Current means usable for investigation only. Old scopes remain explicitly historical."""
    if row["deadline_at"] is None:
        return {}
    status = public_status(row, now)
    last = json.loads(row["last_observation"] or "null")
    if row["resolved_at"]:
        validity = "resolved"
    elif expired(row, now):
        validity = "expired"
    elif status in {"failed", "blocked", "exhausted"}:
        validity = status
    elif not last or last["revision"] != row["revision"] or last["attempt"] != check_attempt:
        validity = "unverified"
    elif last["truncated"]:
        validity = "truncated"
    else:
        validity = "current"
    result = dict(validity=validity, deadline_at=row["deadline_at"], checks=row["checks"],
                  next_check_at=row["available_at"] if status == "queued" else None,
                  stop_reason="deadline" if status == "timed_out" else row["stop_reason"],
                  eviction_authorized=False)
    if not compact:
        result.update(last_observation=last,
                      incident_review_node_uids=last.get("incident_review_node_uids", [])
                      if validity == "current" and not last.get("incident_truncated") else [],
                      current_review_node_uids=last["review_node_uids"] if validity == "current" else [])
    return {"rolling": result}
