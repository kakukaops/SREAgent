"""Reconcile an independent, operator-scoped inventory with an authorized query plan."""
from collections import Counter, defaultdict

from . import batch, rules, site_mapping
from .inspection_catalog import catalog

# An inventory-only declaration does not prove that a mapping or numbered channel exists.
INVENTORY_CATALOG = {**{entry.name: entry for entry in catalog()}, **batch.METRICS}


def disconnected(name):
    return name not in batch.METRICS or batch.METRICS[name].status in {"仅模拟","候选接入"} or name.endswith("_X")


def identity(labels):
    return tuple(sorted((k, v) for k, v in labels.items() if k != "cluster_id"))


def expected(snapshot, scope):
    if not isinstance(snapshot, dict) or set(snapshot) != {
        "revision", "cluster_id", "source", "start_ms", "end_ms", "capabilities", "assets"
    }:
        raise ValueError("invalid inventory snapshot")
    if (not site_mapping.matches(site_mapping.REVISION, snapshot["revision"])
            or any(snapshot[k] != scope[k] for k in ("cluster_id", "source", "start_ms", "end_ms"))):
        raise ValueError("inventory revision or scope mismatch")
    profiles, assets = snapshot["capabilities"], snapshot["assets"]
    if not isinstance(profiles, dict) or not isinstance(assets, list) or not assets:
        raise ValueError("missing inventory or capabilities")
    groups = defaultdict(list)
    for asset in assets:
        if (not isinstance(asset, dict) or set(asset) != {"profile", "labels"}
                or not site_mapping.matches(site_mapping.REVISION, asset["profile"]) or asset["profile"] not in profiles):
            raise ValueError("invalid inventory profile")
        groups[asset["profile"]].append(asset["labels"])
    if set(groups) != set(profiles):
        raise ValueError("unused or missing device profile")
    result = {}
    for profile, rows in groups.items():
        names = profiles[profile]
        batch.validate_group(dict(cluster_id=scope["cluster_id"], source=scope["source"],
                                  start_ms=scope["start_ms"], end_ms=scope["end_ms"],
                                  batch_id=scope["inspection_id"], inventory=rows, metrics=names),
                             100000, len(INVENTORY_CATALOG), inventory_catalog=INVENTORY_CATALOG)
        for row in rows:
            key = identity(row)
            if key in result:
                raise ValueError("conflicting inventory profiles")
            result[key] = set(names)
    return result


def remove_planned(remaining, labels, names):
    applicable = remaining.get(identity(labels))
    if applicable is None or not applicable.issuperset(names):
        raise ValueError("query outside inventory, duplicate or inapplicable metric")
    applicable.difference_update(names)


def allocation(jobs, budget, site, fair, schedule=None):
    """Compute per-batch request slots once. Never spend a slot on an unmapped metric."""
    costs = [sum(site is None or n in site["metrics"] for n in names) for _, _, names in jobs["prom"]]
    if schedule:
        costs = [schedule.capacity(i, names) for i, (_, _, names) in enumerate(jobs["prom"])]
    slots = [0] * len(costs)
    left = budget.prom_requests
    for _ in range(batch.MAX_METRICS if fair else 1):
        for i, cost in enumerate(costs):
            count = min(left, cost - slots[i], 1 if fair else cost)
            slots[i] += count
            left -= count
            if not left:
                break
        if not left:
            break
    return {"prom": slots, "es": [int(i < budget.es_requests) for i in range(len(jobs["es"]))]}


def preview(plan, jobs, budget, site, snapshot, emit=None, schedule=None):
    """Emit compact per-target omissions only to a local operator, never to the model."""
    remaining = expected(snapshot, plan) if snapshot is not None else None
    slots = allocation(jobs, budget, site, remaining is not None, schedule)
    counts = Counter()

    def gap(reason, labels, names):
        counts[reason] += len(names)
        if emit:
            emit(dict(reason=reason, labels=labels, items=names))

    for index, ((keys, targets, names), limit) in enumerate(zip(jobs["prom"], slots["prom"])):
        mapped = [n for n in names if site is None or n in site["metrics"]]
        missing = [n for n in names if n not in mapped]
        blocked = schedule.blocked[index] if schedule else {}
        mapped = [n for n in mapped if n not in blocked]
        counts["planned_pairs"] += len(names) * len(targets)
        for target in targets:
            if remaining is not None:
                remove_planned(remaining, target, names)
            if missing:
                gap("unmapped", target, missing)
            for reason in set(blocked.values())-{"unmapped_metric"}:
                disabled = [n for n in names if n not in missing and blocked.get(n) == reason]
                if disabled:
                    gap(reason, target, disabled)
            if limit < len(mapped):
                gap("over_budget", target, mapped[limit:])
    for (field, targets), limit in zip(jobs["es"], slots["es"]):
        if not limit or (site and site["logs"] is None) or (schedule and schedule.router.no_es):
            for target in targets:
                gap("logs_unmapped" if (schedule and schedule.router.no_es) or (site and site["logs"] is None) else "logs_over_budget", target, [field])
    if remaining is not None:
        for key, names in remaining.items():
            if names:
                gap("unplanned", dict(key), sorted(names))
                unavailable = sum(disconnected(name) for name in names)
                if unavailable:
                    counts["not_connected"] += unavailable
        counts["expected_pairs"] = counts["planned_pairs"] + counts["unplanned"]
        counts["revision"] = snapshot["revision"]
    return dict(counts)


def outcome(metric, resource):
    """A negative result only applies to the evaluated samples of an explicit rule."""
    if resource["status"] != "observed":
        return resource["status"]
    rule = resource.get("rule")
    if not rule:
        return "no_rule"
    if rule["status"] == "signal":
        return "signal"
    if metric["query_status"] != "complete" or rule["status"] == "unknown":
        return "unknown"
    if metric["metric"] in rules.HEALTH | rules.ERRORS:
        return "normal_samples"
    return "observed"
