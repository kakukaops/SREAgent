"""Bounded, read-only fleet inspection of one explicit inventory and incident window."""
import argparse
import json
import os
import time
import threading
from urllib.error import HTTPError
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

from .workload import Allocation
from .domains.planner import Schedule
from itertools import chain
from . import references, baseline, batch, events, inventory, log_evidence, policy, rules, site_mapping, vendor_rules, catalog_checks


@dataclass(frozen=True)
class Budget:
    size: int = 128
    prom_workers: int = 2
    es_workers: int = 1
    prom_requests: int = 512
    es_requests: int = 64
    seconds: float = 60.0
    retry_requests: int = 0
    log_pages: int = 1

    def __post_init__(self):
        if type(self.log_pages) is not int or not 1 <= self.log_pages <= 5:
            raise ValueError("invalid log page budget")
        if type(self.retry_requests) is not int or not 0 <= self.retry_requests <= 64:
            raise ValueError("invalid retry budget")
        for key, limit in (("size", batch.MAX_TARGETS), ("prom_workers", 8), ("es_workers", 4),
                           ("prom_requests", 10000), ("es_requests", 10000)):
            value = getattr(self, key)
            if type(value) is not int or not 1 <= value <= limit:
                raise ValueError(f"invalid {key} budget")
        if type(self.seconds) not in (int, float) or not 0 < self.seconds <= 3600:
            raise ValueError("invalid time budget")


def chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i:i+size]


