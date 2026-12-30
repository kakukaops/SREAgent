"""Follow explicitly recorded, blocking dependencies in an offline macro batch."""
import argparse
import json
from pathlib import Path
from statistics import median

from .xing_macro import demo, diagnose
from .xing_topology import build
from .xing_window import IDENTITY, number, require


def trace(config, batch):
    macro = diagnose(config, batch)
    views = build(config)["views"]
    limit = macro["screening"]["min_ms"]
    def signature(w):
        return (w["axis"], *(w["scope"][k] for k in IDENTITY))

    windows, scopes, index = {}, {}, {}
    excluded = {signature(x) for x in macro["skipped"] if x["reasons"] != ["insufficient_peer_groups"]}
    for w in batch["windows"]:
        key = w["id"]
        require(isinstance(key, str) and key and key not in windows, "duplicate window")
        steps = {s["step_id"]: {r["rank"]: r for r in s["rows"]} for s in w["steps"]}
        base = [s["step_id"] for s in w["steps"] if s["kind"] == "healthy"]
        windows[key] = (w, steps, base)
        scope = signature(w)
        require(scope not in index, "ambiguous operation")
        scopes[key] = scope
        index[scope] = key

    def walk(key, rank, step):
        path, seen = [], set()
        while True:
            if key in seen:
                return path, "cycle"
            seen.add(key)
            w, steps, base = windows[key]
            if scopes[key] in excluded or step not in steps or step in base or rank not in steps[step]:
                return path, "unmatched_window"
            row = steps[step][rank]
            node = dict(window=key, rank=rank, axis=w["axis"], group=w["scope"]["group_id"],
                        source=views[w["axis"]]["source"])
            path.append(node)
            def delta(field):
                values = [steps[i][rank].get(field) for i in base]
                if number(row.get(field)) and all(map(number, values)):
                    return row[field] - median(values)
            node["progress_delta_ms"] = delta("progress_ms")
            if node["progress_delta_ms"] < limit:
                return path, "no_local_progress_shift"
            wait = delta("upstream_wait_ms")
            node["wait_delta_ms"] = wait
            if wait is None:
                return path, "missing_wait"
            if wait < limit:
                phases = [f for f in ("compute_ms", "data_block_ms", "comm_ms")
                          if (delta(f) or 0) >= limit]
                node["review"] = phases
                return path, "phase_candidate" if len(phases) == 1 else "unresolved_phase"
            parent = row.get("producer_id")
            if not isinstance(parent, str) or parent not in windows:
                return path, "missing_link"
            pw, ps, pb = windows[parent]
            if (scopes[parent] in excluded or base != pb or step not in ps or
                    rank not in ps[step]):
                return path, "unmatched_window"
            cross_micro = pw["scope"]["microbatch"] != w["scope"]["microbatch"]
            if cross_micro and pw["scope"]["operation"] != "AllGather":
                return path, "unmatched_window"
            tails, waits, errors = [], [], []
            for i in base + [step]:
                c, peers = steps[i][rank], ps[i]
                # An earlier microbatch may prefetch this bucket. Only follow an
                # explicit same-step reference, including on every baseline step.
                if "producer_ref" in c or cross_micro:
                    ref = c.get("producer_ref")
                    expected = {k: pw["scope"][k] for k in IDENTITY}
                    expected.update(step_id=i, axis=pw["axis"])
                    if (not isinstance(ref, dict) or any(
                            type(ref.get(k)) is not type(v) or ref[k] != v for k, v in expected.items())):
                        return path, "unmatched_window"
                if (c.get("single_dependency") is not True or c.get("producer_id") != parent
                        or not c.get("clock_id") or any(p.get("clock_id") != c["clock_id"]
                                                       for p in peers.values())):
                    return path, "unverified_dependency"
                if (not all(number(c.get(f)) for f in ("need_ms","release_ms","ready_ms","error_ms"))
                        or not all(number(p.get(f)) for p in peers.values()
                                   for f in ("ready_ms","error_ms"))
                        or not number(peers[rank].get("end_ms"))):
                    return path, "missing_timing"
                end = peers[rank]["end_ms"]
                latest = max(peers, key=lambda r: peers[r]["ready_ms"])
                last = peers[latest]["ready_ms"]
                uncertainty = peers[rank]["error_ms"] + max(p["error_ms"] for p in peers.values())
                if not (last <= end and c["need_ms"] <= end <= c["release_ms"] <= c["ready_ms"]):
                    return path, "invalid_order"
                tails.append(end-last)
                waits.append(end-c["need_ms"])
                errors.append(uncertainty + c["error_ms"])
            margin = errors[-1] + max(errors[:-1])
            node["blocking_delta_ms"] = waits[-1] - median(waits[:-1])
            node["tail_delta_ms"] = tails[-1] - median(tails[:-1])
            if node["blocking_delta_ms"] - margin < limit:
                return path, "blocking_not_proven"
            if node["tail_delta_ms"] + margin >= limit:
                return path, "review_collective_or_clock"
            lower = last - peers[latest]["error_ms"]
            if lower <= c["need_ms"] + c["error_ms"]:
                return path, "input_not_blocking"
            if any(lower <= p["ready_ms"] + p["error_ms"] for r,p in peers.items() if r != latest):
                return path, "ambiguous_last_input"
            key, rank = parent, latest

    paths = []
    for hit in macro["candidates"]:
        for step, axes in hit["evidence"].items():
            for items in axes.values():
                for item in items:
                    g = macro["groups"][item["group_index"]]
                    key = index[signature(g)]
                    path, reason = walk(key, hit["rank"], step)
                    paths.append(dict(step=step, path=path, stop=reason))
    return dict(version=batch["version"], paths=paths, skipped=macro["skipped"],
                groups=macro["groups"], common_shift=macro["common_shift"])


def example(config):
    batch = demo(config)
    batch["windows"] = batch["windows"][:8]
    for j,w in enumerate(batch["windows"]):
        w["id"] = f"op{j}"
        w["scope"]["op_seq"] = 2 if j < 4 else 1
        for s in w["steps"]:
            for p in s["rows"]:
                lag = 20 if s["kind"] == "incident" else 0
                if j >= 4:
                    extra = lag if p["rank"] == 138 else 0
                    p.update(progress_ms=80+extra, compute_ms=60+extra, ready_ms=80+extra,
                             end_ms=85+(lag if j == 4 else 0), error_ms=0.1, clock_id="demo")
                elif p["rank"] == 10:
                    p.update(compute_ms=70, upstream_wait_ms=7+lag, single_dependency=True,
                             producer_id="op4", need_ms=78, release_ms=85+lag,
                             ready_ms=100+lag, clock_id="demo", error_ms=0.1)
    return batch


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text())
    if not args.example and not args.batch:
        parser.error("provide a batch or --example")
    print(json.dumps(example(cfg) if args.example else trace(cfg, json.loads(args.batch.read_text())), indent=2))
