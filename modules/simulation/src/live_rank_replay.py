"""Generate alarm-free rank timing from the live A3 placement fixture."""
from collections import defaultdict
from functools import lru_cache
import json
import math
import random

SCENARIOS = {
    "rank-mild": "单卡轻微拖尾",
    "rank-intermittent": "单卡间歇拖尾",
    "rank-shared-node": "同节点八卡共慢",
    "rank-concurrent": "两处同时拖尾",
    "rank-pure-wait": "纯同步等待（对照）",
    "rank-uniform": "全作业等幅变慢（对照）",
    "rank-sparse": "慢 Step 采样不足（对照）",
}
PROGRESS_METRIC = "sre_sim_rank_progress_seconds"
WAIT_METRIC = "sre_sim_rank_sync_wait_seconds"


@lru_cache(maxsize=4)
def placement(path, modified_ns):
    snapshot = json.loads(path.read_text())
    topology, layout = {}, []
    for pod in snapshot["pods"]:
        for switch in pod["switches"]:
            members = []
            role, group_id = pod["id"], switch["id"]
            for host in switch["hosts"]:
                for card in host["devices"]:
                    rank = card["rank"]
                    members.append(rank)
                    topology[str(rank)] = {
                        "node": host["id"], "physical_npu": card["id"], "node_uid": host["id"],
                        "communication_groups": [group_id],
                    }
            layout.append({"role": role, "group_id": group_id, "members": members})
    return {"topology": topology, "rank_layout": layout,
            "steps": [{"config": "a3-live-rank-v1", "tokens": 1_048_576, "stage": "train"}]}


def fault_plan(template, fault, seed):
    rng = random.Random(seed)
    hosts = defaultdict(list)
    for rank, binding in template["topology"].items():
        hosts[binding["node"]].append(int(rank))
    ranks = sorted(int(rank) for rank in template["topology"])
    affected = set()
    if fault == "rank-shared-node":
        affected.update(rng.choice(list(hosts.values())))
    elif fault in {"rank-mild", "rank-intermittent"}:
        affected.add(rng.choice(ranks))
    elif fault == "rank-concurrent":
        for host in rng.sample(list(hosts), 2):
            affected.add(rng.choice(hosts[host]))
    waiting = set(rng.sample(sorted(set(ranks) - affected), 16))
    sparse = set(rng.sample(ranks, len(ranks) * 2 // 5)) if fault == "rank-sparse" else set()
    return affected, waiting, sparse


def render_timing(template, fault, seed, scope, samples):
    affected, waiting, sparse = fault_plan(template, fault, seed)
    progress, waits = [], []
    for index, group in enumerate(template["rank_layout"]):
        group_labels = f',role={json.dumps(group["role"])},group_id={json.dumps(group["group_id"])}'
        for rank in group["members"]:
            labels = f'{scope}{group_labels},rank="{rank}"'
            expected = 55 + (index % 4) * 5 + rank % 7
            for step, (stamp, _) in enumerate(samples, 1):
                incident = 6 <= step <= 8
                if incident and rank in sparse:
                    continue
                extra = 0
                if incident and fault == "rank-uniform":
                    extra = 18
                if incident and rank in affected and (fault != "rank-intermittent" or step != 7):
                    extra = 13 if fault == "rank-mild" else 28
                measured = expected + extra + .7 * math.sin(rank + step)
                wait = 45 if incident and rank in waiting else 5
                progress.append(f"{PROGRESS_METRIC}{{{labels}}} {measured / 1000:.6f} {stamp * 1000}")
                waits.append(f"{WAIT_METRIC}{{{labels}}} {wait / 1000:.3f} {stamp * 1000}")
    return progress, waits
