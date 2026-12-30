"""Offline four-layer HSDP experiment. No device access or training hooks."""
from dataclasses import dataclass
from .model import check

CASES = ("healthy", "skew", "compute", "tp", "cp", "ep", "hidden", "fabric", "unmapped")


@dataclass(slots=True)
class Event:
    start: int
    end: int
    parents: tuple
    work: int = 0


def groups(topo):
    """Overlay the simulated shard group with orthogonal 2 x 2 x 4 tiles."""
    result = {}
    for domain, ranks in topo["shards"].items():
        check(len(ranks) % 16 == 0, "width must be a multiple of 16")
        for i, rank in enumerate(ranks):
            check(topo["ranks"][rank]["domain"] == domain, "domain")
            for axis, stride, size in (("tp", 1, 2), ("cp", 2, 2), ("ep", 4, 4)):
                anchor = i - (i // stride % size) * stride
                result.setdefault((axis, ranks[anchor]), []).append(rank)
    return result


def build(topo, case, target, *, count=1, inject_mb=0, inject_layer=2):
    """Accumulate locally across serial microbatches; reduce on the last only."""
    check(type(count) is int and count > 0 and type(inject_mb) is int
          and 0 <= inject_mb < count, "microbatch")
    check(case not in ("fabric", "unmapped") or inject_mb == count-1,
          "cross-domain gradients exist only on final microbatch")
    check(type(inject_layer) is int and 0 <= inject_layer < 4, "layer")
    check(case in CASES and target in topo["ranks"], "scenario or target")
    ranks = topo["ranks"]
    tiles = groups(topo)
    by_axis = {k: [(g, rs) for (axis, g), rs in tiles.items() if k == axis]
               for k in ("tp", "cp", "ep")}
    events = {}

    def key_for(key):
        if count == 1 or key.startswith("update/"):
            return key
        phase, rest = key.split("/", 1)
        return f"{phase}/mb{mb}/{rest}"

    def add(key, duration, parents=(), work=0):
        key = key_for(key)
        deps = tuple(parents)
        start = max((events[d].end for d in deps), default=0)
        events[key] = Event(start, start+duration, deps, work)
        return key

    paths = {pos: "uplink-"+str(i//2) for i, pos in enumerate(topo["copies"])}
    affected = paths[ranks[target]["position"]]
    final_ar = {}
    ready = {}
    for mb in range(count):
        active = case if mb == inject_mb else "healthy"
        ready = {r: add("input/"+r, 10, (ready[r],) if mb else ()) for r in ranks}
        for layer in range(4):
            for domain, members in topo["shards"].items():
                ag = add(f"weights/{layer}/{domain}", 6, (ready[r] for r in members))
                for r in members:
                    ready[r] = add(f"attention/{layer}/{r}", 8, (ag,))
            for axis in ("cp", "tp", "ep"):
                for leader, members in by_axis[axis]:
                    delay = 20 if layer == inject_layer and active == axis and target in members else 0
                    collective = add(f"{axis}/{layer}/{leader}", 3+delay,
                                     (ready[r] for r in members))
                    for r in members:
                        ready[r] = collective
                    if axis != "ep":
                        continue
                    # Transfer 40 of one peer's routed tokens to the busiest expert.
                    skew = active == "skew" and layer == inject_layer and target in members
                    donor = members[(members.index(target)+1) % 4] if skew else None
                    for r in members:
                        work = 64 + (40 if skew and r == target else -40 if r == donor else 0)
                        extra = 20 if layer == inject_layer and active == "compute" and r == target else 0
                        ready[r] = add(f"expert/{layer}/{r}", work//2+extra, (collective,), work)
                    combine = add(f"combine/{layer}/{leader}", 3, (ready[r] for r in members))
                    for r in members:
                        ready[r] = combine

        ready = {r: add("loss/"+r, 4, (ready[r],)) for r in ranks}
        for layer in reversed(range(4)):
            for domain, members in topo["shards"].items():
                deps = ((ready[r] for r in members) if layer == 3 else
                        (key_for(f"launch/{layer+1}/{domain}"),))
                extra = 4 if active == "hidden" and layer == 0 and target in members else 0
                ag = add(f"ag/{layer}/{domain}", 6+extra, deps)
                launch = add(f"launch/{layer}/{domain}", 0, [ag]+[ready[r] for r in members])
                for r in members:
                    ready[r] = add(f"backward/{layer}/{r}", 20, (launch,))
                if mb == count-1:
                    add(f"rs/{layer}/{domain}", 5, (ready[r] for r in members))
            if mb != count-1:
                continue
            for pos, members in topo["copies"].items():
                deps = [key_for(f"rs/{layer}/"+ranks[r]["domain"]) for r in members]
                if pos in final_ar:
                    deps.append(final_ar[pos])
                extra = 20 if (active in ("fabric", "unmapped") and layer == 1
                               and paths[pos] == affected) else 0
                final_ar[pos] = add(f"ar/{layer}/{pos}", 25+extra, deps)
    for r, binding in ranks.items():
        add("update/"+r, 5, (ready[r], final_ar[binding["position"]]))
    return dict(events=events, paths={} if case == "unmapped" else paths,
                alarms=[affected] if case in ("fabric", "unmapped") else [])


def diagnose(reference, sample):
    """Only the observed intervals, dependencies and independent path evidence are used."""
    events = sample["events"]
    check(events.keys() == reference.keys(), "activity coverage")
    finish = normal = 0
    for k, e in events.items():
        check(e.parents == reference[k].parents and e.end >= e.start, "activity")
        check(e.start == max((events[p].end for p in e.parents), default=0), "dependency")
        if k.startswith("update/"):
            finish = max(finish, e.end)
            normal = max(normal, reference[k].end)
    result = dict(step=finish, delta=finish-normal, verdict="无明显慢步", evidence=[])
    if finish-normal <= 10:
        return result
    pending = [k for k, e in events.items() if k.startswith("update/") and e.end == finish]
    seen, causes = set(), []
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        event, base = events[key], reference[key]
        if event.end-event.start > base.end-base.start+10:
            causes.append(key)
        pending.extend(p for p in event.parents if events[p].end == event.start)
    causes.sort()
    verdict = "多因或未知"
    if causes and all(k.startswith("ar/") for k in causes):
        positions = {k.split("/")[-1] for k in causes}
        paths = {sample.get("paths", {}).get(p) for p in positions}
        verdict = "跨域通信组"
        if len(positions) > 1 and len(paths) == 1 and None not in paths:
            link = next(iter(paths))
            if link in sample.get("alarms", ()):
                verdict = "共享路径候选 · "+link
    elif len(causes) == 1:
        key = causes[0]
        axis = key.split("/")[0]
        if axis == "expert":
            verdict = "专家负载变化" if events[key].work != reference[key].work else "专家计算候选"
        elif axis in ("cp", "tp", "ep"):
            verdict = axis.upper()+" 通信组"
    return dict(result, verdict=verdict, evidence=causes)
