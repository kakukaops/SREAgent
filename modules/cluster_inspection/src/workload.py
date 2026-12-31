"""Join retained device observations to one operator-attested, time-segmented run."""
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json

from . import batch, events, inventory

IDENTITY = ("job_uid", "run_id", "attempt_id")
MEMBER = ("pod_uid", "node_uid", "physical_npu", "vdie_id")


def _tokens(row, keys):
    return all(isinstance(row.get(k), str) and batch.ID.fullmatch(row[k]) for k in keys)


class Allocation:
    """Inclusive integer milliseconds, with no carry-forward between segments."""

    def __init__(self, scope, namespace, snapshot, workload, links):
        keys = ("cluster_id", "source", "namespace", "inventory_revision", "revision", *IDENTITY)
        if (not isinstance(workload, dict) or set(workload) != {*keys, "world_size", "segments"}
                or not _tokens(workload, keys) or not snapshot or namespace != workload["namespace"]
                or any(scope[k] != workload[k] for k in ("cluster_id", "source"))
                or snapshot["revision"] != workload["inventory_revision"]):
            raise ValueError("workload identity or inventory mismatch")
        size, segments = workload["world_size"], workload["segments"]
        if (type(size) is not int or size < 1 or not isinstance(segments, list)
                or not all(isinstance(s, dict) for s in segments)):
            raise ValueError("invalid workload ranks or history")
        for citation in scope.get("diagnostic_refs", []):
            if any(citation[k] != workload[k] for k in ("namespace", "job_uid", "attempt_id", "inventory_revision")):
                raise ValueError("diagnostic citation outside workload")
        devices = {inventory.identity(a["labels"]) for a in snapshot["assets"]}
        self.data = workload
        self.links = links
        self.starts, self.members, self.gaps, self.children = [], [], [], []
        self.demo = (workload["source"]=="synthetic" and workload["cluster_id"] in
                     ("synthetic-a3-1024", "synthetic-a3-inspection") and workload["job_uid"]=="sim-training")
        self.counts, self.matched = Counter(), set()
        self.example = None
        self.incomplete = 0
        cursor = scope["start_ms"]
        pods = {}
        for s in segments:
            if (set(s) != {*IDENTITY, "start_ms", "end_ms", "source_ref", "members"}
                    or any(s[k] != workload[k] for k in IDENTITY) or not _tokens(s, ["source_ref"])
                    or type(s["start_ms"]) is not int or type(s["end_ms"]) is not int
                    or not cursor <= s["start_ms"] <= s["end_ms"] <= scope["end_ms"]
                    or not isinstance(s["members"], list)):
                raise ValueError("inconsistent workload attempt or interval")
            if cursor < s["start_ms"]:
                self.gaps.append((cursor, s["start_ms"] - 1))
            cursor = s["end_ms"] + 1
            ranks, members, children = set(), {}, {}
            for m in s["members"]:
                if (not isinstance(m, dict) or set(m) - {"die_ids"} != {*MEMBER, "rank"} or not _tokens(m, MEMBER)
                        or type(m["rank"]) is not int or not 0 <= m["rank"] < size):
                    raise ValueError("invalid workload member")
                node, die = m["node_uid"], m["vdie_id"]
                if (m["rank"] in ranks or (node, die) in members
                        or pods.setdefault(m["pod_uid"], node) != node
                        or inventory.identity(dict(node_uid=node, vdie_id=die)) not in devices):
                    raise ValueError("ambiguous or unregistered workload member")
                # Only explicit, inventory-backed assignments inherit the parent rank.
                ids = m.get("die_ids", [])
                if not isinstance(ids, list):
                    raise ValueError("invalid child Die list")
                for child in ids:
                    if (not isinstance(child, str) or not batch.ID.fullmatch(child)
                            or (node, child) in children
                            or inventory.identity(dict(node_uid=node, vdie_id=child)) not in devices):
                        raise ValueError("ambiguous or unregistered child Die")
                    link = links.get((node, child))
                    if link and link["left"]["device"] != m["physical_npu"]:
                        raise ValueError("child Die attached to another card")
                    children[node, child] = m
                ranks.add(m["rank"])
                members[node, die] = m
            if members.keys() & children.keys():
                raise ValueError("a child Die cannot also be an independent rank")
            self.children.append(children)
            self.incomplete += len(ranks) < size
            self.starts.append(s["start_ms"])
            self.members.append(members)
        if cursor <= scope["end_ms"]:
            self.gaps.append((cursor, scope["end_ms"]))
        frozen = json.dumps([snapshot, workload, scope.get("network_inventory")],
                            sort_keys=True, separators=(",", ":"))
        self.scope_id = sha256(frozen.encode()).hexdigest()

    def die_coverage(self):
        if not self.demo:
            return None
        cards = {m["physical_npu"] for segment in self.members for m in segment.values()}
        dies = {key for segment in self.children for key in segment}
        return dict(cards=len(cards), registered_dies=len(dies), expected_dies=2*len(cards))

    def preview(self):
        return dict(scope_id=self.scope_id, gaps=len(self.gaps), incomplete_segments=self.incomplete,
                    **{k: self.data[k] for k in IDENTITY})

    def resolve(self, row):
        end = row["timestamp_ms"]
        start = row["interval_start_ms"]
        i = bisect_right(self.starts, end) - 1
        if i < 0 or end > self.data["segments"][i]["end_ms"]:
            return dict(status="history_gap")
        segment = self.data["segments"][i]
        if start is not None and start < segment["start_ms"]:
            return dict(status="cross_segment")
        if row["query_status"] != "complete":
            return dict(status="unverified_query")
        labels = row["labels"]
        key = labels["node_uid"], labels["vdie_id"]
        members = self.members[i]
        member = members.get(key) or self.children[i].get(key)
        if member is None:
            if self.demo and key[1].startswith("d") and key[1][1:].isdigit():
                return dict(status="missing_rank")
            return dict(status="other_device" if len(members) == self.data["world_size"] else "missing_rank")
        result = dict(status="member", rank=member["rank"], pod_uid=member["pod_uid"],
                      physical_npu=member["physical_npu"], source_ref=segment["source_ref"])
        link = self.links.get(key)
        if link and events.valid(link, start, end):
            if link["left"]["device"] != member["physical_npu"]:
                return dict(status="card_conflict")
            result.update(switch_uid=link["right"]["device_uid"], port=link["right"]["port"],
                          link_ref=link["source_ref"])
        return result

    def record(self, ref, position, row):
        result = self.resolve(row)
        self.counts[result["status"]] += 1
        if result["status"] == "member":
            self.matched.add(row["labels"]["node_uid"])
            if self.example is None or (ref, position) < self.example:
                self.example = ref, position
        return result

    def summary(self):
        return dict(**self.preview(), marks=dict(self.counts), member_signal_nodes=len(self.matched),
                    member_event_ref=self.example[0] if self.example else None,
                    member_event_position=self.example[1] if self.example else None)
