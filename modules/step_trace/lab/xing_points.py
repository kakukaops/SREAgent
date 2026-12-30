"""Read only Xing4.1 training config, checkpoint metadata and optional source files."""
import argparse
import json
import re
from pathlib import Path

from .evidence_check import unique

QKV = "self_attention.linear_qkv.weight"
INDEX = "self_attention.core_attention.indexer.linear_wq_b.weight"
DENSE = "mlp.linear_fc1.weight"
EXPERT = "mlp.experts.weight1"
ANCHORS = {
    "transformers/experimental_attention_variant/dsa_attention.py": "qkv_combo = self.linear_qkv(x)",
    "layers/linear.py": "output = self.matmul(input_, weight)",
    "base_models/gpt/parallelize.py": '"self_attention.linear_qkv": SequenceParallel(sequence_dim=0)',
    "trainer/trainer.py": "micro_inputs = self._next_batch()",
    "transformers/moe/experts.py": "fc1_output = GroupedMatmul(split_item=3, group_type=0)(",
}


def locate(root):
    found = {}
    for name, needle in ANCHORS.items():
        lines = (root / "mindformers" / name).read_text().splitlines()
        hits = [i for i, line in enumerate(lines, 1) if needle in line]
        if len(hits) != 1:
            raise ValueError(f"recheck source anchor {name}: {hits}")
        found[name] = hits[0]
    return found


def check(config, training, metadata):
    model = training["model"]
    for key in ("num_hidden_layers", "first_k_dense_replace", "q_lora_rank", "kv_lora_rank",
                "qk_rope_head_dim", "hidden_size", "intermediate_size", "index_n_heads",
                "index_head_dim", "n_routed_experts", "moe_intermediate_size", "num_experts_per_tok"):
        if type(config[key]) is not int or type(model[key]) is not int or model[key] != config[key]:
            raise ValueError(f"configuration mismatch: {key}")
    if (config["model_type"] != "Xing4.1-Preview" or model["model_type"] != config["model_type"]
            or model["architectures"] != "Xing4ForCausalLM" or model["num_hidden_layers"] != 45
            or model["experimental_attention_variant"] != "dsa"
            or model["dsa_indexer_topk_freq"] != 1 or model["compute_dtype"] != "bfloat16"
            or model["moe_grouped_gemm"] is not True
            or not 0 < model["first_k_dense_replace"] < 45):
        raise ValueError("unsupported branch; inspect layer plan manually")
    records = metadata["state_dict_metadata"]
    layers = {int(m[1]) for k in records if (m := re.match(r"^decoder\.layers\.(\d+)\.", k))}
    if layers != set(range(45)):
        raise ValueError("incomplete or unexpected decoder layer ids")
    h, f, e = model["hidden_size"], model["intermediate_size"], model["moe_intermediate_size"]
    width = model["q_lora_rank"] + model["kv_lora_rank"] + model["qk_rope_head_dim"]
    groups = {"dense": [], "moe": []}
    for i in sorted(layers):
        prefix = f"decoder.layers.{i}."
        dense = i < model["first_k_dense_replace"]
        if prefix + (EXPERT if dense else DENSE) in records:
            raise ValueError(f"conflicting layer type at {i}")
        expected = {QKV: [width, h], INDEX: [model["index_n_heads"] * model["index_head_dim"],
                                            model["q_lora_rank"]]}
        if dense:
            expected.update({DENSE: [2*f, h], "mlp.linear_fc2.weight": [h, f]})
        else:
            n = model["n_routed_experts"]
            expected.update({EXPERT: [n, h, 2*e], "mlp.experts.weight2": [n, e, h],
                             "mlp.shared_experts.linear_fc1.weight": [2*e, h]})
        for suffix, shape in expected.items():
            item = records.get(prefix + suffix, {})
            if item.get("global_shape") != shape or item.get("properties", {}).get("dtype") != "BFloat16":
                raise ValueError(f"missing or incompatible weight: {prefix}{suffix}")
        groups["dense" if dense else "moe"].append(i)
    return dict(layer_ids=groups, qkv_weight_shape=[width, h], sequence_length=model["seq_length"],
                parallelism=training["parallelism"], recompute=training["recompute"],
                scope="static candidates only; runtime implementation and stream unverified")


def main():
    import yaml
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "training", "metadata"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--mindformers", type=Path)
    args = parser.parse_args()
    try:
        result = check(json.loads(args.config.read_text(), object_pairs_hook=unique),
                       yaml.safe_load(args.training.read_text()),
                       json.loads(args.metadata.read_text(), object_pairs_hook=unique))
        if args.mindformers:
            result["source_lines"] = locate(args.mindformers)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (KeyError, ValueError, TypeError, AttributeError, OSError, yaml.YAMLError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
