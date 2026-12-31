"""Scoped log pattern and rate checks. Only bounded aggregates and document references leave ES."""
from collections import Counter, defaultdict
import json
import math
from statistics import median
import time

from .domains.planner import Router, log_parts, log_rules
from .evidence_pages import logs as _pages
from . import alerts, baseline, batch, metric_audit, site_mapping

COHORT = ("role", "stage", "load", "sampling")
FIELDS = ("cluster_id", "source", "namespace", "job_uid", "attempt_id", "pod_uid", "node_uid",
          "switch_uid", "port", "@timestamp", "kind", "origin_id", "message", "template", "code", "component",
          "code_family", "product_version", "expected", "action", "log_source", *COHORT)
SCOPE = {"node": "node_uid", "pod": "node_uid", "switch": "switch_uid", "port":"switch_uid"}
EXTRA = {"pod":"pod_uid", "port":"port"}
CHUNK = 32
ORIGINS = 128
MAX_CHECKS = 50000


def token(value):
    return isinstance(value, str) and batch.ID.fullmatch(value)


def chunk_size(src):
    # Bound target × rule buckets when a rule set expands beyond eight rules.
    return min(CHUNK, CHUNK*8//len(src["rules"]))


def validate(item):
    cfg = item["log_scan"]
    if (not isinstance(cfg, dict) or set(cfg) != {"revision", "sources"} or not token(cfg["revision"])
            or not isinstance(cfg["sources"], list) or not 1 <= len(cfg["sources"]) <= 32
            or "snapshot" not in item):
        raise ValueError("log scan requires a revision, sources and independent inventory")
    registered = {alerts.scope_key(s) for s in item.get("alert_scan", {}).get("sources", [])}
    assets = item["snapshot"]["assets"]
    parents = {k: {a["labels"][k] for a in assets if k in a["labels"]} for k in set(SCOPE.values())}
    ports = {(a["labels"]["switch_uid"],a["labels"]["port"]) for a in assets if "port" in a["labels"] and "switch_uid" in a["labels"]}
    pods = {(m["node_uid"], m["pod_uid"]) for s in item.get("workload", {}).get("segments", [])
            for m in s["members"]}
    sources, rule_ids = set(), set()
    checks = requests = 0
    duration = item["plan"]["end_ms"] - item["plan"]["start_ms"] + 1
    for src in cfg["sources"]:
        if (not isinstance(src, dict) or set(src)-{"fields", "keyword_suffix", "history_offsets_ms"} !=
                {"name", "index", "scope", "targets", "rules", "verified"}
                or not token(src["name"]) or src["name"] in sources or src["scope"] not in SCOPE
                or type(src["verified"]) is not bool or src.get("keyword_suffix", "") not in ("", ".keyword")
                or (src["index"] is not None and not site_mapping.matches(site_mapping.INDEX, src["index"]))):
            raise ValueError("invalid or duplicate log source")
        if src["name"].lower() in {"bmc", "ibmc", "bmc.sel", "bmc.current"}:
            raise ValueError("management controller logs are outside inspection scope")
        sources.add(src["name"])
        aliases = src.get("fields", {})
        if (not isinstance(aliases, dict) or not set(aliases) <= set(FIELDS)
                or not all(site_mapping.matches(site_mapping.FIELD, v) for v in aliases.values())
                or len({aliases.get(k, k) for k in FIELDS}) != len(FIELDS)):
            raise ValueError("invalid or conflicting log field aliases")
        if (not isinstance(src["targets"], list) or not src["targets"] or not isinstance(src["rules"], list)
                or not 1 <= len(src["rules"]) <= 32):
            raise ValueError("missing log targets or checks")
        seen = set()
        for target in src["targets"]:
            required = {"uid", *COHORT} | ({EXTRA[src["scope"]]} if src["scope"] in EXTRA else set())
            if (not isinstance(target, dict) or set(target) != required or not all(map(token, target.values()))
                    or target["uid"] not in parents[SCOPE[src["scope"]]]
                    or (src["scope"] == "port" and (target["uid"], target["port"]) not in ports)
                    or (src["scope"] == "pod" and (target["uid"], target["pod_uid"]) not in pods)):
                raise ValueError("log target outside inventory or workload")
            key = target["uid"], target.get("pod_uid"), target.get("port")
            if key in seen:
                raise ValueError("duplicate log target")
            seen.add(key)
        offsets = src.get("history_offsets_ms", [])
        span = min(duration,item["workflow"]["window_seconds"]*1000+1) if "workflow" in item else duration
        if (not isinstance(offsets, list) or len(offsets)>12
                or any(type(v) is not int or v < span or v > 90*86400000 for v in offsets)
                or any(b-a < span for a,b in zip(offsets, offsets[1:]))):
            raise ValueError("invalid or overlapping history windows")
        for rule in src["rules"]:
            if (not isinstance(rule, dict) or set(rule)-{"alerts", "rate"} != {"id", "mode", "match"}
                    or not token(rule["id"]) or rule["id"] in rule_ids
                    or rule["mode"] not in ("signal", "recovery", "frequency")):
                raise ValueError("invalid log rule")
            rule_ids.add(rule["id"])
            m = rule["match"]
            if (not isinstance(m, dict) or not set(m) <= {"message", "template", "code", "code_family",
                                                         "product_version", "component", "action"}
                    or len(set(m) & {"message", "template", "code"}) != 1
                    or not all(token(v) for k,v in m.items() if k != "message")
                    or ("message" in m and (not isinstance(m["message"], str) or not m["message"].strip()
                                            or len(m["message"].encode()) > 160))
                    or ("code" in m and not {"code_family","component","product_version"} <= set(m))
                    or (rule["mode"] == "recovery" and "action" not in m)):
                raise ValueError("invalid log match or incomplete code identity")
            if (m.get("component", "").lower() in {"bmc", "ibmc"}
                    or m.get("code_family", "").lower().startswith(("bmc.", "ibmc."))):
                raise ValueError("management controller rules are outside inspection scope")
            if ("rate" in rule) != (rule["mode"] == "frequency"):
                raise ValueError("frequency rules require a rate policy")
            if "rate" in rule:
                r = rule["rate"]
                if (not isinstance(r, dict) or set(r)-{"min_requests"} != {"unit","min_count","factor","min_delta","min_peers","min_history"}
                        or r["unit"] not in ("per_minute", "per_request")
                        or any(type(r[k]) is not int or r[k] < 1 for k in ("min_count","min_peers","min_history"))
                        or any(type(r[k]) not in (float,int) or not 0 < r[k] < 1e12 for k in ("factor","min_delta"))
                        or ("min_requests" in r and (r["unit"] != "per_request"
                            or type(r["min_requests"]) is not int or r["min_requests"] < 1))
                        or r["factor"] <= 1 or r["min_history"] > 12):
                    raise ValueError("invalid log rate policy")
            bindings = rule.get("alerts", [])
            if (not isinstance(bindings, list) or len(bindings) > 32 or any(
                    not isinstance(b,dict) or set(b) != {"source","rule_id"} or not token(b["source"])
                    or b["source"] not in registered or type(b["rule_id"]) is not int or b["rule_id"] <= 0
                    for b in bindings)):
                raise ValueError("unregistered log alert mapping")
        checks += len(src["targets"])*len(src["rules"])
        if src["index"] is not None:
            requests += math.ceil(len(src["targets"])/chunk_size(src))*(1+len(offsets))
    if checks > MAX_CHECKS:
        raise ValueError("log scan exceeds authorized check limit")
    router = Router(item)
    if router.no_es or router.config:
        requests = 0
        used = Counter()
        for step in range(1 + max(len(s.get("history_offsets_ms", [])) for s in cfg["sources"])):
            for src in cfg["sources"]:
                if step > len(src.get("history_offsets_ms", [])):
                    continue
                for first in range(0, len(src["targets"]), chunk_size(src)):
                    part = list(enumerate(src["targets"][first:first+chunk_size(src)]))
                    for selected in log_parts(router, src, part):
                        rules, _, owners = log_rules(router, src, selected[0][1]["uid"], used)
                        if src["index"] is not None and rules:
                            used.update(owners)
                            requests += 1
    return dict(log_targets_rules=checks, log_queries=requests)


def query(src, targets, item, namespace, start, end):
    """Typed fields and fixed query operators only. No raw log line is requested."""
    fields = src.get("fields", {})
    def field(k):
        return fields.get(k,k)
    def keyword(k):
        return field(k)+src.get("keyword_suffix", "")
    def term(k,v):
        return {"term": {keyword(k): v}}
    def window(lo,hi):
        return {"range":{field("@timestamp"):dict(gte=lo,lte=hi,format="epoch_millis")}}
    uid = SCOPE[src["scope"]]
    plan = item["plan"]
    filters = [term(k,plan[k]) for k in ("source","cluster_id")]
    filters.extend([term("log_source",src["name"]), window(start,end),
                    {"terms": {keyword(uid): sorted({t["uid"] for t in targets})}}])
    if src["scope"] == "pod":
        filters += [term("namespace",namespace)] + [term(k,item["workload"][k]) for k in ("job_uid","attempt_id")]
    else:
        filters.append({"bool":{"minimum_should_match":1,"should":[term("namespace",namespace),
            {"bool":{"must_not":{"exists":{"field":field("namespace")}}}}]}})
    keyed = {}
    for i,t in enumerate(targets):
        f = [term(uid,t["uid"])] + [term(k,t[k]) for k in COHORT]
        if src["scope"] in EXTRA:
            extra = EXTRA[src["scope"]]
            f.append(term(extra,t[extra]))
        keyed[str(i)] = {"bool":{"filter":f}}
    bounds = [start+(end-start+1)*i//3 for i in range(4)]
    sub = {"requests":{"filter":term("kind","request")}}
    for i in range(3):
        sub[f"heartbeat{i}"] = {"filter":{"bool":{"filter":[term("kind","heartbeat"),
                                                            window(bounds[i],bounds[i+1]-1)]}}}
    for i,r in enumerate(src["rules"]):
        f = [term("kind","log")]
        for k,v in r["match"].items():
            f.append({"match_phrase":{field(k):v}} if k == "message" else term(k,v))
        if r["mode"] != "recovery":
            f.append({"bool":{"must_not":{"terms":{keyword("action"):["up","recovery","recovered","cleared","resolved"]}}}})
        # A planned restart or maintenance action must have an explicit marker.
        sub[f"r{i}"] = {"filter":{"bool":{"filter":f}}, "aggs":{
            "planned":{"filter":{"term":{field("expected"):True}}},
            "actual":{"filter":{"term":{field("expected"):False}}, "aggs":{
                "origins":{"terms":{"field":keyword("origin_id"),"size":ORIGINS,"shard_size":ORIGINS}},
                "sample":{"top_hits":{"size":1,"_source":False,"sort":[{field("@timestamp"):"asc"}]}},
                "first":{"min":{"field":field("@timestamp")}},
                "last":{"max":{"field":field("@timestamp")}}}}}}
    return {"size":0, "query":{"bool":{"filter":filters}}, "aggs":{
        "targets":{"filters":{"filters":keyed},"aggs":sub}}}


def number(v):
    if type(v) is not int or v < 0:
        raise ValueError("invalid count")
    return v


def parse(bucket, source, rule, index, lo, hi):
    if not number(bucket["doc_count"]):
        return dict(issue="no_delivery")
    if any(not number(bucket[f"heartbeat{i}"]["doc_count"]) for i in range(3)):
        return dict(issue="stream_gap")
    if not source["verified"]:
        return dict(issue="unverified_source")
    row = bucket[f"r{index}"]
    actual = row["actual"]
    n = number(actual["doc_count"])
    planned = number(row["planned"]["doc_count"])
    if number(row["doc_count"]) != n+planned:
        return dict(issue="unknown_maintenance")
    agg = actual["origins"]
    ids = agg["buckets"]
    if (number(agg["sum_other_doc_count"]) or number(agg["doc_count_error_upper_bound"])
            or len(ids)>ORIGINS):
        return dict(issue="truncated")
    origins = {v["key"] for v in ids if token(v["key"]) and number(v["doc_count"])}
    if len(origins)!=len(ids) or sum(v["doc_count"] for v in ids)!=n:
        return dict(issue="unresolved_origin")
    count = len(ids)
    info = dict(count=count, forwarded=n-count, excluded=planned)
    if count:
        hit = actual["sample"]["hits"]["hits"][0]
        first, last = (actual[k]["value"] for k in ("first","last"))
        if (hit["_index"] != source["index"] or not token(hit["_id"])
                or not lo <= first <= last <= hi or int(first)!=first or int(last)!=last):
            return dict(issue="invalid_reference")
        info.update(document=hit["_id"], start_ms=int(first),end_ms=int(last))
    if "rate" in rule:
        if rule["rate"]["unit"] == "per_request":
            denominator = number(bucket["requests"]["doc_count"])
            if not denominator:
                return dict(info,issue="missing_denominator")
            info["requests"] = denominator
            if denominator < rule["rate"].get("min_requests", 1):
                return dict(info, issue="insufficient_requests")
        else:
            denominator = (hi-lo+1)/60000
        info["rate"] = count/denominator
    return info


def _read(src, targets, item, namespace, start, end, fetch, deadline):
    path = f'/{src["index"]}/_search?allow_partial_search_results=false'
    body, status, reason = batch.request(fetch, "es", path, query(src, targets, item, namespace, start, end), deadline)
    if body is None:
        return {}, reason or status
    try:
        shards = body["_shards"]
        buckets = body["aggregations"]["targets"]["buckets"]
        if ("error" in body or body.get("timed_out") is not False or body.get("terminated_early")
                or body.get("warnings") or number(shards["total"]) < 1 or number(shards["failed"])
                or number(shards["successful"]) != shards["total"]
                or set(buckets) != {str(i) for i in range(len(targets))}):
            return {}, "incomplete_search"
        return buckets, None
    except (KeyError, TypeError, ValueError):
        return {}, "invalid_response"


def bound_pods(job, start, end):
    # A partial slice of a Pod lifetime cannot stand in for a full incident rate.
    if not job:
        return set()
    duration = Counter()
    for segment in job["segments"]:
        overlap = min(end, segment["end_ms"]) - max(start, segment["start_ms"]) + 1
        if overlap > 0:
            for key in {(m["node_uid"], m["pod_uid"]) for m in segment["members"]}:
                duration[key] += overlap
    return {key for key,v in duration.items() if v == end-start+1}


def collect(item, namespace, fetch, deadline, allowance, *, registered_job=None):
    sources = item["log_scan"]["sources"]
    plan = item["plan"]
    data = defaultdict(dict)
    bindings = {}
    router, used = Router(item), Counter()
    # Complete the current window across sources before using spare queries for history.
    for step in range(1 + max(len(src.get("history_offsets_ms", [])) for src in sources)):
        for src in sources:
            offsets = [0, *src.get("history_offsets_ms", [])]
            if step >= len(offsets):
                continue
            lo, hi = plan["start_ms"]-offsets[step], plan["end_ms"]-offsets[step]
            if src["scope"] == "pod":
                if (lo, hi) not in bindings:
                    bindings[lo, hi] = bound_pods(registered_job or item.get("workload"), lo, hi)
                eligible = bindings[lo, hi]
            for first in range(0, len(src["targets"]), chunk_size(src)):
                targets = src["targets"][first:first+chunk_size(src)]
                selected = [(i,t) for i,t in enumerate(targets) if src["scope"] != "pod"
                            or (t["uid"],t["pod_uid"]) in eligible]
                for i,t in enumerate(targets):
                    if src["scope"]=="pod" and (t["uid"],t["pod_uid"]) not in eligible:
                        for rule in src["rules"]:
                            data[rule["id"],first+i][step] = dict(issue="binding_gap")
                for selected in log_parts(router, src, selected) if selected else ():
                    accepted, skipped, owners = log_rules(router, src, selected[0][1]["uid"], used)
                    for rid, reason in skipped.items():
                        for i, _ in selected:
                            data[rid, first+i][step] = dict(issue=reason)
                    if not accepted:
                        continue
                    if src["index"] is None:
                        error = "not_connected"
                    elif step and offsets[step]-offsets[step-1] < hi-lo+1:
                        error = "overlapping_history"
                    elif hi-lo < 2 or lo <= 0:
                        error = "invalid_window"
                    elif allowance <= 0:
                        error = "request_limit"
                    elif time.monotonic() >= deadline:
                        error = "budget_exhausted"
                    else:
                        allowance -= 1
                        used.update(owners)
                        until = min(deadline, time.monotonic()+min(map(router.timeout, owners)))
                        buckets, error = _read(dict(src, rules=accepted), [t for _,t in selected], item, namespace, lo, hi, fetch, until)
                    for pos,(i,target) in enumerate(selected):
                        for j,rule in enumerate(accepted):
                            if step and "rate" not in rule:
                                continue
                            key = rule["id"], first+i
                            try:
                                value = dict(issue=error) if error else parse(buckets[str(pos)],src,rule,j,lo,hi)
                            except (TypeError, ValueError, AttributeError, KeyError, IndexError, OverflowError):
                                value = dict(issue="invalid_aggregate")
                            if step:
                                # Historical counts never need a document or its text.
                                value = dict(issue=value["issue"]) if "issue" in value else dict(rate=value["rate"])
                            data[key][step] = value
    return data


def _groups(src, rule, data):
    groups = defaultdict(lambda: defaultdict(list))
    for i, target in enumerate(src["targets"]):
        sample = data[rule["id"],i][0]
        if "rate" in sample and "issue" not in sample:
            groups[tuple(target[k] for k in COHORT)][target["uid"]].append(sample["rate"])
    result = {}
    for group, hosts in groups.items():
        values = {uid:median(rates) for uid,rates in hosts.items()}
        result[group] = (values, sorted(values.values()))
    return result


def _judge(record, rule, windows, peers):
    if "issue" in record:
        return "unknown"
    if "rate" not in rule:
        if not record["count"]:
            return "zero"
        return rule["mode"]
    spec = rule["rate"]
    history = [w["rate"] for step,w in windows.items() if step and "rate" in w]
    issues = Counter(w["issue"] for step,w in windows.items() if step and "issue" in w)
    target = record["target"]
    hosts, values = peers[tuple(target[k] for k in COHORT)]
    n = len(values)-1
    record.update(history_count=len(history), peer_count=n, unit=spec["unit"])
    if issues:
        record["history_issues"] = dict(issues)
    if len(history) < spec["min_history"] or n < spec["min_peers"]:
        record["issue"] = "insufficient_history" if len(history) < spec["min_history"] else "insufficient_peers"
        return "unknown"
    own = median(history)
    other = baseline.median_without(values, hosts[target["uid"]])
    record.update(history_median=own, peer_median=other)
    if not record["count"]:
        return "zero"

    def high(base):
        limit = max(base * spec["factor"], base + spec["min_delta"])
        return record["rate"] >= limit or math.isclose(record["rate"], limit, rel_tol=1e-14)

    if record["count"] < spec["min_count"]:
        return "below_limit"
    local, group = high(own), high(other)
    if local and group:
        return "candidate"
    return "history_only" if local else "peer_only" if group else "below_limit"


def evaluate(item, data, scan):
    cfg = item["log_scan"]
    bindings = {rule["id"]:rule.get("alerts",[]) for src in cfg["sources"] for rule in src["rules"]}
    matcher = metric_audit.AlertIndex({"policy":{"alert_rules":bindings}}, scan)
    records = []
    for src in cfg["sources"]:
        for rule in src["rules"]:
            peers = _groups(src,rule,data) if "rate" in rule else {}
            for i,target in enumerate(src["targets"]):
                windows = data[rule["id"],i]
                current = windows[0]
                result = dict(source=src["name"], index=src["index"], revision=cfg["revision"],
                              rule=rule["id"], target=target, alert="na", **current)
                if "code" in rule["match"]:
                    result.update({k:rule["match"][k] for k in ("code","code_family","component","product_version")})
                if "action" in rule["match"]:
                    result["action"] = rule["match"]["action"]
                try:
                    state = result["decision"] = _judge(result, rule, windows, peers)
                except (RuntimeError, ArithmeticError):
                    state = result["decision"] = "unknown"
                    result["issue"] = "rule_error"
                if state in ("candidate", "signal"):
                    labels = dict(cluster_id=item["plan"]["cluster_id"])
                    labels[SCOPE[src["scope"]]] = target["uid"]
                    if src["scope"] in EXTRA:
                        extra = EXTRA[src["scope"]]
                        labels[extra] = target[extra]
                    result.update(matcher.match(rule["id"], labels, result["start_ms"], result["end_ms"], discrete=True))
                records.append(result)
    return records


def summarize(records):
    states, matches, issues, examples = Counter(), Counter(), Counter(), {}
    for pos,r in enumerate(records):
        states[r["decision"]] += 1
        if r["alert"] != "na":
            matches[r["alert"]] += 1
            examples.setdefault(r["alert"],pos)
        if r.get("issue"):
            issues[r["issue"]] += 1
            examples.setdefault("gap",pos)
        if r.get("history_issues"):
            issues["history_gap"] += 1
    return dict(coverage="partial" if issues else "complete", checked=len(records),
                decisions=dict(states), alerts=dict(matches), gaps=dict(issues),
                examples=examples, ref="log-checks")


def save(db, task, item, data):
    scan = None
    stored = db.execute("SELECT summary,events FROM inspection_alerts WHERE job=?", (task,)).fetchone()
    if stored:
        scan = dict(summary=json.loads(stored[0]), events=json.loads(stored[1]))
    records = evaluate(item, data, scan)
    summary = summarize(records)
    with db:
        _pages.save_summary(db, task, summary)
        for i in range(0, len(records), metric_audit.CHUNK):
            _pages.save_page(db, task, i, records[i:i+metric_audit.CHUNK])
    return summary


summary = _pages.summary


def evidence(db, task, pos):
    return _pages.evidence(db, task, pos)


def load(db, task):
    records = []
    for offset, data in _pages.pages(db, task):
        if len(records)!=offset:
            raise ValueError("missing log checks")
        records.extend(data)
    info = summary(db,task)
    if not records or summarize(records) != info:
        raise ValueError("inconsistent log checks")
    return info, records
