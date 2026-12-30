"""Synthetic expert loads. No workload measurement or training process calls."""
import argparse
import json
from copy import deepcopy
from pathlib import Path

from .xing_domain_demo import scenario
from .xing_window import require

CASES = ("load", "residual", "both", "wait", "unseen", "no_telemetry")


def example(config, case):
    require(case in CASES, "unknown workload case")
    data = scenario(config, "device")
    data["config"]["workload"] = {"min_history": 5, "reference_tokens": 128}
    clock = data["telemetry"]["samples"][0]
    data["telemetry"]["samples"] = []
    for w in data["batch"]["windows"]:
        w.update(expert_tokens_scope="rank_local", compute_scope="expert")
        sample = w["steps"][0]
        w["steps"] = []
        for sid in range(1, 13):
            step = deepcopy(sample)
            incident = sid > 10
            step.update(step_id=sid, timestamp_ms=sample["timestamp_ms"] + 1000*(sid-1),
                        kind="incident" if incident else "healthy")
            for row in step["rows"]:
                target = row["rank"] == 138
                n = 256 if target and 6 <= sid <= 10 else 128
                extra = wait = 0
                if target and incident:
                    n = 128 if case == "residual" else 384 if case == "unseen" else 256
                    extra = 20 if case in ("residual", "both", "no_telemetry") else 0
                    wait = 20 if case == "wait" else 0
                compute = {128:60, 256:90, 384:110}[n] + extra
                row.update(expert_tokens=n, expert_layout="demo-v1", compute_ms=compute,
                           upstream_wait_ms=wait, progress_ms=20+compute+wait, ready_ms=20+compute+wait)
                if target and case != "no_telemetry":
                    data["telemetry"]["samples"].append(dict(clock, timestamp_ms=step["timestamp_ms"],
                                                              value=700 if extra else 1000))
            finish = max(p["ready_ms"] for p in step["rows"]) + 5
            for row in step["rows"]:
                row["end_ms"] = finish
            w["steps"].append(step)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("case", choices=CASES)
    args = parser.parse_args()
    print(json.dumps(example(json.loads(args.config.read_text()), args.case), indent=2))
