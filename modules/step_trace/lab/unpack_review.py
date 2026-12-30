"""Offline screen of public checkpoint names against the EP=1 GPT placement rules.

No name match is evidence of runtime layout. Inspect actual pack_kind at plan
construction before relying on a module boundary.
"""
import argparse
import ast
import json
import re
from collections import Counter
from pathlib import Path


def placement_rules(source):
    wanted = {"_LAYER_FSDP_PARAM_RULES", "_HC_HEAD_FSDP_PARAM_RULES"}
    tables = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = getattr(node.targets[0], "id", None)
            if name in wanted:
                tables[name] = ast.literal_eval(node.value)
    if tables.keys() != wanted:
        raise ValueError("missing GPT rule table")
    return tables["_LAYER_FSDP_PARAM_RULES"], tables["_HC_HEAD_FSDP_PARAM_RULES"]


def scan(metadata, source):
    layer, head = placement_rules(source)
    counts = Counter()
    for name in metadata["state_dict_metadata"]:
        decoder = re.fullmatch(r"decoder\.layers\.\d+\.(.+)", name)
        mtp = re.fullmatch(r"mtp\.layers\.\d+\.(transformer_layer|hc_head)\.(.+)", name)
        if decoder:
            rule = layer.get(decoder[1])
        elif mtp:
            rule = (head if mtp[1] == "hc_head" else layer).get(mtp[2])
        elif name.startswith("decoder.hc_head."):
            rule = head.get(name.removeprefix("decoder.hc_head."))
        else:
            rule = None
        if "lora" in name.lower():
            counts["check_lora"] += 1
        elif rule is None:
            counts["no_explicit_rule"] += 1
        elif rule.get("replicate") is True:
            counts["replicate_rule"] += 1
        elif type(rule.get("shard_dim")) is int:
            counts["dim0_rule" if rule["shard_dim"] == 0 else "other_dim_rule"] += 1
        else:
            raise ValueError("unknown placement rule")
    return dict(counts)


def review(kinds, *, ordered, steady, ordinary_binding):
    """Review a frozen non-fused module plan, never an inferred checkpoint plan."""
    if (not kinds or ordered is not True or steady is not True
            or ordinary_binding is not True):
        return "unverified"
    allowed = {"identity_dim0", "same_dim_strided_identity_dim0", "chunk_cat_non_dim0"}
    if any(k not in allowed for k in kinds):
        return "unverified"
    if "chunk_cat_non_dim0" in kinds[:-1]:
        return "check_internal_reorder"
    if kinds[-1] == "chunk_cat_non_dim0":
        return "check_after_last_wait"
    return "module_first"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", type=Path)
    parser.add_argument("parallelize", type=Path)
    args = parser.parse_args()
    print(json.dumps(scan(json.loads(args.metadata.read_text()), args.parallelize.read_text())))
