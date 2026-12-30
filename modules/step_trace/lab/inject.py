"""Offline Xing mesh and fault injection. No diagnosis imports or runtime instrumentation."""
import json
import random
from pathlib import Path

from modules.step_trace.lab.xing.xing_topology import build

DEFAULT = Path(__file__).parents[1] / "fixtures/xing/config.json"
CASES = {
    "healthy": "正常训练", "transient": "单步抖动", "compute": "单卡计算退化",
    "host": "主机调度退化", "data": "取数阻塞", "same_node": "同机双卡",
    "within": "同 CP 组双机", "across": "跨 CP 组三机", "wait": "TP 迟到与等待传播", "cp_wait": "CP 跨机等待传播",
    "shared": "TP 传输变慢", "common": "CP 全组共同偏移", "work": "工作量偏斜",
    "late": "阶段明细晚到", "unordered": "记录乱序", "missing": "进度缺失",
    "unbound": "事故绑定缺失", "one_step": "只有目标步明细", "no_signal": "缺设备旁证",
    "too_many": "九机并发超出明细预算", "confounded": "负载不可比且设备降频",
}


def cluster(size, per_node=8, config=None):
    if config is None:
        config = json.loads(DEFAULT.read_text())
        if size not in (1024, 8192):
            raise ValueError("provide an explicit topology for another size")
        if size == 8192:
            config.update(world_size=size, version="lab-replica32")
            config["dimensions"]["replica"] = 32
    mesh = build(config)
    if size != mesh["world_size"] or type(per_node) is not int or per_node < 1 or size % per_node:
        raise ValueError("incompatible node layout")
    groups = mesh["views"]
    assets = []
    for item in mesh["ranks"]:
        rank = item["rank"]
        host = f'n{rank // per_node:04}'
        binding = item["binding"] or dict(node=host, node_uid="uid-"+host, physical_npu=f'{host}-{rank % per_node}',
                                          pod_uid="pod-"+host)
        assets.append([binding[k] for k in ("node", "node_uid", "physical_npu", "pod_uid")])
    if config["bindings"] and len(config["bindings"]) != size:
        raise ValueError("do not mix supplied and generated bindings")
    if len({(a[1], a[2]) for a in assets}) != size or not all(
            isinstance(v, str) and v for a in assets for v in a):
        raise ValueError("incomplete or ambiguous device inventory")
    cp = list(groups["cp"]["members"].values())
    tp = list(groups["tp"]["members"].values())
    if min(map(len, cp)) < 8 or min(map(len, tp)) < 2:
        raise ValueError("this suite needs CP cohorts of at least 8 and nontrivial TP")
    return dict(cp=cp, tp=tp, assets=assets, version=mesh["version"])


