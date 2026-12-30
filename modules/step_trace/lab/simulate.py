"""Deterministic fixtures. Never pass scenario or injection labels to the analyzer."""
from .model import graph, prefix

CASES = ("healthy", "compute", "no_alarm", "input", "rs", "ar", "hidden",
         "work", "update", "missing", "clock", "mixed")
DURATION = dict(input=10, ag=8, forward=20, loss=5, backward=25, tail=25,
                rs=10, ar=10, update=5)


def topology(domains=32, width=256):
    if domains < 2 or width < 2:
        raise ValueError("at least two domains and two positions")
    ranks, shards, copies = {}, {}, {}
    for d in range(domains):
        for i in range(width):
            rank, domain, pos = str(d*width+i), f"D{d}", f"P{i}"
            ranks[rank] = dict(host=f"{domain}-H{i//8}", device=f"N{i%8}",
                               domain=domain, position=pos)
            shards.setdefault(domain, []).append(rank)
            copies.setdefault(pos, []).append(rank)
    return dict(ranks=ranks, shards=shards, copies=copies)


def simulate(topo, step, case="healthy", rank="0", *, count=1, inject_mb=0):
    if not 0 <= inject_mb < count:
        raise ValueError("injection microbatch")
    label = prefix(count, inject_mb)
    if case not in CASES:
        raise ValueError(case)
    binding = topo["ranks"][rank]
    extra = {}
    if case in ("compute", "no_alarm", "work", "mixed"):
        extra[label+"backward/"+rank] = 40
    if case in ("input", "mixed"):
        extra[label+"input/"+rank] = 40
    if case in ("rs", "hidden"):
        extra["rs/"+binding["domain"]] = 4 if case == "hidden" else 40
    if case == "ar":
        extra["ar/"+binding["position"]] = 40
    if case == "update":
        extra["update/"+rank] = 40
    events = {}
    for key, deps in graph(topo, count):
        start = max((events[d]["end"] for d in deps), default=0)
        end = start + DURATION[key.split("/")[-2]] + extra.get(key, 0)
        events[key] = dict(start=start, end=end, deps=deps)
    if case == "missing":
        del events[label+"backward/"+rank]
    work = dict.fromkeys(topo["ranks"], 4096)
    if case == "work":
        work[rank] *= 2
    alarms = []
    if case in ("compute", "mixed"):
        alarms.append(dict(host=binding["host"], device=binding["device"]))
    return dict(scope=dict(job="xing-lab", attempt="a1", generation="v1",
                           microbatches=count, segment="config1/layer_i/fusion0/op0"),
                step=step, topology=topo, events=events, work=work,
                alarms=alarms, aligned=case != "clock")
