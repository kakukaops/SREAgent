"""Offline model of one observed non-fused HyperParallel unshard branch.
No tensor access. The plan is scoped to one attempt, group generation and step.
"""
from .bucket_plan import slot
from modules.step_trace.lab.xing.xing_window import require


def classify(row):
    """Classify only the evidence actually visible at this call site."""
    names, *_ = slot(row)
    require(row.get("comm_fusion") is False and len(names) == 1, "expected one unfused parameter")
    require(type(row.get("pending")) is bool, "unknown prefetch state")
    submitted = row.get("submitted")
    require(type(submitted) is bool, "missing submission observation")
    common = dict(input_path=None, write_candidate=False)
    if row["pending"]:
        require(not submitted, "duplicate submission")
        return dict(action="reuse_handle", **common)
    for name in ("sharded", "has_group"):
        require(type(row.get(name)) is bool, "unknown shard state")
    size = row.get("shard_size")
    require(type(size) is int and size >= 1, "unknown shard size")
    eligible = row["sharded"] and row["has_group"] and size > 1
    if not eligible:
        require(not submitted, "unexpected launch")
        return dict(action="local_only", **common)
    require(submitted, "unverified submission")
    offload, cast = row.get("offload"), row.get("cast")
    require(type(offload) is bool and type(cast) is bool, "unknown input path")
    path = ("offload_cast" if cast else "offload") if offload else ("cast_copy" if cast else "shard_view")
    return dict(action="submit", input_path=path, write_candidate=offload or cast)


def resolve_parameter(plan, version, generation, selected):
    """Only actual matching launches can yield a new collective identity."""
    actions = {r: classify(row) for r, row in selected.items()}
    rows = {r: dict(row, state="submitted" if actions[r]["action"] == "submit" else "skipped")
            for r, row in selected.items()}
    identity = plan.resolve(version, generation, rows)
    require(len({a["action"] for a in actions.values()}) == 1, "different skip reasons")
    return identity, actions
