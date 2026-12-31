"""Opt-in, single-epoch comparisons. Deviations are separate from hardware signals."""
from bisect import bisect_left
from collections import Counter, defaultdict
from math import isclose, isfinite
from statistics import median

from modules.observability.src.npu_metric_catalog import BY_KEY
from .batch import ID, SUMMARY_BYTES, encode

COHORT = ("model", "firmware", "role", "stage", "load", "policy")
LOW = ("frequency_mhz", "power", "core_util", "cube_util", "vector_util", "overall_util",
       "hccs_rx", "hccs_tx")
HIGH = ("temperature", "hbm_temperature", "hbm_bandwidth_util")
DIRECTION = {BY_KEY[k].official: ("low" if k in LOW else "high") for k in LOW + HIGH}
PERCENT = {BY_KEY[k].official for k in LOW + HIGH if k.endswith("_util")}
MIN_HISTORY = 20
MIN_PEERS = 5


def identifier(value):
    return isinstance(value, str) and ID.fullmatch(value)


def positive(value):
    return type(value) in (int, float) and 0 < value < 1e100 and isfinite(value)


def valid_values(name, values):
    if not isinstance(values, list) or len(values) != 3:
        return False
    for value in values:
        if type(value) not in (int, float) or not 0 <= value < 1e100 or not isfinite(value):
            return False
        if (name in PERCENT and value > 100) or (name not in PERCENT and value == 0):
            return False
    return True


def prepare(plan, devices):
    """Check all identities against the exact inventory before allowing any reads."""
    if "baseline" not in plan:
        return None
    spec = plan["baseline"]
    fields = {"cluster_id", "source", "revision", "period_ms", "minimum_change", "members"}
    if (not isinstance(spec, dict) or set(spec) != fields or not identifier(spec["revision"])
            or any(spec[k] != plan[k] for k in ("source", "cluster_id"))):
        raise ValueError("invalid baseline revision or scope")
    period = spec["period_ms"]
    if (type(period) is not int or period <= 0 or period*2 > plan["end_ms"] - plan["start_ms"]
            or period > plan.get("max_gap_ms", period)):
        raise ValueError("invalid baseline period")
    changes = spec["minimum_change"]
    if (not isinstance(changes, dict) or not changes or not set(changes) <= DIRECTION.keys()
            or not all(positive(v) for v in changes.values())):
        raise ValueError("expected positive per-metric baseline tolerances")
    if not isinstance(spec["members"], list) or not spec["members"]:
        raise ValueError("empty baseline inventory")
    members, representatives = {}, set()
    for item in spec["members"]:
        keys = {"node_uid", "vdie_id", "binding_id", "valid_from_ms", "valid_to_ms",
                "cohort", "active", "reference"}
        if (not isinstance(item, dict) or set(item) - {"history"} != keys
                or not all(identifier(item[k]) for k in ("node_uid", "vdie_id", "binding_id"))
                or any(type(item[k]) is not bool for k in ("active", "reference"))
                or not isinstance(item["cohort"], dict) or set(item["cohort"]) != set(COHORT)
                or not all(identifier(item["cohort"][k]) for k in COHORT)
                or type(item["valid_from_ms"]) is not int or type(item["valid_to_ms"]) is not int
                or not 0 <= item["valid_from_ms"] < item["valid_to_ms"]):
            raise ValueError("invalid baseline member")
        key = item["node_uid"], item["vdie_id"]
        labels = dict(cluster_id=plan["cluster_id"], node_uid=key[0], vdie_id=key[1])
        allowed = devices.get(tuple(sorted(labels.items())), set())
        if key in members or not set(changes) <= allowed:
            raise ValueError("duplicate or unauthorized baseline target/metric")
        if "history" in item:
            history = item["history"]
            if not isinstance(history, list) or len(history) > 128:
                raise ValueError("invalid history length")
            for row in history:
                if (not isinstance(row, dict) or set(row) != {"end_ms", "healthy", "binding_id", "cohort", "values"}
                        or type(row["end_ms"]) is not int or type(row["healthy"]) is not bool
                        or not isinstance(row["values"], dict) or not set(row["values"]) <= changes.keys()):
                    raise ValueError("invalid history row")
        elif not item["reference"]:
            raise ValueError("member is neither a reference nor a target")
        group = tuple(item["cohort"][k] for k in COHORT)
        if item["reference"]:
            if (group, key[0]) in representatives:
                raise ValueError("register only one peer Die per host and cohort")
            representatives.add((group, key[0]))
        members[key] = (item, group)
    if not any("history" in member for member, _ in members.values()):
        raise ValueError("no baseline targets")
    return Comparison(plan, members)


def bands(windows, delta):
    bounds = []
    for column in zip(*windows):
        center = median(column)
        mad = median(abs(v - center) for v in column)
        bounds.append(dict(center=center, width=max(delta, 3 * mad / .6745)))
    return bounds


def median_without(ordered, omit):
    """Remove one occurrence of a member value; tied hosts remain independent."""
    skip = len(ordered) if omit is None else bisect_left(ordered, omit)
    count = len(ordered) - int(omit is not None)
    lo, hi = (count-1)//2, count//2
    return (ordered[lo + (lo >= skip)] + ordered[hi + (hi >= skip)]) / 2


