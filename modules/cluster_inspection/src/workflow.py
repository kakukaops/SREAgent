"""Authorized investigation templates, incident selection and immutable time windows."""
import re

from modules.common.tool_contract import JOB_NAME, ToolError
from . import batch

MANUAL = "investigate_training_job"
HISTORY = "list_cluster_inspections"


def identifier(value):
    return isinstance(value, str) and batch.ID.fullmatch(value)


def validate(item):
    cfg = item["workflow"]
    required = {"window_seconds", "token_budget", "max_steps"}
    if "nightingale" not in item:
        required.add("datasource")
    optional = {"job_name", "automation_user", "interval_seconds", "rule_id", "valid_from_ms", "valid_to_ms",
                "model_selector"}
    if (not isinstance(cfg, dict) or not required <= set(cfg) <= required | optional
            or ("datasource" in cfg and (not isinstance(cfg["datasource"], str)
                or not re.fullmatch("[A-Z][A-Z0-9_]{0,31}", cfg["datasource"])))
            or "snapshot" not in item or type(cfg.get("model_selector", False)) is not bool):
        raise ValueError("invalid workflow settings")
    for key, lo, hi in (("window_seconds", 1, 3600), ("token_budget", 0, 1000000), ("max_steps", 0, 12),
                        ("interval_seconds", 1, 86400)):
        if key in cfg and (type(cfg[key]) is not int or not lo <= cfg[key] <= hi):
            raise ValueError("invalid workflow budget")
    if ("job_name" in cfg) != ("workload" in item) or ("job_name" in cfg and (
            not isinstance(cfg["job_name"], str) or not JOB_NAME.fullmatch(cfg["job_name"]))):
        raise ValueError("named investigation requires one verified workload")
    if "rule_id" in cfg and not identifier(cfg["rule_id"]):
        raise ValueError("invalid inspection rule")
    if ("rule_id" in cfg or "interval_seconds" in cfg) and cfg.get("automation_user") not in item["users"]:
        raise ValueError("automation requires a registered principal")
    if "valid_from_ms" in cfg or "valid_to_ms" in cfg:
        lo, hi = cfg.get("valid_from_ms"), cfg.get("valid_to_ms")
        if (type(lo) is not int or type(hi) is not int or not 0 < lo < hi < 10**14
                or not lo <= item["plan"]["start_ms"] < item["plan"]["end_ms"] <= hi
                or ("workload" in item and item["plan"]["source"] != "synthetic")
                or "baseline" in item["plan"] or item["plan"].get("diagnostic_refs")):
            raise ValueError("rolling validity requires a bounded cluster inventory without incident references")
        for group in item["plan"].get("reference_groups",[]):
            if (not isinstance(group,dict) or type(group.get("until_ms")) is not int
                    or type(group.get("valid_to_ms")) is not int or group["until_ms"]>=lo
                    or group["valid_to_ms"]<=hi):
                raise ValueError("rolling comparisons require verified history and full validity")


def bounds(item):
    cfg, plan = item["workflow"], item["plan"]
    return cfg.get("valid_from_ms", plan["start_ms"]), cfg.get("valid_to_ms", plan["end_ms"])


def window(item, end, start=None):
    lo, hi = bounds(item)
    if not lo < end <= hi:
        raise ToolError(404, "outside approved inventory validity")
    if start is None:
        start = max(lo, end - item["workflow"]["window_seconds"] * 1000)
    if not lo <= start < end or end - start > 3600000:
        raise ToolError(400, "invalid or unauthorized window")
    return {"start_ms": start, "end_ms": end}


def materialize(item, request):
    if not request:
        return item
    item = dict(item)
    span = window(item, request["end_ms"], request["start_ms"])
    for key in ("plan", "snapshot"):
        item[key] = dict(item[key], **span)
    if "workload" in item:
        job = item["workload"] = dict(item["workload"])
        job["segments"] = [dict(s, start_ms=max(s["start_ms"], span["start_ms"]),
                                end_ms=min(s["end_ms"], span["end_ms"]))
                           for s in job["segments"]
                           if s["start_ms"] <= span["end_ms"] and s["end_ms"] >= span["start_ms"]]
    return item