def inject(mesh, case, seed, *, existing=True):
    """Return separate telemetry and scoring key. Every rank has the same observation plan."""
    if case not in CASES:
        raise ValueError("unknown scenario")
    rng = random.Random(seed)
    cp, assets = mesh["cp"], mesh["assets"]
    size = len(assets)
    uid = [row[1] for row in assets]
    probe = rng.choice(mesh["tp"])
    context = next(group for group in cp if probe[0] in group)
    reserved = {uid[x] for x in probe + context}
    pool = [r for r in range(size) if uid[r] not in reserved]
    if not pool:
        raise ValueError("no host outside the monitored TP and CP groups")
    rng.shuffle(pool)
    anchor = pool[0]
    cohort = {r: i for i, group in enumerate(cp) for r in group}
    peers = cp[cohort[anchor]]
    local = [anchor]
    if case in ("wait", "cp_wait"):
        local = [rng.choice(probe) if case == "wait" else rng.choice([x for x in context if x not in probe])]
    elif case == "same_node":
        same = [r for r in pool if r != anchor and uid[r] == uid[anchor]]
        if not same:
            raise ValueError("same_node requires a second rank on the selected host")
        local.append(same[0])
    elif case == "within":
        other = [r for r in peers if uid[r] != uid[anchor]]
        if not other:
            raise ValueError("within requires two hosts in the same CP cohort")
        local.append(other[0])
    elif case in ("across", "too_many"):
        for rank in pool:
            if uid[rank] not in {uid[r] for r in local} and cohort[rank] not in {cohort[r] for r in local}:
                local.append(rank)
                if len(local) == (3 if case == "across" else 9):
                    break
        if len(local) != (3 if case == "across" else 9):
            raise ValueError("not enough independent hosts and cohorts")
    if case in ("healthy", "shared", "common", "transient", "work", "confounded"):
        local = []

    expected = sorted({uid[r] for r in local})
    observed_group = set(context if local and local[0] in context else []) | set(probe if case == "wait" else [])
    controls = sorted({uid[r] for r in observed_group} - set(expected)) if case in ("wait", "cp_wait") else []
    key = dict(case=case, seed=seed, truth=expected, waiting_nodes=controls,
               ranks=local, size=size, mode="existing" if existing else "basic")
    # Synthetic scalar measurements only. No op trace, activity graph, or fault labels.
    # The frame models a backend store. Detailed counters are selected only by the reader.
    baseline = [rng.randint(117, 123) for _ in assets]
    progress = [[value + rng.randint(-1, 1) for _ in range(8)] for value in baseline]
    # Synthetic compute, host and data spans are local by construction, before communication.
    phases = [[[50, 20, 10, 100, True] for _ in range(3)] for _ in assets] if existing else []
    clock = [1500] * size
    psi = dict.fromkeys(uid, 20)
    io = dict.fromkeys(uid, 2)
    affected = set(local)
    if case == "common":
        affected.update(peers)
    elif case in ("transient", "work", "confounded"):
        affected.add(anchor)
    for r in sorted(affected):
        phase = 2 if case == "data" else 1 if case == "host" else 0
        delta = rng.randint(36, 50)
        for i in range(3):
            if case == "transient" and i < 2:
                continue
            progress[r][5+i] += delta
            if existing:
                phases[r][i][phase] += delta
                if case in ("work", "confounded"):
                    phases[r][i][3] = 180
        if case == "host":
            psi[uid[r]] = 300
        elif case == "data":
            io[uid[r]] = 40
        elif case not in ("common", "work", "no_signal"):
            clock[r] = 950

    transfer = 65 if case == "shared" else 20
    durations = [max(row[i] for row in progress) + 80 + (transfer-20 if i >= 5 else 0)
                 for i in range(8)]
    operations = []
    for axis, members, elapsed in (("tp", probe, transfer), ("cp", context, 20)):
        arrivals = [progress[r][-1] for r in members]
        if existing and (max(arrivals)-min(arrivals) > 12 or elapsed > 25):
            operations.append(dict(members=members, ready_ms=dict(zip(map(str, members), arrivals)),
                                   group_id=axis+"-"+str(members[0]), sequence_id="8:0", transfer_ms=elapsed,
                                   healthy_transfer_ms=20, same_operation_and_bytes=True,
                                   clock_error_ms=1, clock_alignment_ref="lab-clock", healthy_arrival_skew_ms=12))
    if case == "missing":
        progress[anchor][5:] = [None] * 3
    if existing and case == "one_step":
        for rows in phases:
            rows[:2] = [None, None]
    inventory = list(assets)
    if case == "unbound":
        inventory[anchor] = None
    times, tick = [], 1767225600000
    for i, ms in enumerate(durations):
        tick += 15000 if i < 5 else ms
        times.append(tick)
    order = list(range(8))
    if case == "unordered":
        rng.shuffle(order)
    # Per-device frequency (MHz), per-host pressure (per mille) and storage latency (ms).
    data = dict(times=times, durations=durations, order=order, layout=cp, inventory=inventory,
                progress=progress if existing else [], phases=phases, operations=operations,
                healthy=dict(phases=[50, 20, 10], work=100, frequency=1500, pressure=20, storage=2),
                frequency=clock, pressure=psi, storage=io, detail_delay_ms=2500 if case == "late" else 0)
    return data, key
