"""Build a diagnostic window from time-aligned training telemetry."""
import hashlib
import json
import math
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from modules.step_trace.src.investigation.rolling import detail_pages
from modules.step_trace.src.detection.baseline import bucket, usable
from modules.common.training_identity import IDENTITY, profile_identity
from modules.step_trace.src.isolation.fault_isolation import analyze_window, baseline, collective_evidence, step_key
from modules.step_trace.src.isolation.node_scope import ASSET_FIELDS, BINDING_LIMIT, different_nodes_first
from modules.step_trace.src.screening.rank_screening import SHORTLIST_LIMIT, add_wait_comparison, screen_ranks
from modules.step_trace.src.evidence.resource_evidence import (
    NATIVE_NODE_METRICS, RULES, SWITCH_COUNTER, SWITCH_OPTICAL, compare_native_resources, compare_resources,
)
from modules.observability.src.a3_native_logs import INDEX as DEVICE_EVENT_INDEX
from modules.topology.src.fabric_links import evidence_link
from modules.topology.src.training_topology import timestamp

LOOKBACK = timedelta(minutes=30)
LIMIT = 10000
PHASE_FIELDS = ("rank", "phase", "duration_ms", "healthy_ms", "comparable", "wait_excluded", *ASSET_FIELDS)
COLLECTIVE_FIELDS = ("group_id", "sequence_id", "members", "ready_ms", "clock_error_ms",
                     "clock_alignment_ref", "healthy_arrival_skew_ms", "transfer_ms",
                     "healthy_transfer_ms", "same_operation_and_bytes", "verified_paths", "path_evidence_ref",
                     "transport", "path_links")


def api(url, payload=None, timeout=5):
    body = None if payload is None else json.dumps(payload).encode()
    with urlopen(Request(url, data=body, headers={"Content-Type": "application/json"}), timeout=timeout) as response:
        return json.load(response)


def fetch_events(endpoint, index, scope, start, end):
    result = api(f"{endpoint}/{index}/_search?allow_partial_search_results=false", {
        "size": LIMIT, "track_total_hits": True,
        "query": {"bool": {"filter": [
            *[{"term": {f"{key}.keyword": value}} for key, value in scope.items()],
            {"range": {"@timestamp": {"gt": start.isoformat(), "lte": end.isoformat()}}},
            {"terms": {"kind.keyword": ["step", "rank_phase", "collective", "execution_graph", "restart",
                                         "recovery_observation"]}},
        ]}},
    })
    hits = result["hits"]
    if result.get("timed_out") or result.get("_shards", {}).get("failed") or hits["total"]["value"] > len(hits["hits"]):
        raise ValueError("incomplete Elasticsearch response")
    return [hit["_source"] for hit in hits["hits"]]


def fetch_rank_details(endpoint, index, scope, step, observed, ranks):
    # One read of stored summaries, including up to two earlier slow updates.
    times = observed if isinstance(observed, dict) else {step: observed}
    if not (1 <= len(times) <= 3 and step in times and 1 <= len(ranks) <= SHORTLIST_LIMIT):
        raise ValueError("rank phase detail exceeds query limits")
    result = api(f"{endpoint}/{index}/_search?allow_partial_search_results=false", {
        "size": 100, "track_total_hits": True,
        "query": {"bool": {"filter": [
            *[{"term": {f"{key}.keyword": value}} for key, value in scope.items()],
            {"term": {"kind.keyword": "rank_phase_detail"}},
            {"terms": {"step_id.keyword": list(times)}},
            {"terms": {"rank": ranks}},
            {"range": {"@timestamp": {"gte": min(times.values()).isoformat(),
                                       "lte": max(times.values()).isoformat()}}},
        ]}},
    })
    hits = result["hits"]
    if result.get("timed_out") or result.get("_shards", {}).get("failed") or hits["total"]["value"] > len(hits["hits"]):
        raise ValueError("incomplete rank phase detail response")
    rows = [hit["_source"] for hit in hits["hits"]]
    if any(any(row.get(key) != value for key, value in scope.items())
           or row["kind"] != "rank_phase_detail" or row["step_id"] not in times
           or type(row["rank"]) is not int or row["rank"] not in ranks
           or timestamp(row["@timestamp"]) != times[row["step_id"]] for row in rows):
        raise ValueError("rank phase detail outside query scope")
    return rows