def slices(keys, targets, size):
    """Choose a single variable label minimizing the number of exact slices."""
    def cost(variable):
        counts = Counter(tuple(row[k] for k in keys if k != variable) for row in targets)
        return sum((n + size - 1) // size for n in counts.values())

    variable = min(keys[1:], key=cost)
    partitions = defaultdict(list)
    for row in targets:
        partitions[tuple(row[k] for k in keys if k != variable)].append(row)
    for key in sorted(partitions):
        yield from chunks(sorted(partitions[key], key=lambda row: row[variable]), size)


def metric_groups(names, faultdiag=False):
    """Keep requested rule dependencies together without adding unrequested queries."""
    if len(names) <= batch.MAX_METRICS:
        yield names
        return
    units = {name: cohort for cohort in rules.COHORTS for name in cohort}
    clock_pair = (catalog_checks.STEP_DURATION,catalog_checks.LAST_STEP)
    units.update(dict.fromkeys(clock_pair, clock_pair))
    if faultdiag and vendor_rules.FREQ in names:
        units.update(dict.fromkeys(vendor_rules.INPUTS, vendor_rules.INPUTS))
    elif vendor_rules.FREQ in names and vendor_rules.UTIL in names:
        pair = (vendor_rules.FREQ, vendor_rules.UTIL)
        units.update(dict.fromkeys(pair, pair))
    pending, current = set(names), []
    for name in names:
        if name not in pending:
            continue
        unit = [m for m in names if m in units.get(name, (name,))]
        if len(current) + len(unit) > batch.MAX_METRICS:
            yield current
            current = []
        current.extend(unit)
        pending.difference_update(unit)
    if current:
        yield current


def prepare(plan, size):
    """Validate every group before accessing either backend."""
    required = {"inspection_id", "cluster_id", "source", "start_ms", "end_ms", "groups"}
    if not isinstance(plan, dict) or (set(plan) - {"vdie_id_scope", "max_gap_ms", "network_inventory", "baseline", "reference_groups", "diagnostic_refs", "policy", "faultdiag", "progress_limit_ms"}) != required:
        raise ValueError("invalid fleet plan")
    log_evidence.validate_refs(plan)
    scope = plan.get("vdie_id_scope", "node")
    if scope not in ("node", "cluster"):
        raise ValueError("vdie_id_scope must be node or cluster")
    if "max_gap_ms" in plan and (type(plan["max_gap_ms"]) is not int or plan["max_gap_ms"] <= 0):
        raise ValueError("invalid sample gap")
    groups = plan["groups"]
    if not isinstance(groups, list) or not groups:
        raise ValueError("expected inventory groups")
    base = {k: plan[k] for k in ("cluster_id", "source", "start_ms", "end_ms")}
    base["batch_id"] = plan["inspection_id"]
    if "progress_limit_ms" in plan:
        if type(plan["progress_limit_ms"]) is not int or plan["progress_limit_ms"] <= 0:
            raise ValueError("invalid progress limit")
    owners = {}
    devices, entities = defaultdict(set), defaultdict(set)
    jobs = {"prom": [], "es": []}
    requested = {}
    for group in groups:
        if not isinstance(group, dict) or set(group) != {"inventory", "metrics"}:
            raise ValueError("each group requires inventory and metrics only")
        keys, targets = batch.validate_group(dict(base, **group), 100000, len(batch.METRICS))
        field = next((k for k in ("node_uid","switch_uid") if k in keys), None)
        unique = scope == "cluster" and keys == ["cluster_id", "node_uid", "vdie_id"]
        for row in targets:
            if unique and owners.setdefault(row["vdie_id"], row["node_uid"]) != row["node_uid"]:
                raise ValueError("conflicting node bindings for cluster-scoped vdie_id")
            identity = tuple(sorted(row.items()))
            if devices[identity].intersection(group["metrics"]):
                raise ValueError("duplicate target/metric across groups")
            devices[identity].update(group["metrics"])
            if field:
                entities[field].add(row[field])
            requested.setdefault(identity, (keys, row, []))[2].extend(group["metrics"])

    # Join by exact device identity BEFORE slicing. Keep only that device's
    # requested metrics and their declared priority, never a Cartesian product.
    if "progress_limit_ms" in plan:
        base["progress_limit_ms"] = plan["progress_limit_ms"]
    if "faultdiag" in plan:
        vendor_rules.validate(plan, devices)
        base["faultdiag"] = plan["faultdiag"]
    layouts = defaultdict(list)
    for keys, row, names in requested.values():
        index = next((catalog_checks.INDEXED[n] for n in names if n in catalog_checks.INDEXED), None)
        layouts[tuple(keys), tuple(names), row.get(index)].append(row)
    for (schema, metrics, _), targets in layouts.items():
        keys = list(schema)
        unique = scope == "cluster" and keys == ["cluster_id", "node_uid", "vdie_id"]
        # A declared cluster-unique Die ID is an exact key. Keep node_uid in the
        # full identity for response validation, never use two independent regexes.
        partitions = (chunks(sorted(targets, key=lambda row: row["vdie_id"]), size)
                      if unique else slices(keys, targets, size))
        for part in partitions:
            for names in metric_groups(list(metrics), "faultdiag" in plan):
                jobs["prom"].append((keys, part, names))
    for field in sorted(entities):
        for names in chunks(sorted(entities[field]), size):
            jobs["es"].append((field, [{field: name} for name in names]))
    if "policy" in plan:
        policy.validate(plan["policy"], devices, plan.get("max_gap_ms"))
        base["policy"] = plan["policy"]
    base["_links"] = events.bindings(plan, devices)
    if plan.get("network_inventory", {}).get("rail_pairs") and not plan.get("max_gap_ms"):
        raise ValueError("rail correlation needs bounded sample gaps")
    base["_comparison"] = baseline.prepare(plan, devices)
    if "reference_groups" in plan:
        base["_references"] = references.prepare(plan, devices, size, slices)
    base.update(vdie_id_scope=scope, max_gap_ms=plan.get("max_gap_ms"))
    return base, jobs, len(devices), {k: len(v) for k, v in entities.items()}


class RetryFetch:
    """One retry per transient transport failure, within unused source quotas."""
    def __init__(self, fetch, jobs, site, budget, deadline):
        self.fetch = fetch
        self.deadline = deadline
        self.limit = budget.retry_requests
        planned = site_mapping.request_counts(jobs, site)
        self.spare = {"prom": budget.prom_requests - planned["prom"], "es": budget.es_requests - planned["es"]}
        self.lock = threading.Lock()
        self.retries = Counter()
        self.pages = 0

    def without_retry(self, *args):
        return self.fetch(*args)

    def reserve_page(self):
        with self.lock:
            if self.spare["es"] < 1 or time.monotonic() >= self.deadline:
                return False
            self.spare["es"] -= 1
            self.pages += 1
            return True

    def __call__(self, source, path, fields, timeout):
        try:
            return self.fetch(source, path, fields, timeout)
        except OSError as error:
            if isinstance(error, HTTPError) and error.code not in (502, 503, 504):
                raise
            with self.lock:
                if self.limit <= 0 or self.spare[source] <= 0 or self.deadline - time.monotonic() <= 0.1:
                    raise
                self.limit -= 1
                self.spare[source] -= 1
            time.sleep(0.1)
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise
            with self.lock:
                self.retries[source] += 1
            return self.fetch(source, path, fields, min(timeout, remaining))


def execute(base, jobs, budget, fetch, trusted_prom, deadline):
    """At most one in-flight request per worker. No unbounded future queue."""
    schedule = base.get("_schedule")

    def run(source, index, job, allowance):
        ref = f"{source}-{index:06d}"
        if source == "prom":
            keys, targets, names = job
            result = dict(ref=ref, source=source)

            def capture(raw, reports):
                result["_events"] = events.collect(raw, reports)

            result["metrics"] = batch.read_metrics(dict(base, metrics=names, _blocked=schedule.blocked[index-1] if schedule else {}), keys, targets, fetch,
                                                   trusted_prom, deadline, allowance, capture=capture)
            return result
        field, targets = job
        if schedule and schedule.router.no_es:
            logs = dict(scope=field, query_status="not_queried", reason="not_connected", events=[])
        elif allowance or ("_site" in base and base["_site"]["logs"] is None):
            logs = batch.read_logs(base, field, targets, fetch, deadline, pages=budget.log_pages)
        else:
            logs = dict(scope=field, query_status="not_queried", reason="request_limit", events=[])
        return dict(ref=ref, source=source, targets=targets, logs=logs)

    slots = inventory.allocation(jobs, budget, base.get("_site"), "snapshot" in base, schedule)
    workers = {"prom": budget.prom_workers, "es": budget.es_workers}
    pending = {}
    queues = {k: iter(enumerate(v, 1)) for k, v in jobs.items()}

    def submit(source):
        entry = next(queues[source], None)
        if entry is None:
            return
        index, job = entry
        allowance = slots[source][index - 1]
        pending[pool.submit(run, source, index, job, allowance)] = source

    with ThreadPoolExecutor(max_workers=sum(workers.values())) as pool:
        for source, count in workers.items():
            for _ in range(count):
                submit(source)
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                source = pending.pop(future)
                yield future.result()
                submit(source)


def inspect_fleet(plan, *, budget=Budget(), fetch=batch.post, trusted_prom=False, emit=None, namespace=None, site=None, snapshot=None, workload=None, until=None, registration=None):
    if type(trusted_prom) is not bool:
        raise ValueError("invalid query policy")
    plan = policy.resolve(plan)
    deadline = time.monotonic() + budget.seconds
    if until is not None:
        deadline = min(deadline, until)
    base, jobs, targets, entities = prepare(plan, budget.size)
    schedule = Schedule(registration, jobs) if registration is not None else None
    if site is not None:
        site_mapping.validate(site, jobs, plan)
        base["mapping_revision"] = site["revision"]
    audit = None
    if snapshot is not None:
        audit = inventory.preview(plan, jobs, budget, site, snapshot, schedule=schedule)
        base["snapshot"] = snapshot
    automatic = base.pop("_references", None)
    primary_fetch = fetch
    if budget.retry_requests or budget.log_pages > 1:
        fetch = RetryFetch(fetch, jobs, site, budget, deadline)
    allocation = None
    if workload is not None:
        allocation = Allocation(plan, namespace, snapshot, workload, base["_links"])
        base["workload"] = workload
        if "network_inventory" in plan:
            base["network_inventory"] = plan["network_inventory"]
    index = events.EventIndex(plan, base.pop("_links"))
    if namespace is not None:
        base["namespace"] = namespace
    comparison = base.pop("_comparison")
    if comparison:
        base.update(baseline_metrics=sorted(comparison.metrics), baseline_period_ms=comparison.period,
                    baseline_revision=comparison.spec["revision"])
    states = {"prom": Counter(), "es": Counter()}
    pairs, reasons = Counter(), Counter()
    nodes = defaultdict(list)
    log_ids, health_nodes = set(), set()
    rule_status = Counter()
    correlated = 0
    checks = policy.Index(plan["policy"]) if "policy" in plan else None
    outcomes = Counter()
    complete = not audit or not audit.get("unplanned")
    if emit:
        emit(dict(kind="plan", inspection_id=plan["inspection_id"], budget=vars(budget),
                  verified_prom=trusted_prom, **{k: v for k, v in base.items() if k != "batch_id"}))
    if comparison:
        # Only verified current assignments may support frequency thresholds.
        base["_active"] = {key for key, (member, _) in comparison.members.items()
                           if member["active"] and member["valid_from_ms"] <= base["start_ms"]
                           and base["end_ms"] < member["valid_to_ms"]}
        if comparison.members:
            base["_excluded"] = comparison.members.keys() - base["_active"]
    if automatic:
        base["_references"] = automatic
    if site is not None:
        base["_site"] = site  # Internal configuration never goes into the model context.
    if schedule:
        base["_schedule"] = schedule
    for result in execute(base, jobs, budget, fetch, trusted_prom, deadline):
        source = result["source"]
        if source == "prom":
            index.add(result["ref"], result.pop("_events"))
        else:
            index.add_logs(result["ref"], result["logs"])
        for entry in result["metrics"] if source == "prom" else [result["logs"]]:
            status = entry["query_status"]
            states[source][status] += 1
            if status != "complete" or not entry.get("complete", True):
                complete = False
            if entry["reason"]:
                reasons.update(entry["reason"].split(","))
            if source == "es":
                for event in entry["events"]:
                    if event["id"] in log_ids:
                        complete = False
                        reasons["duplicate_log_id"] += 1
                    log_ids.add(event["id"])
            else:
                if comparison:
                    comparison.collect(result["ref"], entry)
                if automatic:
                    automatic.collect(result["ref"], entry)
                index.add_codes(result["ref"], entry)
                pairs.update(entry["counts"])
                for resource in entry["resources"]:
                    if checks:
                        checks.add(result["ref"], entry, resource)
                    if audit:
                        outcomes[inventory.outcome(entry, resource)] += 1
                    if "rule" in resource:
                        rule_status[resource["rule"]["status"]] += 1
                for signal in entry["signals"]:
                    uid = signal["labels"]["node_uid"]
                    if entry["metric"] in rules.HEALTH:
                        health_nodes.add(uid)
                    if signal["evidence"].get("correlations"):
                        correlated += 1
                    nodes[uid].append(dict(ref=result["ref"], **signal))
        if emit:
            emit(dict(kind="batch", **result))

    summary = {k: plan[k] for k in ("inspection_id", "cluster_id", "source", "start_ms", "end_ms")}
    if site is not None:
        summary["mapping_revision"] = site["revision"]
    if audit:
        if sum(outcomes.values()) != audit["planned_pairs"]:
            raise ValueError("inventory accounting mismatch")
        summary.update(inventory=audit, sample_outcomes=outcomes)
    if checks:
        summary["policy"] = checks.summary()
    if budget.log_pages > 1:
        summary["additional_log_pages"] = fetch.pages
    if budget.retry_requests:
        summary["retry_requests"] = dict(fetch.retries)
    summary.update(coverage="complete" if complete else "partial", targets=targets, entities=entities,
                   batches={k: len(v) for k, v in jobs.items()}, queries=states,
                   target_metric_pairs=pairs, unique_log_refs=len(log_ids),
                   issues=dict(sorted(reasons.items())), health_signal_nodes=len(health_nodes),
                   signal_nodes=len(nodes), rule_status=rule_status, correlated_targets=correlated,
                   examples=[], omitted_nodes=len(nodes))
    event_refs = index.finish(summary, emit, allocation)
    if allocation:
        summary["workload"] = allocation.summary()
    if comparison or automatic:
        supplied = comparison.records() if comparison else ()
        queried = ()
        if automatic:
            remaining = budget.prom_requests - site_mapping.request_counts(jobs,site)["prom"]
            remaining -= summary.get("retry_requests",{}).get("prom",0)
            queried = automatic.records(base,primary_fetch,trusted_prom,deadline,remaining)
        baseline.publish(chain(supplied,queried),summary,emit)
        if automatic:
            summary["baseline"].update(history_requests=automatic.requests,history_request_cap=automatic.cost)
    # Keep stable examples and all evidence in the detailed output regardless of completion order.
    room = True
    for uid in sorted(nodes):
        evidence = sorted(nodes[uid], key=lambda r: (not bool(r["evidence"].get("correlations")), r["ref"], r["metric"], r["labels"]["vdie_id"]))
        if emit:
            emit(dict(kind="node", node_uid=uid, evidence=evidence))
        if not room:
            continue
        first = evidence[0]
        summary["examples"].append(dict(node_uid=uid, pairs=len(evidence), ref=first["ref"], event_ref=event_refs[uid, first["timestamp_ms"]],
                                        metric=first["metric"], timestamp_ms=first["timestamp_ms"], reason=first["reason"]))
        if allocation:
            marks = index.nodes[uid, first["timestamp_ms"]]
            match = next(m for m in marks if m["metric"] == first["metric"] and m["labels"] == first["labels"])
            summary["examples"][-1]["allocation_status"] = match["allocation"]["status"]
        summary["omitted_nodes"] -= 1
        if len(batch.encode(summary)) > batch.SUMMARY_BYTES:
            room = False
            summary["examples"].pop()
            summary["omitted_nodes"] += 1
    if len(batch.encode(summary)) > batch.SUMMARY_BYTES:
        raise ValueError("summary metadata exceeded byte limit")
    if emit:
        emit(dict(kind="summary", **summary))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--verified-prom-completeness", action="store_true",
                        help="Only after independent backend completeness checks")
    for key, value in vars(Budget()).items():
        parser.add_argument("--" + key.replace("_", "-"), type=type(value), default=value)
    args = parser.parse_args()
    budget = Budget(**{k: getattr(args, k) for k in vars(Budget())})
    plan = json.loads(args.plan.read_text())
    with os.fdopen(os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        summary = inspect_fleet(plan, budget=budget, trusted_prom=args.verified_prom_completeness,
                                emit=lambda row: out.write(batch.encode(row) + b"\n"))
    print(batch.encode(summary).decode())


if __name__ == "__main__":
    main()
