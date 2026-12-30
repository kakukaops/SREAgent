from copy import deepcopy

import pytest

from modules.step_trace.lab.bucket_plan import Plan, layout_report


def entry(layer, phase="forward", occurrence=0):
    return dict(parameters=[f"decoder.layers.{layer}.mlp.experts.weight{i}" for i in (1, 2)],
                phase=phase, site=f"decoder.layers.{layer}.mlp.experts", occurrence=occurrence)


def test_same_shapes_and_skipped_prefetch():
    metadata = {"state_dict_metadata": {r["parameters"][0]: {
        "properties": {"dtype": "BFloat16"}, "global_shape": [256, 4096, 4096]}
        for r in (entry(3), entry(4))}}
    assert layout_report(metadata)["indistinguishable_by_layout"] == 2
    slots = [entry(3), entry(4), entry(4, "recompute"), entry(4, occurrence=1)]
    plan = Plan("v1", 1, [10, 138], {10: slots, 138: slots[::-1]})

    def selected(i, state="submitted"):
        return {r: dict(slots[i], state=state, group_seq=12) for r in (10, 138)}

    def resolve(i):
        return plan.resolve("v1", 1, selected(i))

    ids = [resolve(i) for i in range(4)]
    assert ids[0]["bucket"] != ids[1]["bucket"]
    assert ids[1]["bucket"] == ids[2]["bucket"] == ids[3]["bucket"]
    assert len({i["op_seq"] for i in ids}) == 4
    assert plan.resolve("v1", 1, selected(0, "skipped")) is None
    assert resolve(1) == ids[1]
    mismatch = selected(0)
    mismatch[10]["state"] = "skipped"
    with pytest.raises(ValueError, match="inconsistent"):
        plan.resolve("v1", 1, mismatch)
    for other in (0, 2, 3):
        with pytest.raises(ValueError, match="different logical"):
            plan.resolve("v1", 1, {10: selected(1)[10], 138: selected(other)[138]})
    with pytest.raises(ValueError, match="stale"):
        plan.resolve("v1", 2, selected(0))


def test_bad_manifest():
    a = entry(3)
    b = deepcopy(a)
    b["parameters"].reverse()
    for manifests in ({10: [a]}, {10: [a], 138: [b]}, {10: [a, a], 138: [a, a]}):
        with pytest.raises(ValueError):
            Plan("v1", 1, [10, 138], manifests)


def test_number_collision_and_dispatch_order():
    def resolve_single(row, version):
        plan = Plan(version, 1, [10, 138], {10: [row], 138: [row]})
        pair = {r: dict(row, state="submitted", group_seq=5) for r in plan.members}
        result = plan.resolve(version, 1, pair)
        for bad in (None, True, 6):
            pair[138]["group_seq"] = bad
            with pytest.raises(ValueError, match="group sequence"):
                plan.resolve(version, 1, pair)
        return result

    a = resolve_single(entry(3), "v1")
    b = resolve_single(entry(4), "v1")
    c = resolve_single(entry(3), "v2")
    assert a["op_seq"] == b["op_seq"] == c["op_seq"] == 1
    assert len({s["bucket"] for s in (a, b, c)}) == 3