def fetch_series(endpoint, selector, scope, end, *, timeout=5, lookback=LOOKBACK):
    # A range selector returns original sample timestamps instead of evaluated query_range timestamps.
    query = f"{selector}[{int(lookback.total_seconds())}s]"
    result = api(f"{endpoint}/api/v1/query?" + urlencode({"query": query, "time": end.isoformat()}), timeout=timeout)
    if result["status"] != "success" or result["data"]["resultType"] != "matrix" or result.get("warnings"):
        raise ValueError("incomplete Prometheus response")
    for row in result["data"]["result"]:
        if any(row["metric"].get(key) != value for key, value in scope.items()):
            raise ValueError("Prometheus series identity mismatch")
    return result["data"]["result"]


def scope_labels(scope):
    return ",".join(f"{key}={json.dumps(value)}" for key, value in scope.items())


def fetch_durations(endpoint, metric, scope, end, lookback=LOOKBACK):
    durations = {}
    for row in fetch_series(endpoint, f"{metric}{{{scope_labels(scope)}}}", scope, end, lookback=lookback):
        for sample_time, raw in row["values"]:
            key, value = round(sample_time * 1000), float(raw) * 1000
            if key in durations or not math.isfinite(value) or value <= 0:
                raise ValueError("duplicate or invalid Prometheus duration")
            durations[key] = value
    return durations


def fetch_resource_samples(endpoint, prefix, scope, end):
    names = {prefix + metric: metric for metric in RULES}
    selector = '{__name__=~' + json.dumps("|".join(names)) + ',' + scope_labels(scope) + '}'
    return [{"metric": names[row["metric"]["__name__"]], "labels": row["metric"],
             "timestamp_ms": round(sample_time * 1000), "value": float(raw)}
            for row in fetch_series(endpoint, selector, scope, end) for sample_time, raw in row["values"]]


def fetch_native_resources(endpoint, cluster, end, bindings):
    scope = {"cluster_id": cluster}
    selectors = []
    for label, metrics in (("node_uid", NATIVE_NODE_METRICS), ("switch_uid", (SWITCH_COUNTER, SWITCH_OPTICAL))):
        assets = {binding[label] for binding in bindings if binding.get(label)}
        if not assets:
            continue
        pattern = "|".join(re.escape(asset) for asset in sorted(assets))
        selectors.append('{__name__=~' + json.dumps("|".join(sorted(metrics))) + ',' + label + '=~'
                         + json.dumps(pattern) + ',' + scope_labels(scope) + '}')
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(fetch_series, endpoint, selector, scope, end, timeout=3)
                   for selector in selectors]
        rows, failures = [], []
        for future in futures:
            try:
                result = future.result()
                rows.extend({"metric": row["metric"]["__name__"], "labels": row["metric"],
                             "timestamp_ms": round(sample_time * 1000), "value": float(raw)}
                            for row in result for sample_time, raw in row["values"])
            except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
                failures.append(error)
    if futures and len(failures) == len(futures):
        raise failures[0]
    return rows, "partial" if failures else "available" if rows else "no_samples"


