"""Generate alarm-free training telemetry and a separately held evaluation key."""
import argparse
import json
import random
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from modules.common.json_file import save_json
from modules.simulation.src.generate_fault_telemetry import write_openmetrics
from modules.simulation.src.generate_training_topology import devices, topology

INDEX = "sre-training-blind-replay"
CASES = ("normal", "mild", "intermittent", "shared_node", "concurrent", "sparse", "pure_wait", "uniform")


def generate(root, seed, namespace, index, start):
    rng = random.Random(seed)
    assets = {card["rank"]: (host["id"], card["id"]) for _, _, host, card in devices(topology())}
    ranks = sorted(assets)
    hosts = defaultdict(list)
    cohorts = defaultdict(list)
    labels = {}
    for rank, (host, _) in assets.items():
        hosts[host].append(rank)
        role = f"stage-{rank // 384}"
        group = f"dp-{(rank % 384) // 64}"
        cohorts[role, group].append(rank)
        labels[rank] = {"rank": str(rank), "role": role, "group_id": group}
    layout = [{"role": role, "group_id": group, "members": members} for (role, group), members in cohorts.items()]
    root.mkdir(parents=True, exist_ok=True)
    (root / "backend").mkdir(exist_ok=True)
    cases = list(CASES)
    rng.shuffle(cases)
    manifest, answers, samples = [], [], []
    with (root / "backend" / "events.bulk.ndjson").open("w") as output:
        def event(document):
            suffix = document.get("rank", "step")
            identifier = f"{document['run_id']}-{document['step_id']}-{suffix}"
            output.write(json.dumps({"index": {"_index": index, "_id": identifier}}) + "\n")
            output.write(json.dumps(document, separators=(",", ":")) + "\n")

        for slot, case in enumerate(cases):
            identity = {"cluster_id": "synthetic-a3", "namespace": namespace,
                        "run_id": f"blind-{seed}-{slot:02}", "attempt_id": "attempt-1"}
            scope = dict(identity, source="synthetic")
            directory = root / "input" / "topology"
            for key in identity.values():
                directory /= key
            affected = (rng.choice(list(hosts.values())) if case == "shared_node" else
                        rng.sample(ranks, 2 if case == "concurrent" else 1)
                        if case in {"mild", "intermittent", "concurrent", "sparse"} else [])
            decoys = rng.sample(sorted(set(ranks) - set(affected)), 16)
            missing = set(rng.sample(sorted(set(ranks) - set(affected)), 600 if case == "sparse" else 12))
            if case == "sparse":
                missing.update(affected)
            rank_baseline = {rank: 140 + (rank // 384) * 20 + rng.uniform(-10, 10) for rank in ranks}
            spike = rng.choice(sorted(set(ranks) - set(decoys) - set(affected)))
            for step in range(1, 11):
                observed = start + timedelta(seconds=slot * 60 + step)
                millis = round(observed.timestamp() * 1000)
                duration = 250 + rng.uniform(-2, 2)
                if case != "normal" and 7 <= step <= 9:
                    duration += 30
                # Step 10 carries a new spike beyond the allowed observation cutoff.
                if step == 10:
                    duration += 110
                row = dict(scope, kind="step", step_id=str(step), stage="train", config="a3-blind-v1",
                           tokens=1_048_576, completed=True, baseline=step <= 6,
                           duration_ms=round(duration, 3))
                row["@timestamp"] = observed.isoformat()
                if step >= 9:
                    row.update(expected_ranks=ranks, rank_layout=layout)
                event(row)
                samples.append({"metric": "sre_sim_training_step_duration_seconds", "labels": scope,
                                "timestamp_ms": millis, "value": row["duration_ms"] / 1000})
                for rank in ranks:
                    if step > 6 and rank in missing:
                        continue
                    expected = rank_baseline[rank]
                    extra = 0
                    if 7 <= step <= 9:
                        if case == "uniform":
                            extra = 28
                        elif rank in affected and (case != "intermittent" or step != 8):
                            extra = 13 if case == "mild" else 28
                        elif rank == spike and step == 9:
                            extra = 60
                    if step == 10 and rank in decoys:
                        extra = 95
                    rank_labels = dict(scope, **labels[rank])
                    for name, value in (("progress", expected + extra + rng.uniform(-1.5, 1.5)),
                                        ("sync_wait", 5 + (55 if step >= 7 and rank in decoys else 0))):
                        samples.append({"metric": f"sre_sim_rank_{name}_seconds", "labels": rank_labels,
                                        "timestamp_ms": millis, "value": round(value / 1000, 6)})
                    if step == 9 and case != "mild":
                        node, npu = assets[rank]
                        detail = {key: row[key] for key in (*scope, "step_id", "@timestamp")}
                        event(dict(detail, kind="rank_phase_detail", rank=rank, phase="compute", comparable=True,
                                   healthy_ms=round(expected * .6, 3), duration_ms=round(expected * .6 + extra, 3),
                                   node=node, physical_npu=npu, pod_uid=f"{identity['run_id']}-{node}"))
            for rank, (node, npu) in assets.items():
                binding = {"node": node, "node_uid": node, "physical_npu": npu,
                           "pod_uid": f"{identity['run_id']}-{node}", "source": "synthetic",
                           "communication_groups": [f"{labels[rank]['role']}/{labels[rank]['group_id']}"],
                           "valid_from": start.isoformat(), "valid_to": None}
                save_json(directory / f"{rank}.json", {"identity": identity, "rank": rank, "bindings": [binding]})
            manifest.append({"identity": dict(identity, step_id="9"),
                             "event_time": (start + timedelta(seconds=slot * 60 + 9)).isoformat()})
            answers.append({"run_id": identity["run_id"], "case": case,
                            "affected": sorted(affected), "wait_only_ranks": decoys})
    # Keep each metric series contiguous for promtool's OpenMetrics importer.
    samples.sort(key=lambda row: (row["metric"], tuple(row["labels"].values()), row["timestamp_ms"]))
    write_openmetrics(root / "backend" / "metrics.openmetrics", samples)
    save_json(root / "manifest.json", {"cases": manifest, "expected_ranks": len(ranks)})

    return {"cases": answers}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--answer-key", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=41)
    parser.add_argument("--namespace", default="training")
    parser.add_argument("--index", default=INDEX)
    args = parser.parse_args()
    if args.answer_key.resolve().is_relative_to(args.root.resolve()):
        parser.error("evaluation key must live outside the replay dataset")
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=12)
    answers = generate(args.root, args.seed, args.namespace, args.index, start)
    save_json(args.answer_key, answers)


if __name__ == "__main__":
    main()
