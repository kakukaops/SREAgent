"""Conservative coverage status for Nightingale built-in tool observations.

A native response can prove truncation or failure. It cannot attest to the
inventory, effective time window and completeness of the backend query.
"""
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Assessment:
    status: str
    reason: str


def assess_builtin(tool: str, observation: str) -> Assessment:
    """Classify the tool envelope only. Never infer health from its content."""
    if tool not in {"query_prometheus", "query_log"}:
        raise ValueError("unsupported built-in query tool")
    text = observation.strip()
    if text.startswith("Error:"):
        return Assessment("failed", "tool_error")
    if text.startswith("(观测过长已截断") or text.endswith("... (truncated)"):
        return Assessment("truncated", "observation_clipped")
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        return Assessment("unknown", "unreadable_observation")
    if not isinstance(body, dict):
        return Assessment("unknown", "invalid_envelope")
    if tool == "query_log":
        count, total, items = (body.get(key) for key in ("count", "total", "items"))
        if (type(count) is not int or type(total) is not int or count < 0 or total < count
                or "items" not in body or not (isinstance(items, list) and len(items) == count
                                               or items is None and count == 0)):
            return Assessment("unknown", "inconsistent_log_counts")
        if total > count:
            return Assessment("truncated", "more_hits_than_items")
        return Assessment("unknown", "backend_completeness_unverified")
    if body.get("warnings"):
        return Assessment("unknown", "backend_warning")
    if body.get("query_type") not in ("instant", "range") or body.get("result_type") not in ("vector", "matrix"):
        return Assessment("unknown", "not_device_series")
    if not isinstance(body.get("data"), list):
        return Assessment("unknown", "invalid_envelope")
    return Assessment("unknown", "backend_completeness_unverified")
