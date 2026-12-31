"""Bounded, operator-scoped Nightingale v9.4 alert queries. Never execute alert content."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
import json
import os
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from . import batch

PATHS = {"active": "/api/n9e/alert-cur-events/list", "history": "/api/n9e/alert-his-events/list",
         "rules": "/api/n9e/busi-groups/alert-rules"}
KEYS = ("cluster_id", "namespace", "job_uid", "attempt_id", "node_uid", "vdie_id", "physical_npu",
        "switch_uid", "port", "storage_uid", "pod_uid", "run_id", "source", "device", "id", "link", "lane")
NAME = re.compile(r"[A-Z][A-Z0-9_]{0,31}")


def validate(cfg):
    if not isinstance(cfg, dict) or set(cfg) != {"sources", "page_size", "max_pages", "seconds", "history_seconds"}:
        raise ValueError("invalid alert scan")
    for k, limit in (("page_size", 200), ("max_pages", 20), ("seconds", 60), ("history_seconds", 86400*90)):
        if type(cfg[k]) is not int or not 1 <= cfg[k] <= limit:
            raise ValueError("invalid alert budget: " + k)
    if not isinstance(cfg["sources"], list) or not 1 <= len(cfg["sources"]) <= 8:
        raise ValueError("expected 1 to 8 registered alert scopes")
    if len(cfg["sources"]) * cfg["max_pages"] * cfg["page_size"] > 4000:
        raise ValueError("alert result budget exceeds 4000 rows per stream")
    scopes = set()
    for s in cfg["sources"]:
        if (not isinstance(s, dict) or set(s) - {"labels", "rules"} != {"endpoint", "group_id", "datasource_id", "verified"}
                or not isinstance(s["endpoint"], str) or not NAME.fullmatch(s["endpoint"])
                or type(s["group_id"]) is not int or not 0 < s["group_id"] < 2**63
                or type(s["datasource_id"]) is not int or not 0 <= s["datasource_id"] < 2**63
                or type(s["verified"]) is not bool or type(s.get("rules", False)) is not bool):
            raise ValueError("invalid alert source")
        labels = s.get("labels", {})
        if (not isinstance(labels, dict) or set(labels)-set(KEYS)
                or not all(isinstance(v, str) and batch.ID.fullmatch(v) for v in labels.values())
                or len({labels.get(k,k) for k in KEYS}) != len(KEYS)):
            raise ValueError("ambiguous alert labels")
        key = scope_key(s)
        if key in scopes:
            raise ValueError("duplicate alert source")
        scopes.add(key)


def scope_key(s):
    return f'{s["endpoint"]}/{s["group_id"]}/{s["datasource_id"]}'


def get(endpoint, path, params, timeout):
    prefix = "SRE_INSPECTION_" + endpoint + "_N9E_"
    base, token = os.environ[prefix+"URL"].rstrip("/"), os.environ[prefix+"TOKEN"]
    parsed = urlsplit(base)
    if (not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment or not token.strip()
            or not (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1")))):
        raise ValueError("invalid endpoint")
    req = Request(base + path + "?" + urlencode(params), headers={"X-User-Token": token, "Accept": "application/json"})
    with build_opener(batch.NoRedirect()).open(req, timeout=timeout) as response:
        data = response.read(batch.MAX_BYTES+1)
        if response.status != 200 or len(data) > batch.MAX_BYTES:
            raise ValueError("invalid response")
    return json.loads(data)


def labels(row, source):
    if not isinstance(row.get("tags_map") or {}, dict) or not isinstance(row.get("tags") or [], list):
        raise ValueError("invalid tag structure")
    tags = dict(row.get("tags_map") or {})
    for pair in row.get("tags") or []:
        if not pair:
            continue
        k, sep, v = pair.partition("=")
        if not sep or tags.setdefault(k, v) != v:
            raise ValueError("conflicting labels")
    mapped = {key: tags.get(source.get("labels", {}).get(key, key)) for key in KEYS}
    if not mapped["cluster_id"] or any(v is not None and (not isinstance(v, str) or not batch.ID.fullmatch(v))
                                       for v in mapped.values()):
        raise ValueError("unresolved labels")
    return {k: v for k,v in mapped.items() if v is not None}


def _number(row, key):
    v = row[key]
    if type(v) is not int or not 0 < v < 2**63:
        raise ValueError("invalid numeric field")
    return v


def _time(row, key):
    value = _number(row, key)
    if value > 253402300799:
        raise ValueError("expected Unix seconds")
    return value * 1000


def normalize(row, source, kind, plan, namespace):
    if (row.get("group_id") != source["group_id"] or row.get("datasource_id") != source["datasource_id"]
            or any(type(row.get(k)) is not int for k in ("group_id", "datasource_id"))):
        raise ValueError("outside registered source")
    tags = labels(row, source)
    if tags["cluster_id"] != plan["cluster_id"] or tags.get("namespace", namespace) != namespace:
        return None
    if tags.get("source", plan["source"]) != plan["source"]:
        raise ValueError("unexpected provenance")
    first, trigger = _time(row,"first_trigger_time"), _time(row,"trigger_time")
    flag = row.get("is_recovered", False if kind == "active" else None)
    if type(flag) not in (bool,int) or flag not in (0,1) or (kind == "active" and flag) or trigger < first:
        raise ValueError("inconsistent lifecycle")
    recovered = _time(row,"recover_time") if flag else None
    if (recovered and recovered < first) or (not flag and row.get("recover_time")):
        raise ValueError("inconsistent recovery")
    if first > plan["end_ms"] or (recovered and recovered < plan["start_ms"]):
        return None
    fingerprint = row["hash"]
    if not isinstance(fingerprint,str) or not batch.ID.fullmatch(fingerprint):
        raise ValueError("invalid fingerprint")
    rule = _number(row,"rule_id")
    severity = _number(row,"severity")
    if severity > 3:
        raise ValueError("invalid severity")
    last = _time(row, "last_eval_time") if kind == "history" else trigger
    if last < first or (not recovered and kind == "history" and last < plan["start_ms"]):
        raise ValueError("invalid evaluation")
    state = "recovered" if recovered else ("active" if kind == "active" else "observed")
    return dict(source=scope_key(source), rule_id=rule, rule_name=str(row.get("rule_name") or "")[:128],
                fingerprint=fingerprint, start_ms=first, last_ms=last, recover_ms=recovered, status=state,
                severity=severity, labels=tags, records={kind:row["id"]})


def _stream(source, kind, cfg, plan, namespace, now, deadline, fetch):
    params = dict(bgid=source["group_id"], datasource_ids=source["datasource_id"], limit=cfg["page_size"])
    failures, results, seen = set(), [], set()
    stats = dict(source=scope_key(source), stream=kind, pages=0, rows=0)
    if not source["verified"]:
        failures.add("unverified_scope")
    if kind == "history":
        # Nightingale filters by last evaluation, which can postdate the incident.
        start = max(1, plan["start_ms"]//1000)
        params.update(stime=start, etime=min(now, start+cfg["history_seconds"]))
        if params["etime"] < now:
            failures.add("history_limit")
        if now*1000+999 < plan["end_ms"]:
            failures.add("future_window")
    total, cursor = None, None
    try:
        for page in range(1, cfg["max_pages"]+1):
            if page > 1:
                time.sleep(min(.05, max(0, deadline-time.monotonic())))
            left = deadline-time.monotonic()
            if left <= 0:
                raise TimeoutError
            params["p"] = page
            stats["pages"] += 1
            response = fetch(source["endpoint"], PATHS[kind], dict(params), min(4, left))
            if time.monotonic() > deadline:
                raise TimeoutError
            data = response["dat"]
            if response.get("err") != "" or type(data["total"]) is not int or data["total"] < 0:
                raise ValueError
            if total is not None and total != data["total"]:
                failures.add("changing_total")
                break
            stats["total"] = total = data["total"]
            rows = data["list"]
            if rows is None and total == 0:
                rows = []
            if not isinstance(rows, list) or len(rows) > cfg["page_size"] or stats["rows"] + len(rows) > total:
                raise ValueError
            for row in rows:
                record_id = _number(row, "id")
                if record_id in seen:
                    failures.add("repeated_record")
                    continue
                seen.add(record_id)
                if kind == "history":
                    key = _number(row, "last_eval_time"), record_id
                    if cursor and key >= cursor:
                        failures.add("cursor_order")
                        break
                    cursor = key
                try:
                    event = normalize(row, source, kind, plan, namespace)
                    if event:
                        results.append(event)
                except (KeyError, AttributeError, ValueError, TypeError):
                    failures.add("unresolved_record")
            stats["rows"] += len(rows)
            if stats["rows"] >= total or not rows or failures.intersection({"cursor_order", "repeated_record"}):
                break
            if cursor:
                params.update(cursor_time=cursor[0], cursor_id=cursor[1])
        if len(seen) != total:
            failures.add("incomplete_pages")
    except HTTPError as exc:
        failures.add("http_"+str(exc.code))
    except TimeoutError:
        failures.add("deadline")
    except (ValueError, AttributeError, KeyError, TypeError, OSError, HTTPException, OverflowError):
        failures.add("unavailable_or_invalid")
    stats["issues"] = sorted(failures)
    return stats, results


def _rules(source, deadline, fetch):
    left = deadline-time.monotonic()
    if left <= 0 or not source.get("rules"):
        return {}
    try:
        body = fetch(source["endpoint"], PATHS["rules"], dict(gids=source["group_id"]), min(left, 4))
        if body.get("err") != "" or time.monotonic() > deadline:
            return {}
        return {r["id"]: "disabled" if r["disabled"] else "enabled" for r in body["dat"]
                if r.get("group_id") == source["group_id"] and type(r.get("disabled")) is int
                and r["disabled"] in (0,1) and type(r.get("id")) is int}
    except (KeyError, TypeError, ValueError, AttributeError, OSError, HTTPException):
        return {}


def scan(item, namespace, request, now, deadline, fetch):
    cfg, plan = item["alert_scan"], item["plan"]
    deadline = min(time.monotonic()+cfg["seconds"], deadline)
    streams, events, conflicts = [], {}, set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        work = [(src, pool.submit(_stream, src, kind, cfg, plan, namespace, now, deadline, fetch))
                for src in cfg["sources"] for kind in ("active", "history")]
        for src, future in work:
            stats, rows = future.result()
            streams.append(stats)
            for r in rows:
                key = r["source"], r["rule_id"], r["fingerprint"], r["start_ms"]
                old = events.setdefault(key, r)
                if old is r:
                    continue
                if (old["labels"] != r["labels"] or
                        (old["recover_ms"] and r["recover_ms"] and old["recover_ms"] != r["recover_ms"])):
                    conflicts.add(key)
                old["records"].update(r["records"])
                old["last_ms"] = max(old["last_ms"], r["last_ms"])
                old["severity"] = min(old["severity"], r["severity"])
                if r["recover_ms"]:
                    old.update(status="recovered", recover_ms=r["recover_ms"])
        rules = {scope_key(s): pool.submit(_rules, s, deadline, fetch) for s in cfg["sources"]}
        enabled = {key:f.result() for key,f in rules.items()}
    ordered = []
    job = item.get("workload")
    assignments = defaultdict(list)
    if job:
        for segment in job["segments"]:
            for member in segment["members"]:
                for die in (member["vdie_id"], *member.get("die_ids", [])):
                    assignments[member["node_uid"]].append((segment["start_ms"], segment["end_ms"], dict(member, vdie_id=die)))
    for key, row in events.items():
        if key in conflicts:
            row["status"] = "conflict"
        row["rule_now"] = enabled[row["source"]].get(row["rule_id"], "unknown")
        if job and key not in conflicts:
            labels = row["labels"]
            row["relation"] = "cluster_only"
            if any(k in labels and labels[k] != job[k] for k in ("job_uid","attempt_id","run_id")):
                row["relation"] = "different_job"
            elif all(labels.get(k) == job[k] for k in ("job_uid","attempt_id")):
                row["relation"] = "same_attempt"
            elif "node_uid" in labels:
                end = row["recover_ms"] or (now*1000 if row["status"]=="active" else row["last_ms"])
                if any(lo <= end and hi >= row["start_ms"] and all(
                        k not in labels or labels[k] == member[k] for k in ("vdie_id", "pod_uid", "physical_npu"))
                       for lo, hi, member in assignments.get(labels["node_uid"], ())):
                    row["relation"] = "resource_overlap"
        ordered.append(row)
    ordered.sort(key=lambda r:(r["severity"],r["start_ms"],r["source"],r["rule_id"],r["fingerprint"]))
    matches = [i for i,r in enumerate(ordered) if request and request.get("trigger") == "alert"
               and request["rule_id"] == str(r["rule_id"])
               and request["event_id"] == f'{r["fingerprint"]}-{r["start_ms"]//1000}']
    if len(matches) == 1:
        ordered[matches[0]]["callback"] = True
    counts = Counter(r["status"] for r in ordered)
    summary = dict(coverage="partial" if conflicts or any(s["issues"] for s in streams) else "complete",
                   count=len(ordered), states=dict(counts), severity=dict(Counter(str(r["severity"]) for r in ordered)),
                   ref="alerts", sources_ref="alert-sources")
    if request and request.get("trigger") == "alert":
        summary["callback"] = "matched" if len(matches) == 1 else "unconfirmed"
        if len(matches) != 1:
            summary["coverage"] = "partial"
    if any(s.get("rules") for s in cfg["sources"]):
        summary["rules_unknown"] = sum(r["rule_now"] == "unknown" for r in ordered)
    return dict(summary=summary, streams=streams, events=ordered)
