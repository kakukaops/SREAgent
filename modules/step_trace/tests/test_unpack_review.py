import pytest

from modules.step_trace.lab.unpack_review import review, scan


def test_exact_module_names():
    rules = """
_LAYER_FSDP_PARAM_RULES = {'x': {'shard_dim': 1}, 'y': {'replicate': True}}
_HC_HEAD_FSDP_PARAM_RULES = {'z': {'shard_dim': 1}}
"""
    names = ["decoder.layers.0.x", "decoder.layers.1.y", "mtp.layers.0.transformer_layer.x",
             "decoder.hc_head.z", "mtp.layers.1.hc_head.z", "decoder.layers.1.other.x",
             "decoder.layers.0.weight1_lora_a"]
    metadata = {"state_dict_metadata": dict.fromkeys(names)}
    assert scan(metadata, rules) == dict(other_dim_rule=4, replicate_rule=1,
                                         no_explicit_rule=1, check_lora=1)
    with pytest.raises(ValueError):
        scan(metadata, "")


def test_position_of_reorder_changes_the_interval_to_review():
    known = dict(ordered=True, steady=True, ordinary_binding=True)
    view, cat = "identity_dim0", "chunk_cat_non_dim0"
    assert review([view, "same_dim_strided_identity_dim0"], **known) == "module_first"
    assert review([cat, view], **known) == "check_internal_reorder"
    assert review([view, cat], **known) == "check_after_last_wait"
    for key in known:
        assert review([view], **{**known, key: False}) == "unverified"
    for kinds in ([], ["unknown"], [cat, None]):
        assert review(kinds, **known) == "unverified"
