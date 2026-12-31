"""One outcome per inventory pair, independent of alert delivery and retrieval success."""
from collections import Counter, defaultdict
from itertools import chain
import json

from .evidence_pages import CHUNK, metrics as _pages
from . import batch, catalog_checks, inventory, policy, rules

FINDINGS = {"signal", "candidate"}
JUDGED = FINDINGS | {"normal_samples"}
READING = {"observed":"有读数", "missing":"缺测", "failed":"查询失败", "not_queried":"未查询",
           "truncated":"截断", "unknown":"来源未决", "no_event_series":"无事件序列",
           "not_connected":"未接入", "unplanned":"计划外", "unmapped":"未映射"}
DECISION = {"signal":"直接信号", "candidate":"候选", "normal_samples":"样本未命中",
            "unknown":"未决", "no_rule":"无规则", "not_evaluated":"未判定",
            "support":"辅助项", "unconfigured":"缺判据参数"}
MATCH = {"matched":"已匹配", "unmatched":"已查范围未匹配", "unknown":"告警未知", "na":"—"}


class AlertIndex:
    """Only registered rule semantics, full object identity and overlapping time count."""
    def __init__(self, plan, scan):
        self.rules = plan.get("policy", {}).get("alert_rules", {})
        self.complete = bool(scan and scan["summary"]["coverage"] == "complete")
        self.events = defaultdict(list)
        for pos, event in enumerate(scan["events"] if scan else []):
            tags = event["labels"]
            for primary in ("node_uid", "switch_uid"):
                self.events[event["source"], event["rule_id"], primary, tags.get(primary)].append((pos, event))

    def match(self, name, labels, start, end, *, discrete=False):
        bindings = self.rules.get(name)
        if not bindings or not self.complete:
            return {"alert": "unknown", "alert_reason": "no_mapping" if not bindings else "incomplete_scan"}
        if not {"node_uid","switch_uid"}.intersection(labels):
            return {"alert":"unknown","alert_reason":"missing_device_identity"}
        uncertain = False
        for binding in bindings:
            source, rule = binding["source"], binding["rule_id"]
            primary = "node_uid" if "node_uid" in labels else "switch_uid"
            buckets = (self.events.get((source, rule, primary, key), ()) for key in (labels[primary], None))
            for pos, event in chain.from_iterable(buckets):
                if event["start_ms"] > end or (event["recover_ms"] is not None and event["recover_ms"] < start):
                    continue
                tags = event["labels"]
                if any(k in tags and tags[k] != v for k, v in labels.items()):
                    continue
                if (not labels.keys() <= tags.keys() or event["status"] == "conflict"
                        or event.get("relation") == "different_job"
                        or (event["status"] == "observed" and event["last_ms"] < start)):
                    uncertain = True
                    continue
                if discrete:
                    # Only the first and last log instants are retained. An
                    # alert entirely between them is not proof of a match.
                    until = event["recover_ms"]
                    if until is None and event["status"] != "active":
                        until = event["last_ms"]
                    if not any(event["start_ms"] <= t and (until is None or t <= until)
                               for t in (start, end)):
                        uncertain = True
                        continue
                return {"alert":"matched", "alert_position":pos}
        if uncertain:
            return {"alert":"unknown", "alert_reason":"ambiguous_event"}
        return {"alert":"unmatched"}


