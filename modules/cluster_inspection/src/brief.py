"""Read-only, byte-bounded SRE handoff for both cards and historical investigations."""
from collections import Counter, defaultdict
import json

from modules.common.tool_contract import ToolError
from .domains import coverage as domain_coverage
from . import batch, evidence_pages, joint, metric_audit

LIMIT = 3800


def pick(data, *names):
    return {k: data[k] for k in names if k in data}


def gaps(store, db, task, key, normal):
    """One address per cause, not a list of every missing or unjudged series."""
    found = {}
    for offset, page in store.pages(db, task):
        for i, record in enumerate(page):
            if record["decision"] in normal:
                continue
            cause = record.get(key) or record["decision"]
            if cause not in found:
                found[cause] = offset+i
                if len(found) >= 4:
                    return found
    return found


def log_sources(db, task):
    """Count each target/rule once, even when multiple history checks failed."""
    sources = {}
    for offset, rows in evidence_pages.logs.pages(db, task):
        for i, row in enumerate(rows):
            source = sources.setdefault(row["source"], dict(source=row["source"], checked=0,
                                        decisions=Counter(), gaps=Counter(), positions={}))
            source["checked"] += 1
            source["decisions"][row["decision"]] += 1
            cause = row.get("issue") or ("history_gap" if row.get("history_issues") else None)
            if cause:
                source["gaps"][cause] += 1
                source["positions"].setdefault(cause, offset+i)
    return sorted(sources.values(), key=lambda r: (-sum(r["gaps"].values()), r["source"]))


def scope_and_coverage(db, task, item, row):
    fleet = json.loads(row["summary"])
    job = item.get("workload")
    audit = evidence_pages.metrics.summary(db, task)
    logs = evidence_pages.logs.summary(db, task)
    scan = db.execute("SELECT summary FROM inspection_alerts WHERE job=?", (task,)).fetchone()
    alerts = json.loads(scan[0]) if scan else {}
    info = joint.summary(db, task)
    result = dict(task_id=task, state=row["state"], plan_id=row["plan"],
                  **pick(fleet, "cluster_id", "source", "start_ms", "end_ms", "mapping_revision"),
                  processed_batches=row["finished"], planned_batches=row["total"],
                  batch_coverage=fleet["coverage"], impact="unconfirmed",
                  report_path=f"/api/n9e/sre-inspections/{task}/report")
    if job:
        result["job"] = {**pick(job, "job_uid", "run_id", "attempt_id"),
                         **pick(fleet.get("workload", {}), "gaps", "incomplete_segments", "member_signal_nodes")}
    if job and job.get("job_uid")=="sim-training" and job.get("source")=="synthetic":
        coverage = joint.Membership(item).allocation.die_coverage()
        if coverage:
            result["device_scope"] = coverage
    if row["diagnosis"]:
        diagnosis = json.loads(row["diagnosis"]) or {}
        result.update(pick(diagnosis, "stop"))
    if row["first_gap"]:
        result["first_gap_ref"] = row["first_gap"]
    if item.get("nightingale"):
        result["datasource_ids"] = item["nightingale"]
    if "snapshot" in item:
        result["inventory_revision"] = item["snapshot"]["revision"]
    result["metrics"] = metrics = pick(audit or {}, "scope", "expected", "observed", "judged", "outcomes",
                                        "readings", "alerts", "finding_nodes")
    if not audit:
        metrics["scope"] = "ledger_unavailable"
    elif audit["judged"] + audit["outcomes"].get("support", 0) < audit["expected"]:
        metrics["gap_positions"] = gaps(evidence_pages.metrics, db, task, "reason", metric_audit.JUDGED | {"support"})
    result["logs"] = pick(logs, "coverage", "checked", "decisions", "gaps", "alerts") if logs else {
        "coverage": "unavailable" if "log_scan" in item else "not_configured"}
    if "nightingale" in item and "es" not in item["nightingale"]:
        result["logs"]["coverage"] = "not_connected" if logs else "not_configured"
    if logs and logs["coverage"] != "complete":
        missing = {r["source"]: sum(r["gaps"].values()) for r in log_sources(db, task) if r["gaps"]}
        result["logs"]["source_gaps"] = dict(list(missing.items())[:8])
        result["logs"]["affected_sources"] = len(missing)
        result["logs"]["sources_ref"] = "log-sources"
    result["alerts"] = pick(alerts, "coverage", "count", "states", "rules_unknown") if alerts else {
        "coverage": "unavailable" if "alert_scan" in item else "not_configured"}
    result["joint"] = pick(info, "groups", "relations", "gaps", "multi_source", "cross_check_groups") if info else {
        "coverage": "unavailable"}
    result["shared"] = {**pick(fleet, "shared_events", "attachment_only_events", "unmapped_network_marks", "domain_example"),
                        **pick(fleet.get("policy", {}), "shared_storage_windows", "backend_example")}
    if "baseline" in fleet:
        result["baseline"] = pick(fleet["baseline"], "counts", "candidate_nodes", "issues")
    if "code_observations" in fleet:
        result["code_observations"] = fleet["code_observations"]
    if fleet.get("omitted_marks"):
        result["omitted_marks"] = fleet["omitted_marks"]
    if "log_evidence" in fleet:
        result["event_context"] = pick(fleet["log_evidence"], "groups", "origin_conflicts",
                                       "unresolved_citations", "conflicting_records", "example_ref")
    if not info and not audit:
        result["direct_examples"] = fleet.get("examples", [])[:2]
    if fleet.get("entities"):
        result["planned_entities"] = fleet["entities"]
    domains = domain_coverage.load(db, task)
    if domains:
        result["domain_states"] = {k:v["state"] for k,v in domains.items()}
    return result, info


