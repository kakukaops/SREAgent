"""Build a normalized triage window from paired slow_worker CPU logs."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

from modules.step_trace.src.isolation.fault_isolation import analyze_window


def load_steps(path):
    steps = defaultdict(dict)
    for line in path.read_text().splitlines():
        row = json.loads(line)
        key = (row["rank"], row["phase"])
        rows = steps[row["step_id"]]
        if key in rows:
            raise ValueError("duplicated rank and phase in CPU recording")
        rows[key] = row
    return steps


def cpu_window(normal, incident, step):
    normal, incident = load_steps(normal), load_steps(incident)
    expected = {(rank, phase) for rank in (0, 1) for phase in ("data_load", "compute", "collective")}
    complete = [rows for rows in normal.values() if rows.keys() == expected]
    phase_normal = {key: median(rows[key]["duration_seconds"] * 1000 for rows in complete)
                    for key in expected} if complete else {}
    context = {"config": "cpu-slow-worker", "tokens": 1, "stage": "train"}
    steps = []
    for index in range(max(1, step - 2), step + 1):
        rows = incident[index]
        item = dict(context, step_id=str(index), duration_ms=None)
        if rows.keys() == expected:
            item["duration_ms"] = max(row["step_duration_seconds"] for row in rows.values()) * 1000
            item["rank_phases"] = [
                {"rank": rank, "phase": "data" if phase == "data_load" else "compute",
                 "duration_ms": row["duration_seconds"] * 1000, "healthy_ms": phase_normal.get((rank, phase)),
                 "comparable": True}
                for (rank, phase), row in sorted(rows.items()) if phase == "data_load"
            ]
        steps.append(item)
    return {
        "identity": {"cluster_id": "local", "namespace": "sre-demo", "run_id": "cpu-replay",
                     "attempt_id": "first", "step_id": str(step)},
        "source": "cpu_measured",
        "healthy": [dict(context, duration_ms=max(row["step_duration_seconds"] for row in rows.values()) * 1000)
                    for rows in complete],
        "steps": steps,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("healthy", type=Path)
    parser.add_argument("incident", type=Path)
    parser.add_argument("--step", type=int, required=True)
    parser.add_argument("--window", type=Path, help="Save the normalized window")
    args = parser.parse_args()
    window = cpu_window(args.healthy, args.incident, args.step)
    if args.window:
        args.window.write_text(json.dumps(window, indent=2) + "\n")
    print(json.dumps(analyze_window(window), indent=2, allow_nan=False))
