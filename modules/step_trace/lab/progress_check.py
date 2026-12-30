"""Read-only audit of normalized, existing device markers for one operation."""
import argparse
import json
from copy import deepcopy
from pathlib import Path

from modules.step_trace.lab.xing.xing_window import analyze, example


def sample(mode):
    window = example()
    for step in window["steps"]:
        for row in step["rows"]:
            rank = row["rank"]
            start = 1000000 * step["step_id"] + 100000 * rank
            elapsed = row.pop("progress_ms")
            extra = elapsed - 100
            for key in ("ready_ms", "error_ms", "release_ms", "need_ms", "single_dependency"):
                row.pop(key)
            row.update(data_block_ms=4, compute_ms=60, upstream_wait_ms=5,
                       clock_kind="device", boundary="input_last_write", op_seq=window["scope"]["op_seq"],
                       begin_ns=start, input_ns=start+elapsed*1000000,
                       begin_clock=f"device-{rank}", input_clock=f"device-{rank}")
            if mode == "local":
                row["compute_ms"] += extra
            elif mode == "wait":
                row["upstream_wait_ms"] += extra
            elif mode == "unknown":
                del row["upstream_wait_ms"]
            else:
                raise ValueError("unknown example")
    return window


def audit(window):
    data = deepcopy(window)
    rejected = []
    for step in data["steps"]:
        for row in step["rows"]:
            # Local elapsed times do not establish cross-rank arrival order.
            for key in ("progress_ms", "ready_ms", "error_ms"):
                row.pop(key, None)
            clock = row.get("begin_clock")
            start, end = row.get("begin_ns"), row.get("input_ns")
            if row.get("boundary") != "input_last_write":
                gap = "unverified_input_boundary"
            elif type(row.get("op_seq")) is not int or row["op_seq"] != data["scope"]["op_seq"]:
                gap = "different_operation"
            elif row.get("clock_kind") != "device" or not isinstance(clock, str) or not clock.strip() or row.get("input_clock") != clock:
                gap = "unmatched_local_clock"
            elif type(start) is not int or type(end) is not int or not 0 <= start < end < 2**64:
                gap = "invalid_device_interval"
            else:
                row["progress_ms"] = (end-start)/1_000_000
                continue
            rejected.append([step["step_id"], row["rank"], gap])
    result = analyze(data)
    leads = []
    for hit in result["shortlist"]:
        phases = hit["review"]
        if hit["upstream_check_required"] or any(
                point.get("upstream_wait_ms_delta", 0) >= 5 for point in hit["observations"].values()):
            direction = "check_upstream"
        elif len(phases) == 1 and phases[0] in ("compute_ms", "data_block_ms"):
            direction = "check_local_phase"
        else:
            direction = "unresolved"
        leads.append(dict(rank=hit["rank"], direction=direction, phases=phases,
                          steps=hit["supporting_steps"], extra_ms=hit["peer_adjusted_extra_ms"]))
    return dict(status=result["status"], comparable=result["comparable_ranks"],
                rejected=rejected, excluded=result["excluded"], leads=leads)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--example", choices=("local", "wait", "unknown"))
    source.add_argument("--window", type=Path)
    args = cli.parse_args()
    try:
        window = sample(args.example) if args.example else json.loads(args.window.read_text())
        print(json.dumps(audit(window) if args.window else window, ensure_ascii=False, indent=2))
    except (KeyError, ValueError, TypeError, AttributeError, OSError, OverflowError) as exc:
        cli.error(str(exc))