def objects(groups):
    """Keep alert-only, non-node and different-attempt evidence independently addressable."""
    indexed = defaultdict(lambda: defaultdict(list))
    links = {}
    for position, group in groups:
        key = group["entity_type"], group["entity"], group["relation"]
        for entry in group["evidence"]:
            indexed[key][entry["ref"]].append((entry, group["relation"]))
        if key not in links or group.get("cross_check"):
            links[key] = position

    def order(key):
        channels = indexed[key]
        direct = any(e["decision"] == "signal" for values in channels.values() for e, _ in values)
        active = any(e["decision"] == "active" for e, _ in channels.get("alerts", []))
        return (not direct, not active, key[2] in ("other", "unknown"), -len(channels), key)

    return [(key, indexed[key], links[key]) for key in sorted(indexed, key=order)]


def render(db, task, item, row, position=None):
    if position is not None and (type(position) is not int or position < 0):
        raise ToolError(400, "invalid finding position")
    if row["state"] != "completed" or not row["summary"]:
        return dict(task_id=task, state=row["state"], processed_batches=row["finished"], planned_batches=row["total"])
    if position is None:
        result, info = scope_and_coverage(db, task, item, row)
    else:
        info = joint.summary(db, task)
        result = dict(task_id=task, state="completed", position=position)
    if info:
        entries = objects(joint.stored_groups(db, task))
    else:
        # Older fixed plans may have a final ledger but no persisted joint index.
        # Reconstruct only from this task, without querying the current cluster.
        audit = metric_audit.summary(db, task)
        entries = []
        if audit:
            _, groups = joint.combine(db, task, item, json.loads(row["summary"]), audit, enrich=False)
            entries = objects((None, group) for group in groups)
    if position is not None and position >= len(entries):
        raise ToolError(404, "finding position unavailable")
    result["object_relations"] = len(entries)
    result["distinct_entities"] = dict(Counter(kind for kind, _ in sorted({k[:2] for k, _, _ in entries})))
    result["findings"] = []
    # A summary may fit but still omit every object. Always expose a drilldown
    # position and the existence of unreviewed sources, even in that case.
    # Keep the three source statuses and denominators even with many gap categories.
    for key in ("event_context", "direct_examples", "baseline", "code_observations"):
        if len(batch.encode(result)) <= LIMIT-480:
            break
        if key in result:
            result.setdefault("details_in_summary", []).append(key)
            del result[key]
    if len(batch.encode(result)) > LIMIT-100:
        for name in ("logs", "metrics", "joint"):
            if name in result:
                for key in ("gap_positions", "gaps", "readings", "source_gaps"):
                    if key in result[name]:
                        result[name][key] = "see_full_report"
        result["partial_output"] = True
    for i in range(position or 0, len(entries)):
        (kind, uid, relation), sources, link = entries[i]
        record = {kind: uid, "relation": relation}
        if link is not None:
            record["joint_position"] = link
        record.update(joint.samples(db, task, item.get("workload"), uid if kind == "node_uid" else None,
                                    sources, detailed=position is not None))
        result["findings"].append(record)
        if len(batch.encode(result)) > LIMIT-40:
            result["findings"].pop()
            if position is not None and not result["findings"]:
                result["findings"].append({kind: uid, "relation": relation,
                                           "details_in_report": True, **pick(record, "joint_position")})
                i += 1
            if i < len(entries):
                result["next_position"] = i
            break
    if len(batch.encode(result)) > LIMIT:
        # Avoid a generic 413 for an unusually long combination of gap/revision fields.
        result = {**pick(result, "task_id", "state", "plan_id", "cluster_id", "source", "start_ms",
                         "end_ms", "batch_coverage", "report_path", "impact", "object_relations",
                         "distinct_entities", "findings", "domain_states", "device_scope"),
                  "partial_output": True, "details_in_report": True,
                  "metrics": pick(result["metrics"], "scope", "expected", "observed", "judged", "outcomes"),
                  "logs": pick(result["logs"], "coverage", "checked", "decisions"),
                  "alerts": pick(result["alerts"], "coverage", "count", "states")}
        if entries:
            result.update(findings=[], next_position=0)
    return result
