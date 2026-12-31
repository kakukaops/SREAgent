"""Reusable built-in checks and versioned site overrides. Candidates require review."""
from collections import Counter, defaultdict
import math

from modules.observability.src.metric_names import SWITCH_OPTICAL
from modules.observability.src.npu_metric_catalog import BY_KEY
from . import baseline, batch, rules, rule_library as lib, catalog_checks as checks

RATIO = set(rules.RATIOS) | rules.PRESSURE | rules.THROUGHPUT
FLAGS = {rules.PRESENT, BY_KEY["ecc_enabled"].official}
COUNTS = {BY_KEY[k].official for k in ("ecc_single_current", "ecc_double_current",
                                      "ecc_single_pages", "ecc_double_pages")}
HOST_DELTAS = lib.names("delta")
DELTAS = (rules.NPU_COUNTERS - rules.ERRORS - RATIO) | {rules.SWITCH_COUNTER}
GAUGES = (set(baseline.DIRECTION) | FLAGS | set(rules.OPTICAL) |
          {BY_KEY[k].official for k in ("processes", "voltage", "hbm_total_mb", "hbm_used_mb", "hbm_util")}
          | {SWITCH_OPTICAL, lib.READONLY} | lib.names("gauge"))
# Optional site limits on raw gauges. Do not test rates against the raw counters.
GAUGES |= {n for n, spec in checks.CHECKS.items() if spec.method in {"high", "low", "both"}}
PERCENT = baseline.PERCENT | {BY_KEY["hbm_util"].official}
BINARY = FLAGS | {lib.READONLY}
DEPENDENCIES = {rules.HBM_USED: rules.HBM_TOTAL, **{k: rules.PRESENT for k in rules.OPTICAL}}


# Physical boundary checks and positive increments are review candidates only.
# No site-specific normal operating range is inferred from synthetic examples.
LIBRARY_VERSION = "builtin-v2"
BUILTIN = {
    **{name: dict(op="gt", limit=0, consecutive=1)
       for name in HOST_DELTAS | COUNTS | {rules.SWITCH_COUNTER}},
    **{name: dict(op="ge", limit=1, consecutive=1) for name in rules.PRESSURE | {rules.CFS}},
    "node_filesystem_avail_bytes": dict(op="le", limit=0, consecutive=1),
    rules.HBM_USED: dict(op="ge", limit=100, consecutive=1),
}
SUPPORTED = (RATIO | GAUGES | COUNTS | DELTAS | HOST_DELTAS) - {checks.STEP_DURATION}


def _id(value):
    return isinstance(value, str) and batch.ID.fullmatch(value)


