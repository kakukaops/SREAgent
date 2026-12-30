"""Logical activity graph for one segment of a successful update."""
from math import isfinite


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _single(topo):
    """Yield activity ID and exact predecessors in topological order."""
    shards, copies = topo["shards"], topo["copies"]
    ranks = topo["ranks"]
    check(bool(ranks), "empty topology")
    for groups in (shards, copies):
        flat = [r for members in groups.values() for r in members]
        check(len(flat) == len(ranks) and set(flat) == set(ranks), "membership")
        check(all(groups.values()), "empty group")
    for g, members in shards.items():
        check(all(ranks[r]["domain"] == g for r in members), "domain")
        yield "ag/"+g, []
    for r, binding in ranks.items():
        check(all(binding[k] for k in ("domain", "host", "device", "position")), "binding")
        yield "input/"+r, []
        yield "forward/"+r, ["input/"+r, "ag/"+binding["domain"]]
        yield "loss/"+r, ["forward/"+r]
        yield "backward/"+r, ["loss/"+r]
        yield "tail/"+r, ["backward/"+r]
    for g, members in shards.items():
        yield "rs/"+g, ["backward/"+r for r in members]
    for g, members in copies.items():
        check(all(ranks[r]["position"] == g for r in members), "shard position")
        domains = [ranks[r]["domain"] for r in members]
        check(len(set(domains)) == len(domains), "duplicate domain")
        yield "ar/"+g, ["rs/"+d for d in domains]
    for r, binding in ranks.items():
        yield "update/"+r, ["tail/"+r, "ar/"+binding["position"]]


def prefix(count, mb):
    return "" if count == 1 else f"mb{mb}/"


def graph(topo, count=1):
    """Serial accumulation, resident weights, one final gradient synchronization."""
    check(type(count) is int and count >= 1, "microbatch count")
    if count == 1:
        yield from _single(topo)
        return
    for mb in range(count):
        label = prefix(count, mb)
        for key, deps in _single(topo):
            phase, owner = key.split("/")
            if phase == "ag":
                if mb == 0:
                    yield key, deps
            elif phase in ("ar", "rs", "update"):
                if mb == count-1:
                    yield key, [label+d if d.startswith(("backward/", "tail/")) else d
                                for d in deps]
            else:
                parents = [d if d.startswith("ag/") else label+d for d in deps]
                if phase == "input" and mb:
                    parents.append(prefix(count, mb-1)+"tail/"+owner)
                yield label+key, parents


def last_tail(trace):
    count = trace["scope"].get("microbatches", 1)
    return prefix(count, count-1)+"tail/"


def validate(trace):
    check(trace["aligned"] is True, "clock")
    events = trace["events"]
    check(type(trace["step"]) is int and trace["step"] >= 0, "step")
    check(all(trace["scope"][k] for k in ("job", "attempt", "generation", "segment")), "scope")
    count = 0
    for key, deps in graph(trace["topology"], trace["scope"].get("microbatches", 1)):
        e = events[key]
        check(e["deps"] == deps, "dependency "+key)
        start, end = e["start"], e["end"]
        check(all(type(v) in (int, float) and isfinite(v) for v in (start, end)), "time")
        check(start == max((events[d]["end"] for d in deps), default=0)
              and start <= end, "interval "+key)
        count += 1
    check(count == len(events), "unexpected activity")
    for r in trace["topology"]["ranks"]:
        check(type(trace["work"][r]) is int and trace["work"][r] > 0, "work")


def summary(trace):
    events = trace["events"]
    ranks = trace["topology"]["ranks"]
    return dict(step_ms=max(events["update/"+r]["end"] for r in ranks),
                wait_ms=max(events["update/"+r]["start"]-events[last_tail(trace)+r]["end"]
                            for r in ranks))


def inspect_step(base, sample):
    """Use only observations. Equal finish times may have multiple critical parents."""
    check(sample["scope"] == base["scope"] and sample["topology"] == base["topology"],
          "scope or topology changed")
    validate(sample)
    stats = summary(sample)
    delta = stats["step_ms"] - summary(base)["step_ms"]
    result = dict(**stats, delta_ms=delta, verdict="正常", target="-", path=[])
    if delta <= 10:
        return result
    events = sample["events"]
    ranks = sample["topology"]["ranks"]
    pending = [(key, [key]) for key in ("update/"+r for r in ranks)
               if events[key]["end"] == stats["step_ms"]]
    seen, causes = set(), {}
    while pending:
        key, path = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        e, ref = events[key], base["events"][key]
        if (e["end"] - e["start"]) - (ref["end"] - ref["start"]) > 10:
            causes[key] = path[::-1]
        for dep in e["deps"]:
            if events[dep]["end"] == e["start"]:
                pending.append((dep, path+[dep]))
    if len(causes) != 1:
        return dict(result, verdict="多因或未知", causes=sorted(causes))
    key, path = next(iter(causes.items()))
    phase, owner = key.split("/")[-2:]
    result.update(path=path, target=owner)
    # A blocked peer can finish before the job's final critical branch.
    if stats["wait_ms"] > 0:
        for peer in ranks:
            update = events["update/"+peer]
            if update["start"] - events[last_tail(sample)+peer]["end"] != stats["wait_ms"]:
                continue
            chain = ["update/"+peer]
            while chain[-1] != key:
                e = events[chain[-1]]
                if not e["deps"]:
                    break
                chain.append(max(e["deps"], key=lambda d: events[d]["end"]))
            if chain[-1] == key:
                result["blocked_path"] = chain[::-1]
            break
    if phase in ("ag", "rs", "ar"):
        return dict(result, verdict="跨域通信" if phase == "ar" else "域内通信")
    if sample["work"] != base["work"]:
        return dict(result, verdict="负载不可比", target="-")
    if phase in ("input", "update"):
        return dict(result, verdict="输入路径" if phase == "input" else "更新阶段")
    binding = ranks[owner]
    alarm = {"host": binding["host"], "device": binding["device"]}
    if alarm in sample.get("alarms", []):
        return dict(result, verdict="节点复核", target=binding["host"])
    return dict(result, verdict="计算候选")


def diagnose(base, steps):
    try:
        validate(base)
        last = base["step"]
        results = []
        for step in steps:
            check(step["step"] > last, "step sequence")
            last = step["step"]
            results.append(inspect_step(base, step))
        check(len(results) >= 2, "too few samples")
        signatures = {(r["verdict"], r["target"], tuple(r["path"][:1])) for r in results}
        check(len(signatures) == 1, "unstable evidence")
        return results[-1]
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        return dict(verdict="证据不足", target="-", reason=str(exc), path=[])
