"""Offline validation of one shard group's frozen AllGather plan, not a runtime hook."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from modules.step_trace.lab.xing.xing_window import require


def layout_report(metadata):
    """Global checkpoint shapes demonstrate ambiguity, never runtime membership."""
    parameters = metadata["state_dict_metadata"]
    counts = Counter((p["properties"]["dtype"], tuple(p["global_shape"])) for p in parameters.values())
    return dict(parameters=len(parameters), layouts=len(counts),
                repeated_layouts=sum(n > 1 for n in counts.values()),
                indistinguishable_by_layout=sum(n for n in counts.values() if n > 1))


def slot(row):
    names = row["parameters"]
    require(isinstance(names, list) and names and
            all(isinstance(name, str) and name.strip() for name in names)
            and len(names) == len(set(names)), "ambiguous parameters")
    require(row["phase"] in ("forward", "backward", "recompute")
            and isinstance(row["site"], str) and row["site"].strip()
            and type(row["occurrence"]) is int and row["occurrence"] >= 0, "unknown logical site")
    # Preserve packing order. occurrence belongs to the frozen plan, not the observed launch count.
    return tuple(names), row["phase"], row["site"], row["occurrence"]


class Plan:
    """One object per immutable plan version, group generation and attempt."""

    def __init__(self, version, generation, members, manifests):
        require(isinstance(version, str) and version.strip() and type(generation) is int
                and generation >= 0, "unknown plan version")
        require(len(members) >= 2 and all(type(r) is int and r >= 0 for r in members)
                and len(set(members)) == len(members), "invalid group")
        self.members = frozenset(members)
        self.version, self.generation = version, generation
        self._check_members(manifests)
        reference = None
        for rows in manifests.values():
            keys = [slot(row) for row in rows]
            require(keys and len(set(keys)) == len(keys), "duplicate logical slot")
            ordered = sorted(keys)
            require(reference is None or reference == ordered, "different shard plans")
            reference = ordered
        encoded = json.dumps([version, reference], separators=(",", ":")).encode()
        self.plan_id = hashlib.sha256(encoded).hexdigest()
        buckets = {names: i for i, names in enumerate(sorted({key[0] for key in reference}), 1)}
        self.ids = {key: (buckets[key[0]], i) for i, key in enumerate(reference, 1)}

    def _check_members(self, rows):
        require(all(type(r) is int for r in rows) and self.members == rows.keys(), "incomplete group")

    def resolve(self, version, generation, selected):
        """An offline cohort contains one actual selected slot per expected member."""
        require(version == self.version and type(generation) is int and generation == self.generation,
                "stale plan")
        self._check_members(selected)
        keys = {slot(row) for row in selected.values()}
        require(len(keys) == 1, "different logical slots")
        key = keys.pop()
        require(key in self.ids, "unplanned slot")
        states = {row["state"] for row in selected.values()}
        if states == {"skipped"}:
            return None
        require(states == {"submitted"}, "inconsistent submission")
        # A matching semantic slot cannot rescue mismatched group dispatch order.
        # This ordinal must come from the same reviewed group schedule on every rank.
        dispatch = [row.get("group_seq") for row in selected.values()]
        require(all(type(n) is int and n >= 0 for n in dispatch) and len(set(dispatch)) == 1,
                "unverified group sequence")
        bucket, seq = self.ids[key]
        return dict(bucket=f"{self.plan_id}:{bucket}", op_seq=seq)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", type=Path)
    print(json.dumps(layout_report(json.loads(parser.parse_args().metadata.read_text()))))
