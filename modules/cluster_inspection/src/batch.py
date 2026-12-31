"""One read-only inventory slice. Use operator-supplied plans, never LLM-supplied URLs or queries."""
import argparse
import json
import math
import os
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from http.client import HTTPException, IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from modules.observability.src.a3_native_logs import INDEX
from .coverage_check import check_coverage
from . import log_evidence, rules, vendor_rules, catalog_checks as checks
from .inspection_catalog import SCOPES, catalog

MAX_TARGETS = 128
MAX_METRICS = 8
MAX_LOGS = 100
MAX_BYTES = 4 * 1024 * 1024
SUMMARY_BYTES = 3200
METRICS = {c.name: c for c in catalog()}
ERROR_CODE = "npu_chip_info_error_code"
CODE_FIELDS = {ERROR_CODE, *(f"{ERROR_CODE}_{i}" for i in range(1, 10))}
for code_field in sorted(CODE_FIELDS):
    METRICS[code_field] = METRICS[ERROR_CODE]
HEALTH = rules.HEALTH
ID = re.compile(r"[a-zA-Z0-9_.:/@-]{1,120}")


class TooLarge(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post(source, path, fields, timeout, *, datasource=None):
    """Endpoints and credentials come only from the local operator's environment."""
    prefix = "SRE_INSPECTION_" + (datasource + "_" if datasource else "") + source.upper()
    base = os.environ[prefix + "_URL"].rstrip("/")
    url = urlsplit(base)
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or not (url.scheme == "https" or url.scheme == "http" and url.hostname in ("127.0.0.1", "::1"))):
        raise ValueError("expected HTTPS or loopback endpoint")
    token = os.getenv(prefix + "_TOKEN")
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    return post_query(source, base + path, fields, timeout, headers)


def post_query(source, endpoint, fields, timeout, headers):
    headers = {"Accept": "application/json", "Accept-Encoding": "identity", **headers}
    if source == "prom":
        payload = urlencode(fields).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    else:
        payload = json.dumps(fields).encode()
        headers["Content-Type"] = "application/json"
    request = Request(endpoint, data=payload, headers=headers)
    with build_opener(NoRedirect).open(request, timeout=timeout) as reply:
        if reply.status != 200:
            raise OSError("unexpected HTTP status")
        data = reply.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise TooLarge
        if reply.headers.get("Content-Length") and len(data) != int(reply.headers["Content-Length"]):
            raise TooLarge
        return json.loads(data)