def validate(spec, devices, gap):
    if (not isinstance(spec, dict) or not {"revision"} <= set(spec) <= {"revision", "thresholds", "storage", "knowledge", "alert_rules"}
            or not _id(spec["revision"])):
        raise ValueError("invalid policy revision or fields")
    thresholds = spec.get("thresholds", {})
    if not isinstance(thresholds, dict) or (thresholds and not gap):
        raise ValueError("thresholds require max_gap_ms")
    names = set().union(*devices.values())
    for name, rule in thresholds.items():
        if (name not in names or name not in SUPPORTED
                or not isinstance(rule, dict) or set(rule) != {"op", "limit", "consecutive"}
                or rule["op"] not in ("gt", "ge", "lt", "le", "ne")
                or type(rule["limit"]) not in (int, float) or not -1e100 < rule["limit"] < 1e100
                or (name not in checks.SIGNED and rule["limit"] < 0)
                or (name in BINARY and (rule["op"] != "ne" or rule["limit"] not in (0, 1)))
                or (name in PERCENT | {rules.HBM_USED} and rule["limit"] > 100)
                or ((name == rules.CFS or name in rules.PRESSURE or name in checks.RATIOS) and rule["limit"] > 1)
                or type(rule["consecutive"]) is not int or not 1 <= rule["consecutive"] <= 100
                or (name in RATIO | COUNTS | DELTAS | HOST_DELTAS and rule["consecutive"] != 1)):
            raise ValueError("invalid or inapplicable threshold")
    mappings = spec.get("alert_rules", {})
    if not isinstance(mappings, dict) or not set(mappings) <= names:
        raise ValueError("unregistered alert metric")
    for bindings in mappings.values():
        if not isinstance(bindings, list) or not 1 <= len(bindings) <= 32:
            raise ValueError("expected applicable alert rules")
        seen = set()
        for binding in bindings:
            if (not isinstance(binding, dict) or set(binding) != {"source", "rule_id"}
                    or not _id(binding["source"]) or type(binding["rule_id"]) is not int
                    or not 0 < binding["rule_id"] < 2**63):
                raise ValueError("invalid alert rule binding")
            key = binding["source"], binding["rule_id"]
            if key in seen:
                raise ValueError("duplicate alert rule binding")
            seen.add(key)
    storage = spec.get("storage", [])
    if not isinstance(storage, list):
        raise ValueError("invalid storage bindings")
    seen = set()
    disks = {(dict(key)["node_uid"], dict(key)["device"]) for key, metrics in devices.items()
             if {rules.READ_TIME, rules.READS} <= metrics}
    for binding in storage:
        if (not isinstance(binding, dict) or set(binding) != {"node_uid", "device", "backend", "source_ref"}
                or not all(_id(v) for v in binding.values()) or rules.READ_TIME not in thresholds
                or thresholds[rules.READ_TIME]["op"] not in ("gt", "ge")):
            raise ValueError("storage requires a read latency threshold and source")
        key = binding["node_uid"], binding["device"]
        if key in seen or key not in disks:
            raise ValueError("ambiguous or unregistered disk")
        seen.add(key)
    knowledge = spec.get("knowledge", [])
    if not isinstance(knowledge, list):
        raise ValueError("invalid knowledge entries")
    seen = set()
    for item in knowledge:
        if (not isinstance(item, dict) or set(item) != {"code_family", "code", "product_version", "check"}
                or not all(_id(item[k]) for k in ("code_family", "code", "product_version"))
                or item["code_family"] == "unclassified" or not isinstance(item["check"], str)
                or not item["check"].strip() or len(item["check"].encode()) > 512):
            raise ValueError("invalid knowledge entry")
        key = code_key(item)
        if key in seen:
            raise ValueError("duplicate knowledge entry")
        seen.add(key)


def code_key(item):
    return item["code_family"], item["code"], item["product_version"]


def codes(row):
    if row.get("codes"):
        return [(v["code_family"], v["code"]) for v in row["codes"]]
    return [(row.get("code_family", "unclassified"), row["code"])] if row.get("code") else []


def threshold(rule, name, resource, complete, gap, end, support=None, *, active=False):
    """Use only final consecutive gauge readings or a validated interval ratio."""
    result = dict(rule, status="unknown")
    if not complete:
        return dict(result, reason="unverified_query")
    if name in RATIO | DELTAS | HOST_DELTAS:
        base = resource.get("rule", {})
        evidence = base.get("evidence", {})
        field = "ratio" if name in RATIO else "delta"
        if base.get("status") != "observed" or field not in evidence:
            return dict(result, reason=base.get("reason", "missing_ratio"))
        values = [evidence[field]]
        result["basis"] = evidence.get("unit", field)
        start, last = evidence["first_ms"], evidence["last_ms"]
    elif name in COUNTS:
        if resource.get("sample_count", 0) < 2:
            return dict(result, reason="insufficient_points")
        if resource.get("_counter_issue"):
            return dict(result, reason=resource["_counter_issue"])
        start, last = resource["first_sample_ms"], resource["last_sample_ms"]
        values = [resource["last_value"] - resource["first_value"]]
        result["basis"] = "delta"
    else:
        points = resource.get("_tail", [])[-rule["consecutive"]:]
        if len(points) < rule["consecutive"]:
            return dict(result, reason="insufficient_points")
        if any(b[0] - a[0] > gap for a, b in zip(points, points[1:])):
            return dict(result, reason="sample_gap")
        values = [v for _, v in points]
        start, last = points[0][0], points[-1][0]
        if name == lib.FREQUENCY:
            if not active:
                return dict(result, reason="load_unverified")
            if any(v <= 0 for v in values):
                return dict(result, reason="invalid_frequency")
        if name == lib.TOTAL and any(v <= 0 for v in values):
            return dict(result, reason="invalid_capacity")
        if name == lib.IO_NOW and any(not v.is_integer() for v in values):
            return dict(result, reason="invalid_io_count")
        if name in BINARY and any(v not in (0, 1) for v in values):
            return dict(result, reason="invalid_state")
        if name == BY_KEY["processes"].official and any(not v.is_integer() for v in values):
            return dict(result, reason="invalid_process_count")
        if name == rules.HBM_TOTAL and any(v <= 0 for v in values):
            return dict(result, reason="invalid_capacity")
        if name in DEPENDENCIES:
            ref = (support or [])[-len(points):]
            if not ref or [p[0] for p in ref] != [p[0] for p in points]:
                return dict(result, reason="missing_or_unaligned_support")
            if name == rules.HBM_USED:
                if any(cap <= 0 or used < 0 or used > cap for used, (_, cap) in zip(values, ref)):
                    return dict(result, reason="inconsistent_capacity")
                if len({cap for _, cap in ref}) != 1:
                    return dict(result, reason="capacity_changed")
                values = [100 * used / cap for used, (_, cap) in zip(values, ref)]
                result["basis"] = "used_percent"
            elif any(v != 1 for _, v in ref):
                return dict(result, reason="module_not_confirmed_present")
    if end - last > gap:
        return dict(result, reason="stale_sample")
    if any(not math.isfinite(v) or (name not in checks.SIGNED and v < 0) or (name in PERCENT and v > 100)
           or (name in checks.RATIOS and v > 1) for v in values):
        return dict(result, reason="invalid_value")
    limit = rule["limit"]
    def exceeds(v):
        return {"gt": v > limit, "ge": v >= limit, "lt": v < limit, "le": v <= limit, "ne": v != limit}[rule["op"]]
    return dict(result, status="candidate" if all(map(exceeds, values)) else "not_met",
                first_ms=start, last_ms=last, value=values[-1], minimum=min(values), maximum=max(values))


