"""Per-domain evidence accounting. The persisted ledgers are the source of truth."""
from collections import Counter, defaultdict
import json

from .registry import DOMAINS, UNKNOWN, Router
from .. import batch, evidence_pages, metric_audit

STATES = {"complete":"已执行", "partial":"部分覆盖", "unavailable":"未接入",
          "failed":"查询失败", "absent":"不适用", "unspecified":"未登记", "unknown":"归属待核实"}


def plan_counts(item, schedule):
    """Inventory is independent of capability; absent declarations cannot erase assets."""
    router = schedule.router
    counts = defaultdict(Counter)
    if "snapshot" in item:
        snap = item["snapshot"]
        pairs = ((a["labels"], snap["capabilities"][a["profile"]]) for a in snap["assets"])
    else:
        pairs = ((labels, group["metrics"]) for group in item["plan"]["groups"] for labels in group["inventory"])
    for labels, names in pairs:
        for name in names:
            domain = router.metric(name, labels)
            router.admit(domain, "metrics", switch="switch_uid" in labels)
            counts[domain.key]["expected"] += 1
    for source in item.get("log_scan", {}).get("sources", []):
        for target in source["targets"]:
            for rule in source["rules"]:
                domain = router.log(source["name"], rule["id"], source["scope"], target["uid"])
                router.admit(domain, "logs", switch=source["scope"] in ("port","switch"))
                counts[domain.key]["log_checks"] += 1
    for key, n in schedule.used.items():
        counts[key]["prom_requests"] = n
    return dict(counts)


def collect(db, task, item):
    router = Router(item)
    result = {k: dict(title=d.title, metrics=Counter(), logs=Counter(), gaps=Counter())
              for k,d in {**DOMAINS, UNKNOWN.key: UNKNOWN}.items()}
    for offset, rows in evidence_pages.metrics.pages(db, task):
        for i, row in enumerate(rows):
            entry = result[router.metric(row["metric"], row["labels"]).key]
            m = entry["metrics"]
            m["expected"] += 1
            m["observed"] += int(row["reading"] == "observed")
            m["judged"] += int(row["decision"] in metric_audit.JUDGED)
            m[row["decision"]] += 1
            if row["decision"] not in metric_audit.JUDGED and row["decision"] != "support":
                reason = row["reason"] if row["reading"] in ("observed", "not_queried") else row["reading"]
                entry["gaps"][reason] += 1
                entry.setdefault("first_metric_gap", offset+i)
            if row["decision"] in metric_audit.FINDINGS:
                entry.setdefault("first_metric_finding", offset+i)
    scopes = {s["name"]:s["scope"] for s in item.get("log_scan", {}).get("sources", [])}
    for offset, rows in evidence_pages.logs.pages(db, task):
        for i, row in enumerate(rows):
            domain = router.log(row["source"], row["rule"], scopes[row["source"]], row["target"]["uid"])
            entry = result[domain.key]
            entry["logs"]["expected"] += 1
            entry["logs"][row["decision"]] += 1
            if row.get("issue") or row.get("history_issues"):
                entry["gaps"][row.get("issue") or "history_gap"] += 1
                entry.setdefault("first_log_gap", offset+i)
            if row["decision"] in metric_audit.FINDINGS:
                entry.setdefault("first_log_finding", offset+i)
    for key, entry in result.items():
        n = entry["metrics"]["expected"] + entry["logs"]["expected"]
        gaps = entry["gaps"]
        if not n:
            state = "absent" if router.config.get(key, {}).get("absent") else "unspecified"
        elif key == UNKNOWN.key:
            state = "unknown"
        elif gaps["not_connected"] + gaps["unmapped"] + gaps["unverified_replay_mapping"] == n:
            state = "unavailable"
        elif sum(v for k,v in gaps.items() if k in ("failed","transport_error","adapter_error","deadline","rule_error")
                 or k.startswith("http_")) == n:
            state = "failed"
        else:
            state = "partial" if gaps else "complete"
        entry["state"] = state
    if result[UNKNOWN.key]["state"] == "unspecified":
        del result[UNKNOWN.key]
    return result


def save(db, task, item, audit):
    result = collect(db, task, item)
    for field in ("expected", "observed", "judged"):
        if sum(row["metrics"][field] for row in result.values()) != audit[field]:
            raise ValueError("domain metric totals inconsistent")
    logs = evidence_pages.logs.summary(db, task) or {}
    if sum(row["logs"]["expected"] for row in result.values()) != logs.get("checked", 0):
        raise ValueError("domain log totals inconsistent")
    db.execute("INSERT INTO inspection_domains VALUES (?,?)", (task, batch.encode(result)))


def load(db, task):
    row = db.execute("SELECT data FROM inspection_domains WHERE job=?", (task,)).fetchone()
    return json.loads(row[0]) if row else None


def report_rows(result):
    for entry in result.values():
        m,l = entry["metrics"], entry["logs"]
        yield (entry["title"], STATES[entry["state"]], m.get("expected",0), m.get("observed",0),
               m.get("judged",0), m.get("signal",0), m.get("candidate",0), l.get("expected",0),
               l.get("signal",0), l.get("candidate",0),
               "，".join(f"{k} × {v}" for k,v in entry["gaps"].items()) or "—")
