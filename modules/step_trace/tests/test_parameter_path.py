import pytest
from modules.step_trace.lab.bucket_plan import Plan
from modules.step_trace.lab.parameter_path import classify, resolve_parameter


def sample(name="weight", **change):
    row = dict(parameters=["decoder.layers.2."+name], phase="forward", site="layer2",
               occurrence=0, comm_fusion=False, pending=False, submitted=True,
               sharded=True, has_group=True, shard_size=2, offload=False, cast=False, group_seq=4)
    return {**row, **change}


def test_nonfused_step_and_reused_prefetch():
    slots = [sample(), sample("bias")]
    plan = Plan("plain", 1, [10, 138], {10: slots, 138: slots})
    def cohort(a, b):
        return resolve_parameter(plan, "plain", 1, {10: a, 138: b})
    first, rows = cohort(sample(), sample())
    second, _ = cohort(sample("bias", group_seq=5), sample("bias", group_seq=5))
    assert first["bucket"] != second["bucket"]
    assert rows[10] == dict(action="submit", input_path="shard_view", write_candidate=False)
    reuse = sample(pending=True, submitted=False)
    assert cohort(reuse, reuse)[0] is None
    with pytest.raises(ValueError, match="inconsistent"):
        cohort(reuse, sample())
    with pytest.raises(ValueError, match="different logical"):
        cohort(sample(), sample("bias"))
    with pytest.raises(ValueError, match="sequence"):
        cohort(sample(), sample(group_seq=7))
    with pytest.raises(ValueError, match="different skip"):
        cohort(reuse, sample(sharded=False, submitted=False))


@pytest.mark.parametrize("change", [{"sharded": False}, {"has_group": False}, {"shard_size": 1}])
def test_local_copy_without_collective(change):
    assert classify(sample(submitted=False, **change))["action"] == "local_only"


@pytest.mark.parametrize("change", [{"comm_fusion": True}, {"pending": True},
                                    {"parameters": ["a", "b"]}, {"cast": None},
                                    {"submitted": False}, {"shard_size": 1}])
def test_ambiguous_or_contradictory(change):
    with pytest.raises(ValueError):
        classify(sample(**change))


def test_optional_writes_are_candidates_only():
    assert classify(sample(cast=True))["input_path"] == "cast_copy"
    assert classify(sample(offload=True))["input_path"] == "offload"
    assert classify(sample(offload=True, cast=True))["input_path"] == "offload_cast"