def decide(plan, entry, row, comparison):
    name, reading = entry["metric"], row["status"]
    rule, test = row.get("rule", {}), row.get("threshold", {})
    ev = rule.get("evidence", {})
    if reading != "observed":
        return "not_evaluated", entry["reason"] or reading, None, None
    if entry["query_status"] != "complete":
        return "unknown", entry["reason"] or "unverified_query", None, None
    if rule.get("status") == "signal":
        end = ev["last_signal_ms"]
        # An increase is measured over (a,b]. A state is measured at b.
        start = ev["interval_start_ms"] + 1 if "interval_start_ms" in ev else end
        return "signal", rule["reason"], start, end
    last = row["last_sample_ms"]
    gap = plan.get("max_gap_ms")
    if gap and (plan["end_ms"] - last > gap or ev.get("largest_gap_ms", 0) > gap):
        return "unknown", "stale_or_discontinuous", None, None
    vendor = row.get("faultdiag", {})
    if vendor.get("status") == "candidate":
        return "candidate", vendor["reason"], vendor["start_ms"], vendor["end_ms"]
    if comparison and comparison["status"] == "dual":
        return "candidate", "dual", comparison["start_ms"], comparison["end_ms"]
    if test.get("status") == "candidate":
        if comparison and comparison["reason"] in ("load_unverified", "binding_outside_window"):
            return "unknown", comparison["reason"], None, None
        return "candidate", "threshold", test["first_ms"], test["last_ms"]
    if comparison and "reference_samples" in row and row.get("review",{}).get("status")=="candidate":
        hit = row["review"]
        return "candidate", hit["reason"], hit["start_ms"], hit["end_ms"]
    if comparison and comparison["status"] != "no_persistent_shift":
        return "unknown", comparison["reason"], None, None
    if test.get("status") == "unknown":
        return "unknown", test["reason"], None, None
    if rule.get("status") == "unknown":
        return "unknown", rule["reason"], None, None
    if vendor.get("status") == "unknown":
        return "unknown", vendor["reason"], None, None
    if comparison or test or vendor or name in rules.ERRORS | rules.HEALTH:
        return "normal_samples", "no_rule_hit", None, None
    review = row.get("review")
    if review:
        state = {"candidate":"candidate", "unknown":"unknown", "not_met":"normal_samples", "support":"support"}[review["status"]]
        return state, review["reason"], review.get("start_ms"), review.get("end_ms")
    if name in batch.CODE_FIELDS:
        return "support", "code_reference" if row.get("has_code") else "zero_code_only", None, None
    if name in rules.DENOMINATORS:
        if ev.get("delta") == 0:
            return "unknown", "denominator_not_advancing", None, None
        return "support", "denominator", None, None
    if name in plan.get("baseline", {}).get("minimum_change", {}):
        return "support", "reference_or_unselected", None, None
    if name in policy.GAUGES | policy.RATIO | policy.DELTAS | policy.HOST_DELTAS | policy.COUNTS:
        return "unknown", "missing_gap_or_required_context", None, None
    return "no_rule", "no_decision_rule", None, None


def _baseline(db, task):
    comparisons = {}
    for (data,) in db.execute("SELECT data FROM inspection_details WHERE job=? AND ref GLOB 'baseline-*'", (task,)):
        record = json.loads(data)
        e = record["evidence"][0]
        identity = e["labels"] if "labels" in e else dict(node_uid=e["node_uid"],vdie_id=e["vdie_id"])
        key = tuple(sorted((k,v) for k,v in identity.items() if k!="cluster_id"))
        ticks = e.get("ticks")
        comparisons[key,e["metric"]] = dict(
            direction=e.get("direction"), ref=record["ref"], status=record["status"], reason=e.get("reason", record["status"]),
            start_ms=(ticks[-3] if ticks else e["end_ms"]-2*e["period_ms"]), end_ms=(ticks[-1] if ticks else e["end_ms"]), revision=e["revision"])
    return comparisons


def decisions(db, task, item, scan):
    plan = item["plan"]
    remaining = inventory.expected(item["snapshot"], plan) if "snapshot" in item else None
    index = AlertIndex(plan, scan)
    comparisons = _baseline(db, task)
    version = plan.get("policy", {}).get("revision")
    for ref, blob in db.execute("""SELECT ref,data FROM inspection_details
                                 WHERE job=? AND ref GLOB 'prom-*' ORDER BY ref""", (task,)):
        position = 0
        for entry in json.loads(blob)["metrics"]:
            name = entry["metric"]
            for row in entry["resources"]:
                labels = row["labels"]
                if remaining is not None:
                    inventory.remove_planned(remaining, labels, [name])
                key = tuple(sorted((k,v) for k,v in labels.items() if k!="cluster_id"))
                comparison = comparisons.pop((key,name), None)
                state, reason, start, end = decide(plan, entry, row, comparison)
                reading = {"unmapped_metric":"unmapped", "not_connected":"not_connected"}.get(entry["reason"], row["status"])
                result = dict(metric=name, labels=labels, reading=reading, decision=state, reason=reason,
                              batch_ref=ref, batch_position=position, alert="na", policy_revision=version)
                position += 1
                if name in batch.CODE_FIELDS and "last_code" in row:
                    result.update(last_code=row["last_code"], has_code=row.get("has_code"))
                if "rail_samples" in row:
                    result["rail_samples"] = row["rail_samples"]
                if "review" in row:
                    result["review"] = row["review"]
                if "faultdiag" in row:
                    result["faultdiag"] = row["faultdiag"]
                if comparison:
                    result.update(baseline_ref=comparison["ref"], baseline_revision=comparison["revision"])
                if state in FINDINGS:
                    result.update(start_ms=start, end_ms=end, **index.match(name, labels, start, end))
                    if reason in ("fd_low_frequency", "fd_low_frequency_hot"):
                        fd = row["faultdiag"]
                        result.update(value=fd["min_mhz"], basis="min_MHz", op="lt", limit=fd["limit_mhz"])
                    elif reason == "dual":
                        result.update(baseline_direction=comparison["direction"],value=(row.get("reference_samples") or row.get("baseline_samples"))[-1], basis="baseline")
                    elif row.get("review",{}).get("status") == "candidate":
                        result.update(value=row["review"]["value"], basis=row["review"]["basis"])
                        if name in (catalog_checks.LAST_STEP, catalog_checks.STEP_DURATION) and "reference_limit" in row["review"]:
                            result.update(limit=row["review"]["reference_limit"],op="gt")
                    elif state == "candidate":
                        threshold = row["threshold"]
                        result.update(value=threshold["value"], basis=threshold.get("basis", "value"),
                                      limit=threshold["limit"], op=threshold["op"])
                    elif name in rules.HEALTH:
                        result.update(value=0, basis="health")
                    else:
                        result.update(value=row["rule"]["evidence"]["interval_delta"], basis="delta")
                yield result
    if comparisons:
        raise ValueError("orphan baseline evidence")
    for key, names in (remaining or {}).items():
        for name in sorted(names):
            reading = "not_connected" if inventory.disconnected(name) else "unplanned"
            yield dict(metric=name, labels=dict(key, cluster_id=plan["cluster_id"]), reading=reading,
                       decision="not_evaluated", reason=reading, alert="na", policy_revision=version)


