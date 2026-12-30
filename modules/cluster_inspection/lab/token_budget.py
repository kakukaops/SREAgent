"""Offline, reproducible sizing only. No LLM calls. Optional tiktoken dependency."""
import argparse
import json
from pathlib import Path

from ..src.batch import compact, encode, run_batch

METRICS = [
    "npu_chip_info_health_status", "npu_chip_info_network_status", "npu_chip_info_temperature",
    "npu_chip_info_power", "npu_chip_info_voltage", "npu_chip_info_aicore_current_freq",
    "npu_chip_info_hbm_used_memory", "npu_chip_info_hbm_total_memory",
]
SKILL = Path(__file__).parents[1] / "skills/training-inspection/SKILL.md"


def example(size, signals):
    """One Die per node. Only the chip health flag varies."""
    plan = dict(batch_id="inspection-001", cluster_id="lab-a3", source="synthetic",
                start_ms=1767225600000, end_ms=1767225900000, metrics=METRICS,
                inventory=[dict(node_uid=f"node-{i:04d}", vdie_id="0") for i in range(size)])

    def fetch(source, path, fields, timeout):
        if source == "es":
            return dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                        hits=dict(total=dict(value=0, relation="eq"), hits=[]))
        name = fields["query"].split("{")[0]
        normal = ["1", "1", "62", "285", "0.86", "1600", "46080", "65536"][METRICS.index(name)]
        rows = [dict(metric=dict(__name__=name, cluster_id=plan["cluster_id"], **labels),
                     values=[[1767225600, normal],
                             [1767225900, "0" if name == METRICS[0] and i < signals else normal]])
                for i, labels in enumerate(plan["inventory"])]
        return dict(status="success", data=dict(resultType="matrix", result=rows))

    return run_batch(plan, fetch=fetch, trusted_prom=True)


def estimate(skill, observation, fixed, followups=0, detail=800, answer=400):
    return estimate_rounds(skill, [observation] + [detail] * followups, fixed, answer)


def estimate_rounds(skill, observations, fixed=2000, answer=400):
    """Assume fresh chat, no prompt cache discount and one tool call per round."""
    inputs, outputs = [], []
    context = fixed
    for tokens in [skill, *observations]:
        inputs.append(context)
        outputs.append(60)
        context += 60 + tokens
    inputs.append(context)
    outputs.append(answer)
    return dict(calls=len(inputs), input=sum(inputs), output=sum(outputs),
                total=sum(inputs)+sum(outputs), peak=max(a+b for a, b in zip(inputs, outputs)))


def main():
    import tiktoken

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoding", default="o200k_base")
    parser.add_argument("--fixed", type=int, default=2000, help="initial prompt, user, schemas, history")
    parser.add_argument("--detail", type=int, default=800, help="tokens per extra lookup")
    parser.add_argument("--answer", type=int, default=400)
    args = parser.parse_args()
    if min(args.fixed, args.detail, args.answer) < 0:
        parser.error("negative budget")
    enc = tiktoken.get_encoding(args.encoding)
    skill = len(enc.encode_ordinary(SKILL.read_text()))
    print(json.dumps(dict(encoding=args.encoding, skill=skill, fixed=args.fixed, detail=args.detail, answer=args.answer)))
    for size, signals in [(8, 0), (128, 0), (128, 2), (128, 128)]:
        report = example(size, signals)
        summary = compact(report)
        text = encode(summary)
        tokens = len(enc.encode_ordinary(text.decode()))
        print(json.dumps(dict(targets=size, signals=signals, shown=len(summary["examples"]), summary_bytes=len(text),
                              summary_tokens=tokens, report_tokens=len(enc.encode_ordinary(encode(report).decode())),
                              basic=estimate(skill, tokens, args.fixed, 0, args.detail, args.answer),
                              extended=estimate(skill, tokens, args.fixed, 2, args.detail, args.answer))))


if __name__ == "__main__":
    main()