def resolve(plans, owner, args):
    if (not {"job_name", "end_ms"} <= set(args) <= {"job_name", "start_ms", "end_ms", "symptom", "plan_id"}
            or type(args["end_ms"]) is not int or ("start_ms" in args and type(args["start_ms"]) is not int)
            or not isinstance(args["job_name"], str) or not JOB_NAME.fullmatch(args["job_name"])
            or ("plan_id" in args and not identifier(args["plan_id"]))):
        raise ToolError(400, "invalid inspection request")
    symptom = args.get("symptom", "训练变慢")
    if not isinstance(symptom, str) or not symptom.strip() or len(symptom.encode()) > 512:
        raise ToolError(400, "invalid symptom")
    candidates = []
    for pid, (item, *_) in plans.items():
        if (owner not in item["users"] or item.get("workflow", {}).get("job_name") != args["job_name"]
                or args.get("plan_id", pid) != pid):
            continue
        lo, hi = bounds(item)
        if not lo < args["end_ms"] <= hi:
            continue
        if "start_ms" in args and args["start_ms"] < lo:
            continue
        span = window(item, args["end_ms"], args.get("start_ms"))
        job = item["workload"]
        if not any(s["start_ms"] <= span["end_ms"] and s["end_ms"] >= span["start_ms"]
                   for s in job["segments"]):
            continue
        candidates.append(dict(plan_id=pid, cluster_id=job["cluster_id"], job_uid=job["job_uid"],
                               run_id=job["run_id"], attempt_id=job["attempt_id"], **span))
    if not candidates:
        raise ToolError(404, "no authorized attempt with history in this window")
    if len(candidates) > 1:
        return dict(state="ambiguous", candidates=candidates[:4], total=len(candidates))
    choice = candidates[0]
    return choice["plan_id"], dict(trigger="manual", symptom=symptom, start_ms=choice["start_ms"],
                                   end_ms=choice["end_ms"])


def alert(plans, args):
    """Accept the single-event Nightingale callback or a minimal normalized envelope."""
    labels = {}
    resolved = False
    if "tags_map" in args:
        labels = args["tags_map"]
        resolved = args.get("is_recovered")
        first, fingerprint = args.get("first_trigger_time"), args.get("hash")
        if (not isinstance(labels, dict) or type(resolved) is not bool or not identifier(fingerprint)
                or type(first) is not int or first <= 0 or type(args.get("trigger_time")) is not int
                or args["trigger_time"] < first or "owner" in args or "plan_id" in args):
            raise ToolError(400, "invalid Nightingale event")
        args = dict(rule_id=args.get("rule_id"), event_id=f"{fingerprint}-{first}", trigger_time=args["trigger_time"])
    if (set(args) != {"rule_id", "event_id", "trigger_time"}
            or any(type(v) not in (int, str) or not identifier(str(v)) for v in args.values())
            or not re.fullmatch("[1-9][0-9]{8,10}", str(args["trigger_time"]))):
        raise ToolError(400, "expected rule_id, event_id, trigger_time in Unix seconds")
    end = int(args["trigger_time"]) * 1000
    matches = [(pid, item) for pid, (item, *_) in plans.items()
               if item.get("workflow", {}).get("rule_id") == str(args["rule_id"])
               and bounds(item)[0] < end <= bounds(item)[1]
               and all(labels.get(k, value) == value for k, value in {
                   "cluster_id": item["plan"]["cluster_id"], "source": item["plan"]["source"],
                   **{k: item["workload"][k] for k in ("namespace", "job_uid", "run_id", "attempt_id")
                      if "workload" in item}}.items())]
    if len(matches) != 1:
        raise ToolError(409, "expected exactly one authorized inspection route")
    pid, item = matches[0]
    if resolved:
        return item["workflow"]["automation_user"], pid, None
    return item["workflow"]["automation_user"], pid, dict(trigger="alert", event_id=str(args["event_id"]),
        rule_id=str(args["rule_id"]), symptom="夜莺告警触发", **window(item, end))