def fetch_device_events(endpoint, index, scope, incident, bindings):
    selectors = []
    for key in ("node_uid", "switch_uid"):
        assets = sorted({binding[key] for binding in bindings if binding.get(key)})
        if assets:
            selectors.append({"terms": {f"{key}.keyword": assets}})
    if not selectors:
        return []
    result = api(f"{endpoint}/{index}/_search?allow_partial_search_results=false", {
        "size": 100, "sort": [{"@timestamp": "desc"}], "query": {"bool": {"filter": [
            *[{"term": {f"{key}.keyword": scope[key]}} for key in ("cluster_id", "source")],
            {"term": {"kind.keyword": "a3_resource_event"}},
            {"range": {"@timestamp": {"gte": (incident - timedelta(seconds=15)).isoformat(),
                                      "lte": incident.isoformat()}}},
            {"bool": {"should": selectors, "minimum_should_match": 1}},
        ]}},
    }, timeout=3)
    if result.get("timed_out") or result.get("_shards", {}).get("failed"):
        raise ValueError("incomplete device event query")
    selected = []
    for hit in result["hits"]["hits"]:
        row = hit["_source"]
        observed = timestamp(row["@timestamp"])
        if any(row.get(key) != scope[key] for key in ("cluster_id", "source")):
            continue
        if not incident - timedelta(seconds=15) <= observed <= incident:
            continue
        for binding in bindings:
            if observed < timestamp(binding["valid_from"]):
                continue
            if binding.get("valid_to") and observed >= timestamp(binding["valid_to"]):
                continue
            if row.get("switch_uid"):
                matched = (row["switch_uid"] == binding.get("switch_uid") and row.get("port")
                           and row["port"] == binding.get("port"))
            else:
                matched = (row.get("node_uid") and row["node_uid"] == binding.get("node_uid")
                           and row.get("physical_npu") == binding["physical_npu"]
                           and (not row.get("pod_uid") or row["pod_uid"] == binding["pod_uid"]))
            if matched:
                event = {key: row[key] for key in ("event_id", "@timestamp", "source_family", "source_ref",
                                                   "line_number", "severity", "code", "local_rank_info",
                                                   "node_uid", "physical_npu", "switch_uid", "port") if key in row}
                if row.get("switch_uid"):
                    link = evidence_link(binding)
                    if link:
                        event["link_id"] = link
                selected.append(event)
                break
        if len(selected) == 20:
            break
    return selected


