"""Offline contract for a sampled AllGather. Never reads live handles or tensors."""
from modules.step_trace.lab.xing.xing_window import IDENTITY, require


def instance(detail, step):
    """Group-wide identity. op_seq is a reviewed logical ordinal, not a local task id."""
    scope = detail["scope"]
    require(type(step) is int and step >= 0 and scope["operation"] == "AllGather",
            "invalid producer")
    key = {k: scope[k] for k in IDENTITY}
    require(all((type(v) is int and v >= 0) or (isinstance(v, str) and v.strip())
                for v in key.values()), "invalid scope")
    require(detail["axis"] == scope["role"], "role mismatch")
    return dict(key, step_id=step, axis=detail["axis"])


def same_key(actual, expected):
    return (isinstance(actual, dict) and actual.keys() == expected.keys() and
            all(type(actual[k]) is type(v) and actual[k] == v for k, v in expected.items()))


def join(parent, consumer, step, rank, records):
    """One selected bucket, one consumer stream. Input records may arrive out of order.

    A local ticket is (process incarnation, launch serial), unique for that rank and
    attempt. The launch and wait markers are dispatch observations, not timestamps.
    """
    expected = instance(parent, step)
    require(type(rank) is int and rank >= 0 and str(rank) in consumer["nodes"]
            and consumer["nodes"][str(rank)] == parent["nodes"].get(str(rank)), "binding mismatch")
    for field in (*IDENTITY[:4], "generation", "config", "anchor"):
        require(type(consumer["scope"][field]) is type(expected[field])
                and consumer["scope"][field] == expected[field], "consumer scope mismatch")
    require(isinstance(records, list) and len(records) == 2 * len(parent["nodes"]) + 1,
            "missing or extra marker")
    by_rank = {}
    for record in records:
        r, kind = record["rank"], record["kind"]
        require(type(r) is int and str(r) in parent["nodes"], "foreign member")
        require(kind in ("submit", "launch") or (kind == "wait" and r == rank), "unexpected marker")
        ticket = record["process"], record["serial"]
        require(isinstance(ticket[0], str) and ticket[0].strip() and type(ticket[1]) is int
                and 0 < ticket[1] < 2**64, "invalid ticket")
        saved, seen = by_rank.setdefault(r, (ticket, set()))
        require(saved == ticket and kind not in seen, "stale or duplicate marker")
        seen.add(kind)
        if kind == "submit":
            require(same_key(record["producer"], expected), "different collective instance")
        else:
            require(type(record["stream"]) is int and record["stream"] >= 0, "unknown stream")
        if kind == "wait":
            target = dict(consumer["scope"], axis=consumer["axis"], step_id=step)
            require(same_key(record["consumer"], target), "wrong consumer")
    require(set(map(str, by_rank)) == set(parent["nodes"]), "missing member")
    return dict(producer_id=parent["id"], producer_ref=expected)