def validate_group(plan, max_targets, max_metrics, *, inventory_catalog=None):
    allowed = inventory_catalog if inventory_catalog is not None else METRICS
    if not isinstance(plan, dict) or (set(plan) - {"max_gap_ms"}) != {
        "batch_id", "cluster_id", "source", "start_ms", "end_ms", "inventory", "metrics"
    }:
        raise ValueError("unexpected plan fields")
    if "max_gap_ms" in plan and (type(plan["max_gap_ms"]) is not int or plan["max_gap_ms"] <= 0):
        raise ValueError("expected positive sample gap")
    for key in ("batch_id", "cluster_id"):
        if not isinstance(plan[key], str) or not ID.fullmatch(plan[key]):
            raise ValueError("invalid identifier")
    if plan["source"] not in ("customer_observed", "synthetic"):
        raise ValueError("invalid provenance")
    start, end = plan["start_ms"], plan["end_ms"]
    if type(start) is not int or type(end) is not int or not (0 < start < end < 10**14 and end-start <= 3600000):
        raise ValueError("expected a fixed UTC millisecond window of at most one hour")
    names, inventory = plan["metrics"], plan["inventory"]
    if (not isinstance(names, list) or not 1 <= len(names) <= max_metrics
            or any(not isinstance(n, str) or n not in allowed for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("expected distinct concrete catalog metrics")
    if not isinstance(inventory, list) or not 1 <= len(inventory) <= max_targets:
        raise ValueError("invalid inventory size")
    keys = SCOPES[allowed[names[0]].scope][1].split(",")
    if any(SCOPES[allowed[n].scope][1].split(",") != keys for n in names):
        raise ValueError("one inventory identity per batch")
    targets = []
    for row in inventory:
        if (not isinstance(row, dict) or set(row) != set(keys)
                or any(not isinstance(v, str) or not ID.fullmatch(v) for v in row.values())):
            raise ValueError("missing or invalid inventory labels")
        for name in names:
            index = checks.INDEXED.get(name)
            if index and not re.fullmatch("0|[1-9][0-9]{0,3}", row[index]):
                raise ValueError("expected a concrete numeric lane/link ID")
        targets.append(dict(row, cluster_id=plan["cluster_id"]))
    if len({tuple(r[k] for k in keys) for r in targets}) != len(targets):
        raise ValueError("duplicate inventory")
    return ["cluster_id", *keys], targets


def validate(plan):
    keys, targets = validate_group(plan, MAX_TARGETS, MAX_METRICS)
    # Prevent Cartesian products when matching multi-label inventory slices.
    if any(len({r[checks.INDEXED[n]] for r in targets}) > 1 for n in plan["metrics"] if n in checks.INDEXED):
        raise ValueError("one lane/link number per batch")
    if sum(len({r[k] for r in targets}) > 1 for k in keys) > 1:
        raise ValueError("split inventory so only one label varies")
    return keys, targets


def metric_request(name, keys, targets, start, end, labels=None, aliases=None):
    clauses = []
    for key in keys:
        values = sorted({row[key] for row in targets})
        if aliases and key=="node_uid":
            values = sorted(aliases["values"][value] for value in values)
        if labels is not None:
            key = labels[key]
        if len(values) == 1:
            clauses.append(key + "=" + json.dumps(values[0]))
        else:
            clauses.append(key + "=~" + json.dumps("|".join(v.replace(".", r"\.") for v in values)))
    # PromQL range selectors exclude their left boundary. Include both millisecond endpoints.
    return {"query": name + "{" + ",".join(clauses) + "}[" + str(end-start+1) + "ms]",
            "time": f"{end // 1000}.{end % 1000:03d}"}


def request(fetch, source, path, fields, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None, "not_queried", "budget_exhausted"
    try:
        response = fetch(source, path, fields, min(5, remaining))
        if time.monotonic() > deadline:
            return None, "failed", "deadline"
        if not isinstance(response, dict):
            return None, "unknown", "invalid_response"
        return response, None, None
    except (TooLarge, IncompleteRead):
        return None, "truncated", "response_size"
    except HTTPError as error:
        return None, "failed", f"http_{error.code}"
    except (HTTPException, URLError, OSError):
        return None, "failed", "transport_error"
    except (ValueError, KeyError):
        return None, "unknown", "invalid_configuration_or_response"
    except (RuntimeError, TypeError, AttributeError, OverflowError):
        return None, "failed", "adapter_error"


def parse_metric(body, name, keys, targets, start, end, trusted, source, site=None):
    spec = site["metrics"][name] if site else {"name": name}
    index = checks.INDEXED.get(name) if spec["name"].endswith("_X") else None
    expected_name = spec["name"][:-1]+targets[0][index] if index else spec["name"]
    if body.get("status") == "error":
        return [], "failed", "backend_error"
    data = body.get("data")
    if (body.get("status") != "success" or not isinstance(data, dict)
            or data.get("resultType") != "matrix" or not isinstance(data.get("result"), list)):
        return [], "unknown", "invalid_matrix"
    issues = set()
    if not trusted:
        issues.add("unverified_backend")
    if body.get("warnings") or body.get("infos"):
        issues.add("backend_warning")
    if body.get("partial") or body.get("isPartial") or data.get("partial") or data.get("isPartial"):
        issues.add("partial_response")
    expected = {tuple(r[k] for k in keys) for r in targets}
    reverse = {}
    if site and "node_aliases" in site and "node_uid" in keys:
        aliases = site["node_aliases"]
        if not aliases["from_ms"]<=start<=end<aliases["until_ms"]:
            return [],"unknown","expired_node_alias"
        reverse = {aliases["values"][r["node_uid"]]:r["node_uid"] for r in targets}
    accepted, duplicates = {}, set()
    for series in data["result"]:
        labels = series.get("metric") if isinstance(series, dict) else None
        if not isinstance(labels, dict) or labels.get("__name__") != expected_name:
            issues.add("wrong_metric")
            continue
        if site:
            labels = {key: labels.get(alias) for key, alias in site["labels"].items()}
        if reverse:
            wire=labels.get("node_uid")
            labels["node_uid"] = reverse.get(wire) if isinstance(wire,str) else None
        if index and labels.get(index) is None:
            labels = dict(labels, **{index: targets[0][index]})
        if labels.get("source", source) != source:
            issues.add("wrong_source")
            continue
        identity = tuple(labels.get(k) for k in keys)
        if not all(isinstance(x, str) for x in identity) or identity not in expected:
            issues.add("outside_inventory")
            continue
        if identity in accepted:
            duplicates.add(identity)
            issues.add("ambiguous_series")
            continue
        points = accepted[identity] = []
        values = series.get("values")
        if not isinstance(values, list) or not values:
            issues.add("empty_series")
            continue
        previous = -1
        for point in values:
            if (not isinstance(point, list) or len(point) != 2 or type(point[0]) not in (int, float)
                    or type(point[1]) not in (int, float, str)):
                issues.add("invalid_point")
                continue
            try:
                millis = Decimal(str(point[0])) * 1000
                value = float(point[1]) * spec.get("scale", 1)
                if spec.get("healthy") == 0 and value in (0, 1):
                    value = 1 - value
                if not millis.is_finite() or not start <= millis <= end or int(millis) != millis or millis <= previous:
                    issues.add("wrong_time")
                    continue
                previous = int(millis)
            except (ValueError, OverflowError):
                issues.add("invalid_point")
                continue
            if name in CODE_FIELDS and (not 0 <= value < 2**53 or not value.is_integer()
                                       or Decimal(str(point[1])) != int(value)):
                issues.add("invalid_code")
                continue
            if (not math.isfinite(value) or name in HEALTH and value not in (0, 1)
                    or name.startswith("npu_chip_info_hccs_") and value < 0):
                issues.add("invalid_or_unknown_value")
                continue
            points.append(dict(metric=name, labels=dict(zip(keys, identity)), timestamp_ms=previous, value=value))
        # A dropped point can hide a counter reset. Do not bridge the gap.
        if name in rules.REQUIRED and name not in HEALTH and len(points) != len(values):
            points.clear()
    rows = [p for k, points in accepted.items() if k not in duplicates for p in points]
    return rows, "unknown" if issues else "complete", ",".join(sorted(issues))


def log_request(plan, field, targets):
    config = plan.get("_site", {}).get("logs") or {}
    aliases = config.get("fields", {})
    suffix = config.get("keyword_suffix", ".keyword")

    def exact(key):
        return aliases.get(key, key) + suffix

    filters = [{"term": {exact(k): plan[k]}} for k in ("cluster_id", "source")]
    filters += [{"term": {exact("kind"): "a3_resource_event"}},
                {"terms": {exact(field): sorted({r[field] for r in targets})}},
                {"range": {aliases.get("@timestamp", "@timestamp"): {"gte": plan["start_ms"], "lte": plan["end_ms"], "format": "epoch_millis"}}}]
    if "namespace" in plan:
        filters.append({"bool": {"minimum_should_match": 1, "should": [
            {"term": {exact("namespace"): plan["namespace"]}},
            {"bool": {"must_not": {"exists": {"field": aliases.get("namespace", "namespace")}}}},
        ]}})
    return {"query": {"bool": {"filter": filters}}, "size": MAX_LOGS, "track_total_hits": True,
            "sort": [{aliases.get("@timestamp", "@timestamp"): "asc"}],
            "_source": [aliases.get(key, key) for key in
                        ("cluster_id", "source", "kind", field, "@timestamp", *log_evidence.FIELDS)]}


def parse_logs(body, plan, field, targets):
    if "error" in body:
        return [], "failed", "backend_error"
    shards, hits = body.get("_shards"), body.get("hits")
    if not isinstance(hits, dict) or not isinstance(hits.get("hits"), list):
        return [], "unknown", "invalid_hits"
    issues = set()
    if (body.get("timed_out") is not False or body.get("terminated_early") or body.get("warnings")
            or not isinstance(shards, dict) or any(type(shards.get(k)) is not int for k in ("total", "successful", "failed"))
            or shards["total"] < 1 or shards.get("failed") != 0 or shards.get("successful") != shards["total"]):
        issues.add("incomplete_search")
    total = hits.get("total")
    count = len(hits["hits"])
    if not isinstance(total, dict) or type(total.get("value")) is not int or total["value"] < count:
        return [], "unknown", "invalid_total"
    clipped = total["value"] > count or count > MAX_LOGS
    if total.get("relation") != "eq":
        issues.add("inexact_total")
    allowed = {r[field] for r in targets}
    events, seen = [], set()
    for hit in hits["hits"][:MAX_LOGS]:
        try:
            row = hit["_source"]
            if "_site" in plan:
                if hit.get("_index") != plan["_site"]["logs"]["index"] or not isinstance(row, dict):
                    raise ValueError("wrong log index or source")
                aliases = plan["_site"]["logs"]["fields"]
                row = {k: row[aliases.get(k, k)] for k in (*log_evidence.FIELDS, *aliases)
                       if aliases.get(k, k) in row}
            if "namespace" in plan and "namespace" in row and row["namespace"] != plan["namespace"]:
                raise ValueError("event outside authorized namespace")
            stamp = datetime.fromisoformat(row["@timestamp"].replace("Z", "+00:00"))
            if (not stamp.tzinfo or row["kind"] != "a3_resource_event" or row[field] not in allowed
                    or any(row[k] != plan[k] for k in ("cluster_id", "source"))):
                raise ValueError
            delta = stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)
            micros = (delta.days*86400 + delta.seconds)*1000000 + delta.microseconds
            if not plan["start_ms"]*1000 <= micros <= plan["end_ms"]*1000:
                raise ValueError
            if not isinstance(hit["_id"], str) or not hit["_id"] or hit["_id"] in seen:
                raise ValueError
            seen.add(hit["_id"])
            events.append({"id": hit["_id"], field: row[field], "timestamp": row["@timestamp"],
                           **log_evidence.annotation(row)})
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            issues.add("invalid_event")
    if clipped:
        return events, "truncated", ",".join(sorted(issues)) if issues else "more_hits"
    return events, "unknown" if issues else "complete", ",".join(sorted(issues))


def read_metrics(plan, keys, targets, fetch, trusted_prom, deadline, allowance=MAX_METRICS, *, capture=None):
    start, end = plan["start_ms"], plan["end_ms"]
    results, raw, resources = [], {}, {}
    thresholds = plan.get("policy", {}).get("thresholds", {})
    samples = {}
    tails = {}
    if thresholds:
        from . import policy
        for metric, spec in thresholds.items():
            if metric in policy.GAUGES:
                for field in (metric, policy.DEPENDENCIES.get(metric, metric)):
                    tails[field] = max(tails.get(field, 0), spec["consecutive"])
    unique = plan.get("vdie_id_scope") == "cluster" and keys == ["cluster_id", "node_uid", "vdie_id"]
    selector_keys = ["cluster_id", "vdie_id"] if unique else keys
    history = defaultdict(list)
    # The stable demo inventory is the only source with this extra history grant.
    # Customer queries remain confined to explicitly registered windows.
    lookback = (plan.get("source")=="synthetic" and plan.get("cluster_id") in
                ("synthetic-a3-1024","synthetic-a3-inspection") and
                plan.get("network_inventory",{}).get("revision","").startswith("dual-")
                and 0 < end-start <= 150000 and plan.get("max_gap_ms")==12000)
    site = plan.get("_site")
    for name in plan["metrics"]:
        query_start = start
        if lookback and name in checks.OPTICAL | {"sre_sim_a3_live_optical_rx_power_dbm",
                "sre_sim_a3_optical_lane_rx_power_dbm","npu_chip_info_bandwidth_tx"} and all(
                r.get("vdie_id","").startswith("d") or "-d" in r.get("port","") for r in targets):
            query_start = max(0,start-checks.MIN_HISTORY*plan["max_gap_ms"])
        if name in plan.get("_blocked", {}):
            body, status, reason = None, "not_queried", plan["_blocked"][name]
        elif plan["source"] == "customer_observed" and METRICS[name].status in {"仅模拟", "需现场映射"} and (
                not site or name not in site["metrics"] or site["metrics"][name]["name"].startswith("sre_sim_")
                or name in checks.DERIVED):
            body, status, reason = None, "not_queried", "unverified_replay_mapping"
        elif site and name not in site["metrics"]:
            body, status, reason = None, "not_queried", "unmapped_metric"
        elif allowance <= 0:
            body, status, reason = None, "not_queried", "request_limit"
        else:
            allowance -= 1
            external = site["metrics"][name]["name"] if site else name
            keys_for_query = selector_keys
            if name in checks.INDEXED and external.endswith("_X"):
                index = checks.INDEXED[name]
                external = external[:-1] + targets[0][index]
                keys_for_query = [key for key in selector_keys if key != index]
            fields = metric_request(external, keys_for_query, targets, query_start, end, site and site["labels"], site and site.get("node_aliases"))
            until, reader = deadline, fetch
            if schedule := plan.get("_schedule"):
                domain = schedule.router.metric(name, targets[0]).key
                until = min(until, time.monotonic() + schedule.router.timeout(domain))
                if "prom_requests" in schedule.router.config.get(domain, {}):
                    # A capped domain cannot borrow a retry from another domain.
                    reader = getattr(fetch, "without_retry", fetch)
            body, status, reason = request(reader, "prom", "/api/v1/query", fields, until)
        rows = []
        if body is not None:
            rows, status, reason = parse_metric(body, name, keys, targets, query_start, end, trusted_prom, plan["source"], site)
            if query_start < start:
                for point in rows:
                    if point["timestamp_ms"] < start:
                        history[name,tuple(sorted(point["labels"].items()))].append(point)
                rows = [p for p in rows if p["timestamp_ms"]>=start]
        if unique and "outside_inventory" in reason:
            # The reply contradicts the operator's uniqueness/placement claim.
            rows, status, reason = [], "unknown", "binding_mismatch"
        report = check_coverage(targets, rows, metric=name, identity=keys, start_ms=start, end_ms=end, query_status=status)
        if name in rules.REQUIRED:
            raw[name] = rows
        grouped = defaultdict(list)
        for row in rows:
            grouped[tuple(row["labels"][k] for k in keys)].append(row)
        if name in checks.CHECKS or name in rules.DENOMINATORS or ("_references" in plan and name in checks.REFERENCE_METHODS):
            samples[name] = {tuple(sorted(zip(keys, identity))): points for identity, points in grouped.items()}
        for resource in report["resources"]:
            points = grouped.get(tuple(resource["labels"][k] for k in keys))
            if points:
                if name in rules.REQUIRED:
                    resources[name, tuple(sorted(resource["labels"].items()))] = resource
                if name in tails:
                    resource["_tail"] = [(v["timestamp_ms"], v["value"]) for v in points[-tails[name]:]]
                    resources[name, tuple(sorted(resource["labels"].items()))] = resource
                if name in thresholds and name in policy.COUNTS:
                    if any(not 0 <= v["value"] < 2**53 or not v["value"].is_integer() for v in points):
                        resource["_counter_issue"] = "invalid_count_precision"
                    elif any(a["value"] > b["value"] for a,b in zip(points, points[1:])):
                        resource["_counter_issue"] = "counter_decreased"
                    elif any(b["timestamp_ms"]-a["timestamp_ms"] > plan["max_gap_ms"] for a,b in zip(points, points[1:])):
                        resource["_counter_issue"] = "sample_gap"
                if name in plan.get("baseline_metrics", ()):
                    period = plan["baseline_period_ms"]
                    ticks = [end - 2*period, end - period, end]
                    if [p["timestamp_ms"] for p in points[-3:]] == ticks:
                        resource["baseline_samples"] = [p["value"] for p in points[-3:]]
                if name in CODE_FIELDS:
                    resource.update(code_family="npu_exporter.error_code", sample_count=len(points),
                                    last_code=str(int(points[-1]["value"])),
                                    has_code=any(p["value"] != 0 for p in points))
                    continue
                values = [point["value"] for point in points]
                resource.update(sample_count=len(points), first_sample_ms=points[0]["timestamp_ms"],
                                first_value=values[0], last_value=values[-1], minimum=min(values), maximum=max(values))
        if name in CODE_FIELDS:
            report["code_samples"] = [dict(labels=p["labels"], timestamp_ms=p["timestamp_ms"], code=str(int(p["value"])))
                                      for points in grouped.values() for p in points[-64:]]
            report["omitted_codes"] = sum(max(0, len(points)-64) for points in grouped.values())
            for resource in report["resources"]:
                if resource["status"] == "missing":
                    resource["status"] = "no_event_series"
            report["counts"] = dict(Counter(r["status"] for r in report["resources"]))
        report["signals"] = []
        report["reason"] = reason
        results.append(report)
    reports = {r["metric"]: r for r in results}
    if plan.get("_references"):
        plan["_references"].extract(reports, samples, plan.get("_historical",False))
        if plan.get("_historical"):
            return results
    for verdict in rules.evaluate(raw, start, end, max_gap_ms=plan.get("max_gap_ms")):
        name, labels = verdict["metric"], verdict["labels"]
        resource = resources[name, tuple(sorted(labels.items()))]
        resource["rule"] = {k: verdict[k] for k in ("status", "reason", "evidence")}
        if verdict["status"] == "signal":
            signal = dict(metric=name, labels=labels, timestamp_ms=verdict["evidence"]["last_signal_ms"],
                          reason=verdict["reason"], evidence=verdict["evidence"])
            if name in HEALTH:
                signal["value"] = 0
            reports[name]["signals"].append(signal)
    if thresholds:
        for name, report in reports.items():
            if name not in thresholds:
                continue
            complete = report["query_status"] == "complete"
            if name in rules.RATIOS:
                denominator = reports.get(rules.RATIOS[name][0], {})
                complete = complete and denominator.get("query_status") == "complete"
            dependency = policy.DEPENDENCIES.get(name)
            if dependency and reports.get(dependency, {}).get("query_status") != "complete":
                complete = False
            for resource in report["resources"]:
                support = resources.get((dependency, tuple(sorted(resource["labels"].items()))), {})
                labels = resource["labels"]
                key = labels.get("node_uid"), labels.get("vdie_id")
                resource["threshold"] = policy.threshold(
                    thresholds[name], name, resource, complete, plan["max_gap_ms"], end,
                    support.get("_tail"), active=key in plan.get("_active", ()))
                resource.pop("_counter_issue", None)
        for resource in resources.values():
            resource.pop("_tail", None)
    if "faultdiag" in plan:
        vendor_rules.attach(plan, reports, samples)
    if plan.get("network_inventory",{}).get("rail_pairs"):
        from .domains.roce import rail
        endpoints = {tuple(key) for pair in plan["network_inventory"]["rail_pairs"] for key in pair}
        rail.capture(reports, samples, raw, plan["max_gap_ms"], endpoints)
    checks.apply(plan, reports, samples, history)
    if capture is not None:
        capture(raw, reports)
    return results


def read_logs(plan, field, targets, fetch, deadline, *, pages=1):
    if "_site" in plan and plan["_site"]["logs"] is None:
        return dict(scope=field, query_status="not_queried", reason="unmapped_logs", events=[])
    config = plan.get("_site", {}).get("logs", {})
    path = f"/{config.get('index', INDEX)}/_search?allow_partial_search_results=false"
    fields = log_request(plan, field, targets)
    if pages > 1:
        tie = config.get("fields", {}).get("event_id", "event_id") + config.get("keyword_suffix", ".keyword")
        fields["sort"].append({tie: "asc"})
    events, seen, total, cursor = [], set(), None, None
    for page in range(pages):
        if page and not fetch.reserve_page():
            status, reason = "truncated", "page_budget"
            break
        body, status, reason = request(fetch, "es", path, fields, deadline)
        if body is None:
            break
        rows, status, reason = parse_logs(body, plan, field, targets)
        if pages == 1 or (not page and status != "truncated"):
            events = rows
            break
        if status != "complete" and reason != "more_hits":
            break
        count = body["hits"]["total"]["value"]
        if total is not None and count != total:
            status, reason = "unknown", "log_total_changed"
            break
        total = count
        try:
            for hit, row in zip(body["hits"]["hits"], rows):
                key = hit.get("sort")
                if (not isinstance(key, list) or len(key) != 2 or type(key[0]) is not int
                        or not isinstance(key[1], str) or key[1] != row.get("event_id")
                        or (cursor is not None and key <= cursor) or row["id"] in seen):
                    raise ValueError("unsafe cursor")
                cursor = key
                seen.add(row["id"])
                events.append(row)
        except ValueError:
            status, reason = "unknown", "invalid_log_cursor"
            break
        if len(events) == total:
            status, reason = "complete", ""
            break
        if not rows or len(events) > total:
            status, reason = "unknown", "inconsistent_log_page"
            break
        status, reason = "truncated", "page_limit"
        fields = dict(fields, search_after=cursor)
    return dict(scope=field, query_status=status, reason=reason, events=events)


def run_batch(plan, *, fetch=post, trusted_prom=False, budget_seconds=30):
    keys, targets = validate(plan)
    if type(trusted_prom) is not bool or type(budget_seconds) not in (float, int) or not 0 < budget_seconds <= 60:
        raise ValueError("invalid query policy")
    deadline = time.monotonic() + budget_seconds
    results = read_metrics(plan, keys, targets, fetch, trusted_prom, deadline)
    field = next((k for k in ("node_uid","switch_uid") if k in keys), None)
    logs = read_logs(plan, field, targets, fetch, deadline) if field else dict(
        query_status="not_applicable", scope=None, events=[], reason="no_device_identity")
    return dict(batch_id=plan["batch_id"], source=plan["source"], cluster_id=plan["cluster_id"],
                start_ms=plan["start_ms"], end_ms=plan["end_ms"], targets=len(targets), metrics=results,
                logs=logs,
                coverage="complete" if (not field or logs["query_status"] == "complete") and all(r["complete"] for r in results) else "partial")


def compact(report):
    """Bound the model input independently of the number of targets or samples."""
    totals, states, signals = Counter(), Counter(), {}
    for metric in report["metrics"]:
        totals.update(metric["counts"])
        states[metric["query_status"]] += 1
        for row in metric["signals"]:
            signals[row["metric"], tuple(sorted(row["labels"].items()))] = row
    summary = {k: report[k] for k in ("batch_id", "source", "cluster_id", "start_ms", "end_ms", "targets", "coverage")}
    summary.update(metric_queries=states, target_metric_pairs=totals, log_query=report["logs"]["query_status"],
                   log_refs=len(report["logs"]["events"]), signal_pairs=len(signals), examples=[],
                   omitted=len(signals), scope="sample coverage only; health zeros and selected error increases")
    for row in signals.values():
        summary["examples"].append(row)
        summary["omitted"] -= 1
        if len(encode(summary)) > SUMMARY_BYTES:
            summary["examples"].pop()
            summary["omitted"] += 1
            break
    return summary


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--verified-prom-completeness", action="store_true",
                        help="Only for endpoints independently verified not to silently truncate or return partial data")
    args = parser.parse_args()
    if args.report.exists():
        parser.error("choose a new report file")
    report = run_batch(json.loads(args.plan.read_text()), trusted_prom=args.verified_prom_completeness)
    with os.fdopen(os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
        output.write(encode(report))
    print(encode(compact(report)).decode())


if __name__ == "__main__":
    main()