def build_window(identity, scope, start, end, events, durations, topology_lookup, resource_samples=(), *,
                 native_resources=None, device_events=None, rank_progress=None, rank_details=None, rank_wait=None,
                 replay_cache=None):
    by_step = defaultdict(lambda: defaultdict(list))
    for event in events:
        if any(event.get(key) != value for key, value in scope.items()):
            raise ValueError("Elasticsearch event identity mismatch")
        observed = timestamp(event["@timestamp"])
        if not start < observed <= end:
            raise ValueError("Elasticsearch event outside query window")
        key = profile_identity(event)["step_id"]
        by_step[key][event["kind"]].append(event)

    target = identity["step_id"]
    if not by_step.get(target, {}).get("step"):
        return None, {"missing_target": True}
    healthy, steps, missing, conflicts = [], [], [], []
    topology = {}
    topology_missing = []
    incident_time = None
    used_times = set()
    timestamps = {}
    recovery = {}
    seen_recovery = False
    for key, kinds in sorted(by_step.items(), key=lambda pair: int(pair[0])):
        records = kinds["step"]
        if not records or any(other != records[0] for other in records[1:]):
            raise ValueError("missing or duplicate Elasticsearch Step")
        row = records[0]
        observed = timestamp(row["@timestamp"])
        if any(timestamp(event["@timestamp"]) != observed for kind in ("rank_phase", "collective", "execution_graph",
                                                                        "restart", "recovery_observation")
               for event in kinds[kind]):
            raise ValueError("Step evidence timestamp mismatch")
        millis = round(observed.timestamp() * 1000)
        if millis in used_times:
            raise ValueError("multiple Steps share the Prometheus sample timestamp")
        used_times.add(millis)
        duration = durations.get(millis)
        if row["completed"] is not True:
            duration = None
        elif duration is None:
            missing.append(key)
        elif row.get("duration_ms") is not None and not math.isclose(duration, row["duration_ms"], abs_tol=.001):
            conflicts.append(key)
            duration = None
        item = {field: row[field] for field in ("step_id", "stage", "config", "tokens")}
        item.update(duration_ms=duration, event_time=row["@timestamp"])
        for field in ("valid_tokens","workload_key","skipped","warmup","checkpoint","maintenance"):
            if field in row:
                item[field] = row[field]
        if duration is not None:
            timestamps[int(key)] = millis
        if row["baseline"] is True:
            if int(key) < int(target) and duration is not None and usable(item):
                healthy.append(item)
            continue
        if int(key) > int(target):
            for restart in kinds["restart"]:
                if restart.get("incident_step_id") == target:
                    if seen_recovery:
                        raise ValueError("duplicate recovery evidence")
                    seen_recovery = True
                    recovery = {field: restart[field] for field in (
                        "checkpoint_valid", "spare_capacity", "compatible_placement", "operator_approved",
                        "same_workload_verified") if field in restart}
                    if (duration is not None and recovery.get("same_workload_verified") is True
                            and restart.get("recovery_step_ms") == row.get("duration_ms")):
                        recovery["verified_recovery_step_ms"] = duration
            for observed_recovery in kinds["recovery_observation"]:
                target_row = by_step[target]["step"][0]
                if (scope["source"] == "synthetic" and observed_recovery.get("incident_step_id") == target
                        and observed_recovery.get("same_workload_verified") is True
                        and observed_recovery.get("source_ref") and duration is not None
                        and all(row[field] == target_row[field] for field in ("stage", "config", "tokens"))):
                    if seen_recovery:
                        raise ValueError("duplicate recovery evidence")
                    seen_recovery = True
                    recovery = {"same_workload_verified": True, "verified_recovery_step_ms": duration,
                                "observation_source": "live_fault_cleared",
                                "observation_ref": observed_recovery["source_ref"]}
            continue
        steps.append(item)
        if key != target:
            item["collectives"] = [{field: op[field] for field in COLLECTIVE_FIELDS if field in op}
                                   for op in kinds["collective"]]
            # Reuse main events. Bounded detail can supplement missing phases after screening.
            item["rank_phases"] = [{field: phase.get(field) for field in PHASE_FIELDS}
                                   for phase in kinds["rank_phase"] if phase.get("duration_ms") is not None]
            continue
        incident_time = observed
        expected_ranks = set(row["expected_ranks"])
        topology_ranks = expected_ranks
        screened_ranks = set()
        late_ranks = set()
        first = baseline({"healthy": healthy, "steps": steps}, step_key(target))
        slow_steps = first.get("diagnostic_steps", [])
        detail_steps = slow_steps[-3:]
        if "rank_layout" in row:
            if rank_progress and slow_steps:
                history = [sample for sample in healthy if bucket(sample) == bucket(item)]
                try:
                    series = rank_progress()
                    item["rank_screening"] = screen_ranks(row["rank_layout"], expected_ranks, history,
                                                          slow_steps, timestamps, series,
                                                          visualization=rank_wait is not None, pool_limit=BINDING_LIMIT)
                except OSError:
                    item["rank_screening"] = {"status": "backend_unavailable"}
                except (ValueError, KeyError, TypeError, OverflowError):
                    item["rank_screening"] = {"status": "invalid_evidence"}
                screening = item["rank_screening"]
                plot = screening.pop("visualization", None)
                if plot is not None:
                    try:
                        add_wait_comparison(plot, screening["shortlist"], row["rank_layout"],
                                            history, timestamps, series, rank_wait())
                    except OSError:
                        plot["wait_comparison"] = {"status": "backend_unavailable"}
                    except (ValueError, KeyError, TypeError, OverflowError):
                        plot["wait_comparison"] = {"status": "invalid_evidence"}
                    item["rank_visualization"] = plot
                pool = screening.get("shortlist", []) + screening.get("additional_candidates", [])
                screened_ranks = {entry["rank"] for entry in pool}
                # Reserve the two historical slots for an earlier pair when the
                # candidate no longer crosses the progress threshold on target.
                early = [entry["supporting_steps"][-2:] for entry in pool
                         if int(target) not in entry["supporting_steps"]]
                if early:
                    detail_steps = early[0] + [int(target)]
                shifted = {(group["role"], group["group_id"]) for group in screening.get("common_shifts", [])}
                item["common_shift_ranks"] = [r for group in row["rank_layout"]
                                              if (group["role"], group["group_id"]) in shifted
                                              for r in group["members"]]
                # A verified late arrival can identify which *existing* phases to read
                # even when this rank has no progress series. Never query waiters by delay.
                if "comparable_ranks" in screening and len(pool) < SHORTLIST_LIMIT:
                    for sample in kinds["collective"]:
                        op = collective_evidence(sample)
                        late_ranks.update(op.get("candidate_ranks", []))
                    late_ranks &= expected_ranks
                    late_ranks.difference_update(screened_ranks, item["common_shift_ranks"],
                                                 (phase["rank"] for phase in kinds["rank_phase"]))
            topology_ranks = screened_ranks | {phase["rank"] for phase in kinds["rank_phase"]}
            topology_ranks.update(p["rank"] for s in steps if int(s["step_id"]) in detail_steps[:-1]
                                  for p in s.get("rank_phases", []))
            for op in kinds["collective"]:
                topology_ranks.update(op.get("members", []))
            topology_ranks &= expected_ranks
        for rank in sorted(topology_ranks):
            result = topology_lookup(dict(identity, rank=str(rank), event_time=row["@timestamp"]))
            binding = result.get("binding", {})
            if result["status"] != "available" or binding.get("source") != scope["source"]:
                topology_missing.append(rank)
                continue
            topology[str(rank)] = binding
        if (screened_ranks or late_ranks) and rank_details:
            priority = different_nodes_first((entry["rank"] for entry in pool), topology)
            if late_ranks:
                spare = SHORTLIST_LIMIT - len(priority)
                priority.extend(different_nodes_first(sorted(late_ranks), topology)[:spare])
            screening["detail_ranks"] = sorted(priority[:SHORTLIST_LIMIT])
            try:
                selected = {str(n) for n in detail_steps}
                recent = {s["step_id"]: s for s in steps if s["step_id"] in selected}
                times = {key: timestamp(s["event_time"]) for key, s in recent.items()}
                pages = detail_pages.get() if replay_cache is None else replay_cache
                rotate = isinstance(pages, dict) and len(priority) > SHORTLIST_LIMIT
                cached, queried = [], set()
                if rotate:
                    # Any change to placement, incident, workload, ranking or main events resets paging.
                    context = [scope, identity, priority, topology, row, healthy, slow_steps,
                               [(k, recent[k]["event_time"], recent[k]["duration_ms"], by_step[k]["rank_phase"])
                                for k in recent]]
                    fingerprint = hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()
                    if pages.get("context") == fingerprint:
                        cached = pages["rows"]
                        queried.update(pages["queried"])
                    else:
                        pages.clear()
                    unseen = [r for r in priority if r not in queried]
                    present = {(p["rank"], p["step_id"]) for p in cached}
                    incomplete = [r for r in priority if r in queried and any((r, k) not in present for k in times)]
                    screening["detail_ranks"] = sorted((unseen + incomplete)[:SHORTLIST_LIMIT])
                page = screening["detail_ranks"]
                try:
                    details = rank_details(target, times, page) if page else []
                except OSError:
                    # A failed page is still outstanding. Retain independently validated pages.
                    screening["phase_detail"] = "backend_unavailable"
                    page, details = [], []
                known = {(key, phase["rank"], phase["phase"]) for key in recent
                         for phase in by_step[key]["rank_phase"]}
                if len(details) > 100:
                    raise ValueError("too many rank phase details")
                for phase in details:
                    key = phase["step_id"]
                    signature = key, phase["rank"], phase["phase"]
                    if (signature in known or key not in times or type(phase["rank"]) is not int
                            or phase["rank"] not in screening["detail_ranks"]
                            or timestamp(phase["@timestamp"]) != times[key]):
                        raise ValueError("ambiguous or misplaced rank phase detail")
                    known.add(signature)
                queried.update(page)
                if rotate:
                    cached = [p for p in cached if p["rank"] not in page]
                    if len(cached) + len(details) > 300:
                        raise ValueError("incident detail budget exceeded")
                    records = [{k: p.get(k) for k in (*PHASE_FIELDS, "step_id")} for p in cached + details]
                    if len(json.dumps(records).encode()) > 512 * 1024:
                        raise ValueError("incident detail cache too large")
                    pages.update(context=fingerprint, rows=records, queried=sorted(queried))
                screening["detail_unqueried"] = sorted(set(priority) - queried)
                screening["detail_missing"] = sorted(queried - {p["rank"] for p in cached + details})
                for phase in cached + details:
                    key = phase["step_id"]
                    if key == target:
                        kinds["rank_phase"].append(phase)
                    elif phase.get("duration_ms") is not None:
                        recent[key]["rank_phases"].append({field: phase.get(field) for field in PHASE_FIELDS})
                screening["detail_steps"] = sorted(times, key=int)
                screening["detail_records"] = len(details)
                screening.setdefault("phase_detail", "available" if details or cached else "no_matches")
            except OSError:
                screening["phase_detail"] = "backend_unavailable"
            except (ValueError, KeyError, TypeError, OverflowError):
                screening["phase_detail"] = "invalid_evidence"
        for phase in kinds["rank_phase"]:
            rank = phase["rank"]
            binding = topology.get(str(rank))
            if binding and any(field in phase and phase[field] != binding.get(field) for field in ASSET_FIELDS):
                topology_missing.append(rank)
                del topology[str(rank)]
        phase_ids = {(phase["rank"], phase["phase"]) for phase in kinds["rank_phase"]}
        identified = [(op["group_id"], op["sequence_id"]) for op in kinds["collective"]
                      if op.get("group_id") and op.get("sequence_id")]
        if len(phase_ids) != len(kinds["rank_phase"]) or len(set(identified)) != len(identified):
            raise ValueError("duplicate rank phase or collective")
        item["rank_phases"] = [{field: phase.get(field) for field in PHASE_FIELDS}
                               for phase in kinds["rank_phase"] if phase.get("duration_ms") is not None]
        item["collectives"] = [{field: op[field] for field in COLLECTIVE_FIELDS if field in op}
                               for op in kinds["collective"]]
        if len(kinds["execution_graph"]) > 1:
            raise ValueError("duplicate execution graph")
        if kinds["execution_graph"]:
            graph = kinds["execution_graph"][0]
            item["execution_graph"] = {field: graph[field] for field in ("verified_dependencies", "activities")}
    incident = next((row for row in steps if row["step_id"] == target), None)
    if incident is None:
        raise ValueError("requested Step is a baseline sample")
    anchors = [incident]
    if len(detail_steps) == 3:
        prior = next(s for s in steps if int(s["step_id"]) == detail_steps[-2])
        prior["common_shift_ranks"] = incident.get("common_shift_ranks", [])
        if prior.get("rank_phases"):
            anchors.append(prior)
    for anchor in anchors:
        anchor["resource_evidence"] = compare_resources(resource_samples, timestamps, healthy, anchor)
    if (native_resources or device_events) and incident["duration_ms"] is not None:
        ranks = {phase["rank"] for anchor in anchors for phase in anchor["rank_phases"] if phase["comparable"] is True
                 and phase["healthy_ms"] is not None and phase["duration_ms"] > 1.10 * phase["healthy_ms"]}
        screening = incident.get("rank_screening", {})
        for key in ("shortlist", "additional_candidates"):
            ranks.update(entry["rank"] for entry in screening.get(key, []))
        for sample in incident["collectives"]:
            collective = collective_evidence(sample)
            ranks.update(collective.get("affected_ranks", []))
            ranks.update(collective.get("candidate_ranks", []))
        priority = different_nodes_first(sorted(ranks), topology)
        bindings = [topology[str(rank)] for rank in priority if str(rank) in topology]
        bindings = [binding for binding in bindings if binding.get("node_uid") or binding.get("switch_uid")]
        if bindings:
            # Keep each fault query bounded, even when an entire job regresses at once.
            queried = bindings[:BINDING_LIMIT]
            incident["resource_omitted"] = len(bindings) - len(queried)
            with ThreadPoolExecutor(max_workers=2) as executor:
                native_lookup = executor.submit(native_resources, queried) if native_resources else None
                log_lookup = executor.submit(device_events, incident_time, queried) if device_events else None
                samples = native_lookup.result() if native_lookup else ()
                if log_lookup:
                    incident["resource_events"] = log_lookup.result()
            mapped = {(binding["node"], binding["physical_npu"]) for binding in queried} if native_resources else set()
            for anchor in anchors:
                native = compare_native_resources(samples, queried, timestamps, healthy, anchor)
                replaced = {(item["metric"], item["asset"]["node"]) for item in native
                            if item["phase"] in {"host", "data"}}
                anchor["resource_evidence"] = [
                    item for item in anchor["resource_evidence"]
                    if (item["metric"], item["asset"].get("node")) not in replaced
                    and not (item["phase"] == "compute"
                             and (item["asset"]["node"], item["asset"]["device"]) in mapped)
                ] + native
    return {"identity": identity, "source": scope["source"], "healthy": healthy, "steps": steps,
            "topology": topology, "recovery": recovery}, {
                "missing_duration_steps": missing, "conflicting_duration_steps": conflicts,
                "unverified_topology_ranks": topology_missing,
            }


