"""Read-only source map. This does not import MindFormers or enable probes."""
import argparse
import ast
import hashlib
import json
from pathlib import Path

# MindFormers a4bca260. A matching file alone never establishes runtime isolation.
TRAINER = "mindformers/trainer/trainer.py"
UTILS = "mindformers/trainer/utils.py"
EXPERT = "mindformers/transformers/moe/experts.py"
MUON = "mindformers/optimizer/muon.py"
CONFIG = "configs/xing4/pretrain_xing4_285b.yaml"
REVIEWED = {
    TRAINER: "a2d00d89c908b1ab5896b46d19df2992b3803f9931843c816dfd308db4cebd90",
    UTILS: "e63f0513562a6003a7d316fe58b14cf7139e1dd0c38c0efd8481cca8cfea7207",
    EXPERT: "2d0b16d3ebcdb462f0048ff17aeb13f7c3a94549ba0bf4770c588b4d676d1b62",
    MUON: "c7bcfbf303cf0e0101efaef886922764e9cbd07a8938cc895ba62778d58fe3d8",
    CONFIG: "c8baca519d139a8909943ae590a35ed64a07da441d81edf2e3741986cd9f1d4e",
}
# Each item is a Python call site, never a device timestamp.
SITES = {
    TRAINER: [
        ("read", "Trainer._get_batch_naive", "next"),
        ("read_redundant_removed", "Trainer._get_batch_remove_redundant", "next"),
        ("read_source", "Trainer._get_batch_data_broadcast", "next"),
        ("forward", "Trainer._forward_backward", "self.compute_loss"),
        ("backward", "Trainer._forward_backward", "loss.backward"),
        ("per_token_backward", "Trainer._forward_backward", "numerator.backward"),
        ("optimizer", "Trainer._optimizer_update", "self.optimizer"),
        ("loss_reduce", "Trainer.training_step", "all_reduce"),
    ],
    UTILS: [
        ("local_norm", "_calculate_global_grad_norm", "_compute_grad_norm_sq_fused"),
        ("world_norm", "_calculate_global_grad_norm", "all_reduce"),
    ],
    EXPERT: [("expert_batch", "GroupedMLP.construct", "self.experts_forward")],
    MUON: [
        ("owner_materialize", "_run_muon_batched._flush_owner_ns", "_materialize_full_tensor"),
        ("owner_batch", "_run_muon_batched._flush_owner_ns", "_apply_muon_ns_batched"),
        ("owner_gather_wait", "_run_muon_batched", "gather_shared.wait"),
        ("owner_scatter_wait", "_run_muon_batched", "scatter_shared.wait"),
    ],
}


class Calls(ast.NodeVisitor):
    def __init__(self):
        self.path = []
        self.calls = {}

    def visit_FunctionDef(self, node):
        self.path.append(node.name)
        self.generic_visit(node)
        self.path.pop()

    visit_ClassDef = visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node):
        if isinstance(node.func, (ast.Attribute, ast.Name)):
            key = (".".join(self.path), ast.unparse(node.func))
            self.calls.setdefault(key, []).append([node.lineno, node.end_lineno])
        self.generic_visit(node)


def inspect_tree(root):
    result = {}
    for name, digest in REVIEWED.items():
        try:
            raw = (root / name).read_bytes()
            calls = Calls()
            if name != CONFIG:
                calls.visit(ast.parse(raw))
        except (OSError, SyntaxError, ValueError):
            result[name] = {"status": "unavailable"}
            continue
        sites = {label: calls.calls.get((scope, target), []) for label, scope, target in SITES.get(name, [])}
        matched = hashlib.sha256(raw).hexdigest() == digest and all(len(v) == 1 for v in sites.values())
        result[name] = {"status": "snapshot_match" if matched else "review_required", "lines": sites}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    print(json.dumps(inspect_tree(parser.parse_args().root), indent=2))