def save(db, task, item, summary):
    scan = None
    if "alert_scan" in item:
        row = db.execute("SELECT summary,events FROM inspection_alerts WHERE job=?", (task,)).fetchone()
        if row:
            scan = dict(summary=json.loads(row[0]), events=json.loads(row[1]))
    states, reads, matches = Counter(), Counter(), Counter()
    nodes = set()
    page, examples = [], {}
    count = 0
    for row in decisions(db, task, item, scan):
        reads[row["reading"]] += 1
        states[row["decision"]] += 1
        if row["decision"] in FINDINGS:
            matches[row["alert"]] += 1
            if "node_uid" in row["labels"]:
                nodes.add(row["labels"]["node_uid"])
            examples.setdefault(row["alert"], count)
        page.append(row)
        count += 1
        if len(page) == CHUNK:
            _pages.save_page(db, task, count-CHUNK, page)
            page = []
    if page:
        _pages.save_page(db, task, count-len(page), page)
    planned = sum(summary["target_metric_pairs"].values())
    expected = summary.get("inventory", {}).get("expected_pairs", planned)
    if count != expected or reads["observed"] != summary["target_metric_pairs"].get("observed", 0):
        raise ValueError("inconsistent metric assessment denominator")
    audit = dict(scope="inventory" if "snapshot" in item else "plan", expected=count, observed=reads["observed"],
                 judged=sum(states[k] for k in JUDGED), outcomes=dict(states), readings=dict(reads),
                 alerts=dict(matches), finding_nodes=len(nodes), examples=examples, ref="metric-checks", engine="v7")
    _pages.save_summary(db, task, audit)
    return audit


summary = _pages.summary
evidence = _pages.evidence


def sections(db, task, info, utc):
    grouped, findings = Counter(), []
    reads, states, matches = Counter(), Counter(), Counter()
    checked = 0
    for offset, page in _pages.pages(db, task):
        if offset != checked:
            raise ValueError("missing assessment page")
        for row in page:
            state = row["decision"]
            reads[row["reading"]] += 1
            states[state] += 1
            grouped[row["metric"], READING[row["reading"]], DECISION[state], row["reason"]] += 1
            if state in FINDINGS:
                matches[row["alert"]] += 1
                obj = " / ".join(f"{k}={v}" for k,v in row["labels"].items() if k!="cluster_id")
                alert = MATCH[row["alert"]]
                if "alert_position" in row:
                    alert += f' #{row["alert_position"]}'
                condition = f'{row["op"]} {row["limit"]:g}' if "limit" in row else row["reason"]
                findings.append((checked, obj, row["metric"], DECISION[state], row["basis"], f'{row["value"]:g}',
                                 condition, utc(row["start_ms"]), utc(row["end_ms"]), alert,
                                 row.get("alert_reason", "—"), row["batch_ref"], row["batch_position"],
                                 row.get("baseline_ref", "—")))
            checked += 1
    if (checked != info["expected"] or dict(reads) != info["readings"] or dict(states) != info["outcomes"]
            or dict(matches) != info["alerts"] or sum(states[k] for k in JUDGED) != info["judged"]):
        raise ValueError("inconsistent assessment detail count")
    return dict(metric_findings=findings, metric_counts=[(*k,v) for k,v in sorted(grouped.items())])
