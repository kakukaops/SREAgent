"""Operator-defined mappings for one registered plan. No executable queries or URLs."""
import math
import re

from . import log_evidence, rules, rule_library

LABEL = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]{0,126}")
METRIC = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]{0,126}")
FIELD = re.compile(r"[a-zA-Z_@][a-zA-Z0-9_-]{0,126}")
INDEX = re.compile(r"[a-z0-9][a-z0-9_-]{0,126}")
REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value)


def validate(config, jobs, plan=None, workflow=None):
    """Check all identity fields. Missing metrics stay in the coverage denominator."""
    if not isinstance(config, dict) or set(config)-{"node_aliases"} != {"revision", "labels", "metrics", "logs"}:
        raise ValueError("invalid site mapping")
    if not matches(REVISION, config["revision"]):
        raise ValueError("invalid mapping revision")
    labels = config["labels"]
    keys = {"source"} | {key for identity, _, _ in jobs["prom"] for key in identity}
    if (not isinstance(labels, dict) or set(labels) != keys
            or any(not matches(LABEL, v) or v.startswith("__") for v in labels.values())
            or len(set(labels.values())) != len(labels)):
        raise ValueError("missing, ambiguous or invalid site labels")

    if "node_aliases" in config:
        aliases = config["node_aliases"]
        if not plan or not isinstance(aliases,dict) or set(aliases)!={"from_ms","until_ms","values"}:
            raise ValueError("node alias binding interval required")
        start = min([plan["start_ms"],(workflow or {}).get("valid_from_ms",plan["start_ms"])]
                    + [g["from_ms"] for g in plan.get("reference_groups",[])])
        end = max(plan["end_ms"],(workflow or {}).get("valid_to_ms",plan["end_ms"]))
        nodes = {t["node_uid"] for _,targets,_ in jobs["prom"] for t in targets if "node_uid" in t}
        values = aliases["values"]
        if (not nodes or not isinstance(values,dict) or set(values)!=nodes
                or not all(isinstance(v,str) and re.fullmatch(r"[a-zA-Z0-9_.:@-]{1,120}",v) for v in values.values())
                or len(set(values.values()))!=len(nodes)
                or any(type(aliases[k]) is not int for k in ("from_ms","until_ms"))
                or not 0<=aliases["from_ms"]<=start<=end<aliases["until_ms"]<=10**14):
            raise ValueError("node aliases ambiguous, incomplete or outside the verified interval")

    names = {name for _, _, group in jobs["prom"] for name in group}
    metrics = config["metrics"]
    if not isinstance(metrics, dict) or not set(metrics) <= names:
        raise ValueError("unexpected site metric")
    seen = set()
    for name, spec in metrics.items():
        if not isinstance(spec, dict) or not matches(METRIC, spec.get("name")) or spec["name"] in seen:
            raise ValueError("invalid or duplicate site metric")
        seen.add(spec["name"])
        if name in rules.HEALTH:
            if (set(spec) != {"name", "healthy"} or type(spec["healthy"]) is not int
                    or spec["healthy"] not in (0, 1)):
                raise ValueError("explicit binary health polarity required")
        elif "scale" in spec:
            scale = spec["scale"]
            if (name not in {rules.READ_TIME, rule_library.WRITE_TIME, *rules.PRESSURE} or set(spec) != {"name", "scale"}
                    or type(scale) not in (int, float) or not 0 < scale <= 1e9 or not math.isfinite(scale)):
                raise ValueError("invalid time conversion")
        elif set(spec) != {"name"}:
            raise ValueError("unsupported site conversion")

    logs = config["logs"]
    if logs is None:
        return
    if (not isinstance(logs, dict) or set(logs) != {"index", "fields", "keyword_suffix"}
            or not matches(INDEX, logs["index"]) or logs["keyword_suffix"] not in ("", ".keyword")):
        raise ValueError("invalid site log index or suffix")
    required = {"cluster_id", "source", "kind", "@timestamp", "namespace"} | {k for k, _ in jobs["es"]}
    fields = logs["fields"]
    allowed = required.union(log_evidence.FIELDS)
    if (not isinstance(fields, dict) or not required <= set(fields) <= allowed
            or any(not matches(FIELD, v) for v in fields.values())
            or len({fields.get(k, k) for k in allowed}) != len(allowed)):
        raise ValueError("missing, ambiguous or invalid site log fields")


def request_counts(jobs, config):
    return {
        "prom": sum(config is None or name in config["metrics"]
                    for _, _, names in jobs["prom"] for name in names),
        "es": len(jobs["es"]) if config is None or config["logs"] is not None else 0,
    }