class Index:
    def __init__(self, spec):
        self.spec = spec
        self.disks = {(b["node_uid"], b["device"]): b for b in spec.get("storage", [])}
        self.shared = defaultdict(set)
        self.counts = Counter()
        self.example = None
        self.offsets = Counter()

    def add(self, ref, entry, row):
        position = self.offsets[ref]
        self.offsets[ref] += 1
        verdict = row.get("threshold")
        if not verdict:
            return
        self.counts[verdict["status"]] += 1
        if verdict["status"] != "candidate":
            return
        labels = row["labels"]
        key = (ref, position)
        if self.example is None or key < self.example:
            self.example = key
        if entry["metric"] == rules.READ_TIME:
            disk = self.disks.get((labels["node_uid"], labels["device"]))
            if disk:
                self.shared[disk["backend"], verdict["first_ms"], verdict["last_ms"]].add(labels["node_uid"])

    def summary(self):
        domains = [k for k, nodes in self.shared.items() if len(nodes) > 1]
        result = dict(revision=self.spec["revision"], counts=dict(self.counts), shared_storage_windows=len(domains))
        if domains:
            result["backend_example"] = min(domains)[0]
        if self.example:
            result["example_ref"], result["example_position"] = self.example
        return result

def resolve(plan, site=None):
    """Materialize only already planned metrics. Explicit plan > site > built-in."""
    if not isinstance(plan, dict) or not plan.get("max_gap_ms") or not isinstance(plan.get("groups"), list):
        return plan
    spec = plan.get("policy", {})
    if not isinstance(spec, dict) or not isinstance(spec.get("thresholds", {}), dict):
        raise ValueError("invalid policy")
    if any(not isinstance(g, dict) or not isinstance(g.get("metrics"), list) for g in plan["groups"]):
        raise ValueError("invalid metric groups")
    names = {name for group in plan["groups"] for name in group["metrics"] if isinstance(name, str)}
    shared = (site or {}).get("thresholds", {})
    inherited = {k: dict(v) for k,v in {**BUILTIN, **shared}.items()
                 if k in names and k not in spec.get("thresholds", {})}
    if not inherited:
        return plan
    if "policy" not in plan:
        spec = dict(revision=site["revision"] if inherited.keys() & shared.keys() else LIBRARY_VERSION)
    return dict(plan, policy=dict(spec, thresholds={**inherited, **spec.get("thresholds", {})}))


def validate_site(site):
    if not isinstance(site, dict) or set(site) != {"revision","thresholds"}:
        raise ValueError("invalid site policy")
    validate(site, {(): SUPPORTED}, True)
