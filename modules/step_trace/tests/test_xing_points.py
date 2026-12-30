import unittest
from modules.step_trace.lab.xing_points import DENSE, EXPERT, INDEX, QKV, check


def fixture():
    model = dict(model_type="Xing4.1-Preview", architectures="Xing4ForCausalLM", num_hidden_layers=45,
                 first_k_dense_replace=3, q_lora_rank=1536, kv_lora_rank=512, qk_rope_head_dim=64,
                 hidden_size=4096, intermediate_size=18432, index_n_heads=64, index_head_dim=128,
                 n_routed_experts=256, moe_intermediate_size=2048, num_experts_per_tok=8,
                 experimental_attention_variant="dsa", dsa_indexer_topk_freq=1, compute_dtype="bfloat16",
                 moe_grouped_gemm=True, seq_length=4096)
    records = {}
    for i in range(45):
        shapes = {QKV: [2112, 4096], INDEX: [8192, 1536]}
        if i < 3:
            shapes.update({DENSE: [36864, 4096], "mlp.linear_fc2.weight": [4096, 18432]})
        else:
            shapes.update({EXPERT: [256, 4096, 4096], "mlp.experts.weight2": [256, 2048, 4096],
                           "mlp.shared_experts.linear_fc1.weight": [4096, 4096]})
        for name, shape in shapes.items():
            records[f"decoder.layers.{i}.{name}"] = dict(global_shape=shape, properties=dict(dtype="BFloat16"))
    return model.copy(), dict(model=model, parallelism={}, recompute={}), dict(state_dict_metadata=records)


class XingPointTests(unittest.TestCase):
    def test_all_layers(self):
        config, training, metadata = fixture()
        metadata["state_dict_metadata"]["mtp.layers.0.transformer_layer."+QKV] = {}
        result = check(config, training, metadata)
        self.assertEqual(result["layer_ids"]["dense"], [0, 1, 2])
        self.assertEqual(result["layer_ids"]["moe"], list(range(3, 45)))
        self.assertEqual(result["qkv_weight_shape"], [2112, 4096])

    def test_wrong_snapshot(self):
        cfg, run, meta = fixture()
        with self.assertRaises(ValueError):
            check(dict(cfg, first_k_dense_replace=2), run, meta)
        run["model"]["dsa_indexer_topk_freq"] = 2
        with self.assertRaises(ValueError):
            check(cfg, run, meta)

    def test_incomplete_or_mixed_weights(self):
        for name in (QKV, INDEX, EXPERT):
            config, training, metadata = fixture()
            del metadata["state_dict_metadata"]["decoder.layers.22."+name]
            with self.assertRaises(ValueError):
                check(config, training, metadata)
        config, training, metadata = fixture()
        metadata["state_dict_metadata"]["decoder.layers.2."+EXPERT] = {}
        with self.assertRaises(ValueError):
            check(config, training, metadata)
