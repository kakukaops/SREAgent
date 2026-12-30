"""Lineage and time matching for bounded, read-only event projections."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re

TOKEN = re.compile(r"[a-zA-Z0-9_.:/@-]{1,120}")
DIGEST = re.compile(r"[a-f0-9]{64}")
JOB = ("namespace", "job_uid", "attempt_id", "inventory_revision")
LABELS = ("source_family", "component", "physical_npu", "port", "pod_uid", *JOB, "product_version")
FIELDS = (*LABELS, "event_id", "origin_event_id", "code", "code_family", "severity",
          "action", "clock_error_us", "multiple_codes", "codes", "codes_truncated")


def annotation(row):
    """Keep only bounded structured fields. A legacy code without a family remains unresolved."""
    out = {}
    for key in LABELS:
        if key in row:
            if not isinstance(row[key], str) or not TOKEN.fullmatch(row[key]):
                raise ValueError("invalid event label")
            out[key] = row[key]
    for key in ("event_id", "origin_event_id"):
        if key in row and isinstance(row[key], str) and DIGEST.fullmatch(row[key]):
            out[key] = row[key]
    severity = row.get("severity")
    if type(severity) is int and 0 <= severity <= 7 or severity in ("INFO", "ERROR", "WARNING", "DEBUG", "EVENT"):
        out["severity"] = severity
    code = row.get("code")
    if type(code) in (int, str) and TOKEN.fullmatch(str(code)):
        family = row.get("code_family")
        expected = {"cann.event_id", "cann.error_code", "hccl.event_id", "hccl.error_code",
                    "dcmi.device", "dcmi.driver", "faultdiag.internal"}
        source = row.get("source_family")
        if source == "vrp" and row.get("component"):
            family = "vrp." + row["component"]
        elif (not isinstance(family, str) or family not in expected
              or family.split(".")[0] != ("hccl" if row.get("component") == "HCCL" else source)):
            family = "unclassified"
        out.update(code=str(code), code_family=family)
    action = row.get("action")
    if action == "metadata" and row.get("component") == "HCCL":
        out["action"] = action
    elif out.get("code_family") == "vrp.IFNET" and code == "IF_STATE" and out.get("port"):
        out["action"] = action if action in ("up", "down") else "unknown"
    if "codes" in row:
        codes = row["codes"]
        if not isinstance(codes, list) or not 1 <= len(codes) <= 8:
            raise ValueError("invalid event codes")
        projected = []
        for item in codes:
            if not isinstance(item, dict) or set(item) != {"code_family", "code"}:
                raise ValueError("invalid code item")
            normalized = annotation(dict(source_family=row.get("source_family", ""),
                                         component=row.get("component", ""), **item))
            if "code" not in normalized or normalized["code_family"] == "unclassified":
                raise ValueError("invalid scoped code")
            pair = {key: normalized[key] for key in ("code_family", "code")}
            if pair not in projected:
                projected.append(pair)
        if any(out.get(k) != v for k, v in projected[0].items()):
            raise ValueError("inconsistent primary code")
        out.update(codes=projected, multiple_codes=True)
    if row.get("codes_truncated") is True:
        out["codes_truncated"] = True
    if row.get("multiple_codes") is True:
        out["multiple_codes"] = True
    if "clock_error_us" in row:
        error = row["clock_error_us"]
        if type(error) is not int or error < 0 or error > 1000000:
            raise ValueError("invalid clock bound")
        out["clock_error_us"] = error
    return out


def validate_refs(plan):
    """Optional operator-attested citations, never inferred by parsing free-text reports."""
    refs = plan.get("diagnostic_refs", [])
    if not isinstance(refs, list) or len(refs) > 256:
        raise ValueError("invalid diagnostic references")
    for ref in refs:
        if (not isinstance(ref, dict) or set(ref) != {*JOB, "tool", "report_id", "event_id", "cluster_id", "source"}
                or not all(isinstance(v, str) and TOKEN.fullmatch(v) for v in ref.values())
                or ref["tool"] not in ("clusterops", "faultdiag", "nightingale")
                or not DIGEST.fullmatch(ref["event_id"])
                or any(ref[k] != plan[k] for k in ("cluster_id", "source"))):
            raise ValueError("invalid diagnostic citation")


def micros(timestamp):
    delta = datetime.fromisoformat(timestamp.replace("Z", "+00:00")) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days*86400 + delta.seconds)*1000000 + delta.microseconds


class LogEvidence:
    def __init__(self, plan):
        self.refs = plan.get("diagnostic_refs", [])
        self.groups = defaultdict(list)
        self.by_asset = defaultdict(list)
        self.merged = 0

    def add(self, ref, logs):
        field = logs["scope"]
        for position, row in enumerate(logs["events"]):
            uid = row[field]
            # Replays with the same record ID can be grouped. A copied line in another
            # file needs an explicit, scoped reference to the original record.
            origin = row.get("event_id")
            if all(row.get(k) for k in JOB):
                origin = row.get("origin_event_id", origin)
            if not origin:
                origin = (ref, position)
            stamp = micros(row["timestamp"])
            attrs = tuple(row.get(k) for k in (*LABELS, "code_family", "code", "action", "severity",
                                                "clock_error_us", "multiple_codes"))
            variants = tuple((c["code_family"], c["code"]) for c in row.get("codes", []))
            key = field, uid, stamp, origin, (*attrs, variants, row.get("codes_truncated"))
            if self.groups[key]:
                self.merged += 1
            self.groups[key].append(dict(ref=ref, position=position, query_status=logs["query_status"], **row))

    def finish(self, summary, emit):
        candidates = defaultdict(list)
        actions = defaultdict(set)
        origins = Counter(k[3] for k in self.groups)
        records = []
        for index, (key, members) in enumerate(sorted(self.groups.items(), key=lambda pair: repr(pair[0])), 1):
            field, uid, stamp, origin, _ = key
            members.sort(key=lambda r: (r["ref"], r["position"]))
            row = members[0]
            record = dict(kind="log_event", ref=f"log-{index:06d}", timestamp_us=stamp,
                          evidence=members, **{field: uid})
            if origins[origin] > 1:
                record["origin_conflict"] = True
            if (isinstance(origin, str) and origins[origin] == 1 and all(row.get(k) for k in JOB)
                    and any(r.get("event_id") == origin for r in members)):
                candidates[origin, *(row[k] for k in JOB)].append(record)
            if row.get("action") in ("up", "down"):
                actions[uid, row["port"], stamp, *(row.get(k) for k in JOB)].add(row["action"])
            records.append(record)
            self.by_asset[field, uid].append(record)
        cited = set()
        for ref in self.refs:
            matched = candidates[ref["event_id"], *(ref[k] for k in JOB)]
            key = ref["tool"], ref["report_id"], ref["event_id"], *(ref[k] for k in JOB)
            if len(matched) == 1 and key not in cited:
                matched[0]["evidence"].append(dict(tool=ref["tool"], report_id=ref["report_id"],
                                                   relation="cites_same_record", scope="job"))
                cited.add(key)
        if not records and not self.refs:
            return
        citations = {tuple(sorted(r.items())) for r in self.refs}
        conflicts = 0
        for record in records:
            row = record["evidence"][0]
            if row.get("action") in ("up", "down"):
                key = row["switch_uid"], row["port"], record["timestamp_us"], *(row.get(k) for k in JOB)
                if len(actions[key]) > 1:
                    record["action_conflict"] = True
                    conflicts += 1
            if emit:
                emit(record)
        summary["log_evidence"] = dict(groups=len(records), duplicate_records=self.merged,
                                       origin_conflicts=sum(n > 1 for n in origins.values()),
                                       conflicting_records=conflicts, citations=len(cited),
                                       unresolved_citations=len(citations)-len(cited))
        if records:
            summary["log_evidence"]["example_ref"] = records[0]["ref"]

    def lookup(self, field, uid, t, objects, revision, event_ref, emit):
        matches = []
        obj_key = "physical_npu" if field == "node_uid" else "port"
        for record in self.by_asset[field, uid]:
            row = record["evidence"][0]
            diff = abs(record["timestamp_us"] - t*1000)
            if diff > row.get("clock_error_us", 0):
                continue
            if row.get("inventory_revision") and revision and row["inventory_revision"] != revision:
                continue
            obj = row.get(obj_key)
            if obj and objects and obj not in objects:
                continue
            exact = bool(obj and obj in objects and revision and row.get("inventory_revision") == revision and diff == 0)
            matches.append(dict(ref=record["ref"], scope=obj_key if exact else field,
                                relation="time_compatible" if diff else "same_timestamp",
                                action_conflict=record.get("action_conflict", False)))
        if not matches:
            return None
        ref = "context-" + event_ref
        if emit:
            emit(dict(kind="log_context", ref=ref, timestamp_ms=t, evidence=matches, **{field: uid}))
        return dict(ref=ref, position=0, matches=len(matches))