class PeerPool:
    """Sort once per tick and per distinct leave-one-host-out median, not per target."""
    def __init__(self):
        self.hosts = {}
        self.columns = None
        self.deviations = {}

    def bounds(self, host, delta):
        if self.columns is None:
            self.columns = [sorted(values) for values in zip(*self.hosts.values())]
        excluded = self.hosts.get(host, (None, None, None))
        result = []
        for i, values in enumerate(self.columns):
            center = median_without(values, excluded[i])
            key = i, center
            if key not in self.deviations:
                self.deviations[key] = sorted(abs(x-center) for x in values)
            omit = None if excluded[i] is None else abs(excluded[i]-center)
            mad = median_without(self.deviations[key], omit)
            result.append(dict(center=center, width=max(delta, 3*mad/.6745)))
        return result


def sustained(values, bounds, direction):
    sign = -1 if direction == "low" else 1
    # Compare against the boundary itself. Subtracting the center first can
    # make equality look like a breach (for example 0.4 - 0.3 > 0.1).
    def exceeds(value, band):
        limit = band["center"] + sign * band["width"]
        return sign * value > sign * limit and not isclose(value, limit, rel_tol=1e-12)
    return len(values) == len(bounds) == 3 and all(exceeds(v,b) for v,b in zip(values,bounds))


class Comparison:
    def __init__(self, plan, members):
        self.spec = plan["baseline"]
        self.members = members
        self.start, self.end = plan["start_ms"], plan["end_ms"]
        self.period = self.spec["period_ms"]
        self.metrics = self.spec["minimum_change"]
        self.current = {}
        self.peers = defaultdict(PeerPool)

    def collect(self, ref, entry):
        name = entry["metric"]
        if name not in self.metrics:
            return
        for row in entry["resources"]:
            labels = row["labels"]
            key = labels["node_uid"], labels["vdie_id"]
            if key not in self.members:
                continue
            item, group = self.members[key]
            values = row.get("baseline_samples")
            issue = None
            if not item["active"]:
                issue = "load_unverified"
            elif not item["valid_from_ms"] <= self.start <= self.end < item["valid_to_ms"]:
                issue = "binding_outside_window"
            elif entry["query_status"] != "complete":
                issue = "unverified_query"
            elif not valid_values(name, values):
                issue = "missing_or_invalid_ticks"
            elif item["reference"]:
                self.peers[group, name].hosts[key[0]] = values
            self.current[key, name] = (values, ref, issue)

    def history(self, item, name):
        windows = []
        ends = set()
        for row in item["history"]:
            end = row["end_ms"]
            if (not row["healthy"] or row["binding_id"] != item["binding_id"]
                    or row["cohort"] != item["cohort"] or not item["valid_from_ms"] <= end-2*self.period
                    or end >= self.start or not valid_values(name, row["values"].get(name))):
                continue
            ends.add(end)
            windows.append(row["values"][name])
        times = sorted(ends)
        if len(ends) != len(windows) or any(b-a <= 2*self.period for a, b in zip(times, times[1:])):
            return [], "overlapping_history"
        return windows, None

    def records(self):
        for key, (member, group) in sorted(self.members.items()):
            if "history" not in member:
                continue
            for name, delta in sorted(self.metrics.items()):
                values, batch_ref, issue = self.current[key, name]
                history, error = self.history(member, name)
                pool = self.peers[group, name]
                peer_count = len(pool.hosts) - int(key[0] in pool.hosts)
                data = dict(node_uid=key[0], vdie_id=key[1], metric=name, batch_ref=batch_ref,
                            binding_id=member["binding_id"], cohort=member["cohort"], revision=self.spec["revision"],
                            history_count=len(history), peer_hosts=peer_count, direction=DIRECTION[name],
                            delta=delta, end_ms=self.end, period_ms=self.period, values=values)
                yield compare(data,history,pool,key[0],issue or error),data


def compare(data, history, pool, host, issue):
    if not issue and len(history)<MIN_HISTORY:
        issue = "insufficient_history"
    if not issue and data["peer_hosts"]<MIN_PEERS:
        issue = "insufficient_peers"
    if issue:
        data["reason"] = issue
        return "unknown"
    local = bands(history,data["delta"])
    others = pool.bounds(host,data["delta"])
    data.update(history_bands=local,peer_bands=others)
    a = sustained(data["values"],local,data["direction"])
    b = sustained(data["values"],others,data["direction"])
    return {(True, True): "dual", (False, True): "peer_only",
            (True, False): "history_only", (False, False): "no_persistent_shift"}[a,b]


def publish(records, summary, emit):
    counts, issues = Counter(), Counter()
    refs, candidates = {}, {}
    for number,(status,data) in enumerate(records,1):
        counts[status] += 1
        if status=="unknown":
            issues[data["reason"]] += 1
        ref = f"baseline-{number:06d}"
        refs.setdefault(status,ref)
        node = data.get("labels",data).get("node_uid")
        if status=="dual" and node:
            candidates.setdefault(node,ref)
        if emit:
            emit(dict(kind="baseline",ref=ref,status=status,evidence=[data]))
    info = summary["baseline"] = dict(counts=counts, candidate_nodes=len(candidates), refs=refs,
                                      issues=issues, examples=[], omitted_nodes=len(candidates))
    for uid, ref in candidates.items():
        # Reserve space for independent hardware signals in the same response.
        info["examples"].append(dict(node_uid=uid, ref=ref))
        info["omitted_nodes"] -= 1
        if len(encode(summary)) > SUMMARY_BYTES - 500:
            info["examples"].pop()
            info["omitted_nodes"] += 1
            break