def read_observed_window(prometheus, elasticsearch, index, metric, namespace, args, topology_lookup,
                         resource_prefix=None, device_event_index=DEVICE_EVENT_INDEX, lookback=LOOKBACK,
                         include_visualization=False, replay_cache=None):
    identity = profile_identity(args)
    if identity["namespace"] != namespace:
        raise PermissionError("window namespace is outside tool scope")
    end = timestamp(args["event_time"])
    if not prometheus or not elasticsearch:
        return {"status": "unconfigured"}
    start = end - lookback
    source = "synthetic" if identity["cluster_id"] == "synthetic-a3" else "customer_observed"
    scope = {key: identity[key] for key in IDENTITY[:-1]}
    scope["source"] = source
    try:
        events = fetch_events(elasticsearch.rstrip("/"), index, scope, start, end)
        durations = fetch_durations(prometheus.rstrip("/"), metric, scope, end, lookback)
        prefix = resource_prefix if resource_prefix is not None else ("sre_sim_" if source == "synthetic" else "sre_")
        samples, sample_status = [], "no_samples"
        try:
            samples = fetch_resource_samples(prometheus.rstrip("/"), prefix, scope, end)
            if samples:
                sample_status = "available"
        except OSError:
            sample_status = "backend_unavailable"
        except (ValueError, KeyError, TypeError, OverflowError):
            sample_status = "invalid_evidence"
        native_status = "not_applicable"
        log_status = "not_applicable"

        def native_resources(bindings):
            nonlocal native_status
            try:
                rows, native_status = fetch_native_resources(prometheus.rstrip("/"), identity["cluster_id"], end, bindings)
                return rows
            except OSError:
                native_status = "backend_unavailable"
            except (ValueError, KeyError, TypeError, OverflowError):
                native_status = "invalid_evidence"
            return []

        def device_events(incident, bindings):
            nonlocal log_status
            try:
                rows = fetch_device_events(elasticsearch.rstrip("/"), device_event_index, scope, incident, bindings)
                log_status = "available" if rows else "no_matches"
                return rows
            except OSError:
                log_status = "backend_unavailable"
            except (ValueError, KeyError, TypeError, OverflowError):
                log_status = "invalid_evidence"
            return []

        def rank_progress():
            selector = f"{prefix}rank_progress_seconds{{{scope_labels(scope)}}}"
            return fetch_series(prometheus.rstrip("/"), selector, scope, end, lookback=lookback)

        def rank_wait():
            selector = f"{prefix}rank_sync_wait_seconds{{{scope_labels(scope)}}}"
            return fetch_series(prometheus.rstrip("/"), selector, scope, end, lookback=lookback)

        def rank_details(step, observed, ranks):
            return fetch_rank_details(elasticsearch.rstrip("/"), index, scope, step, observed, ranks)

        window, coverage = build_window(identity, scope, start, end, events, durations, topology_lookup, samples,
                                        native_resources=native_resources, device_events=device_events,
                                        rank_progress=rank_progress, rank_details=rank_details,
                                        rank_wait=rank_wait if include_visualization else None, replay_cache=replay_cache)
        coverage["resource_telemetry"] = sample_status
        coverage["native_resource_telemetry"] = native_status
        coverage["device_events"] = log_status
        if window is None:
            return {"status": "not_found", "coverage": coverage}
        incident = next(row for row in window["steps"] if row["step_id"] == identity["step_id"])
        incident["telemetry_gaps"] = [key for key in ("resource_telemetry", "native_resource_telemetry", "device_events")
                                      if coverage[key] in {"backend_unavailable", "invalid_evidence", "partial"}]
        report = analyze_window(window)
        diagnosis = report["diagnosis"]
        screening = diagnosis.get("rank_screening")
        execution = {"tool": "analyze_fault_window", "source": "observed_window", "query_cutoff": end.isoformat(),
                     "stages": [
                         {"operation": "query_prometheus", "metric": metric, "sample_count": len(durations)},
                         {"operation": "query_elasticsearch", "index": index, "event_count": len(events)},
                         {"operation": "step_baseline", **report["baseline"]},
                     ]}
        if screening is not None:
            execution["stages"].append({
                "operation": "rank_progress_screening", "status": screening["status"],
                "method": "per-rank healthy median and same-role/group median and MAD",
                **{key: screening[key] for key in ("expected_ranks", "comparable_ranks", "incident_steps", "shortlist")
                   if key in screening},
            })
            if "phase_detail" in screening:
                execution["stages"].append({"operation": "targeted_rank_phase_query", "status": screening["phase_detail"]})
        execution["stages"].append({"operation": "historical_topology", "verified_bindings": len(window["topology"]),
                                    "unverified_ranks": coverage["unverified_topology_ranks"][:20]})
        if "node_scope" in diagnosis:
            nodes = diagnosis["node_scope"]
            execution["stages"].append({"operation": "node_scope", "status": nodes["status"],
                                        "review_node_uids": nodes["review_node_uids"],
                                        "incident_review_node_uids": nodes["incident_review_node_uids"],
                                        "coverage": nodes["coverage"]})
        result = {"status": "available", "coverage": coverage, "report": report, "execution": execution}
        if "rank_visualization" in incident:
            result["rank_visualization"] = incident["rank_visualization"]
        return result
    except OSError:
        return {"status": "backend_unavailable"}
    except (ValueError, KeyError, TypeError, OverflowError):
        return {"status": "invalid_evidence"}
