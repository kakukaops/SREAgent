"""Audit normalized, already collected intervals. No training or device access."""
import argparse
import json
from pathlib import Path

from .evidence_check import unique


def audit(row):
    """Classify one interval, never infer a node or an incident from it."""
    def stop(reason):
        return {"status": "excluded", "reason": reason}

    def named(*fields):
        return all(isinstance(row.get(k), str) and row[k].strip() for k in fields)

    def integer(key):
        return type(row.get(key)) is int and 0 <= row[key] < 2**64

    if not isinstance(row, dict) or not named("run", "attempt", "node_uid", "source_ref"):
        return stop("missing_identity")
    if not integer("rank") or not integer("step") or not integer("updates") or row["updates"] != 1:
        return stop("not_one_update")
    if row.get("binding_verified") is not True or row.get("work_comparable") is not True:
        return stop("binding_or_work_unknown")
    if not all(integer(k) for k in ("begin_ns", "end_ns")) or row["end_ns"] <= row["begin_ns"]:
        return stop("invalid_interval")
    if not named("clock") or row["clock"] != row.get("end_clock"):
        return stop("clock_mismatch")
    elapsed = row["end_ns"] - row["begin_ns"]
    kind = row.get("source")
    if kind == "device_compute":
        if (not named("device", "stream") or row["stream"] != row.get("end_stream")
                or row.get("clock_kind") != "device" or row.get("compute_only") is not True
                or row.get("wait_excluded") is not True):
            return stop("unverified_compute_span")
        phase = "compute"
    elif kind == "thread_schedstat":
        if (not named("thread_instance") or row["thread_instance"] != row.get("end_thread_instance")
                or row.get("clock_kind") != "monotonic" or row.get("submission_thread") is not True
                or row.get("counter_verified") is not True
                or not all(integer(k) for k in ("rq_begin_ns", "rq_end_ns"))):
            return stop("unverified_scheduler_counter")
        delta = row["rq_end_ns"] - row["rq_begin_ns"]
        if not 0 <= delta <= elapsed:
            return stop("counter_reset_or_misaligned")
        return dict(status="support_only", metric="runqueue_wait_ms", value_ms=delta / 1e6)
    elif kind == "iterator_next":
        if row.get("sink") is not False or row.get("clock_kind") != "monotonic":
            return stop("unverified_host_fetch")
        return dict(status="support_only", metric="next_span_ms", value_ms=elapsed / 1e6)
    elif kind == "input_queue_wait":
        if (row.get("sink") is not False or row.get("clock_kind") != "monotonic"
                or row.get("queue_empty_verified") is not True or row.get("consumer_verified") is not True
                or row.get("conversion_excluded") is not True):
            return stop("unverified_consumer_wait")
        phase = "data"
    else:
        return stop("unsupported_boundary")
    return dict(status="phase_lead", phase=phase, value_ms=elapsed / 1e6)


def example():
    common = dict(run="demo", attempt="a1", rank=3, node_uid="demo-0", source_ref="synthetic",
                  step=7, updates=1, binding_verified=True, work_comparable=True,
                  begin_ns=10000000, end_ns=50000000, clock="host0", end_clock="host0",
                  clock_kind="monotonic")
    return [dict(common, source="device_compute", clock="npu3", end_clock="npu3", clock_kind="device",
                 device="npu3", stream="s1", end_stream="s1", compute_only=True, wait_excluded=True),
            dict(common, source="thread_schedstat", thread_instance="t1@start", end_thread_instance="t1@start",
                 submission_thread=True, counter_verified=True, rq_begin_ns=12000000, rq_end_ns=17000000),
            dict(common, source="iterator_next", sink=False),
            dict(common, source="input_queue_wait", sink=False, consumer_verified=True,
                 conversion_excluded=True, queue_empty_verified=True),
            dict(common, source="epoch_data_mean", updates=50)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--example", action="store_true")
    group.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.example:
        print(json.dumps(example(), indent=2))
    else:
        try:
            records = json.loads(args.input.read_text(), object_pairs_hook=unique)
            if not isinstance(records, list):
                parser.error("expected a JSON array")
            print(json.dumps([dict(index=i, **audit(row)) for i, row in enumerate(records)], indent=2))
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
