"""Register an extracted MindStudio Insight SQLite capture for one Step."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from .training_profile import IDENTITY, MAX_BYTES, profile_identity


def sqlite_read(path):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return closing(connection)


def summarize_rank(root, database, step):
    with sqlite_read(database) as db:
        window = db.execute("SELECT startNs, endNs FROM STEP_TIME WHERE id = ?", (step,)).fetchone()
        if window is None:
            return None
        rank, device = db.execute("SELECT rankId, deviceId FROM RANK_DEVICE_MAP").fetchone()
        start, end = window
        operations = db.execute("""
            SELECT o.opId AS op_id, n.value AS op_name, g.value AS group_name,
                   o.startNs - ? AS step_relative_start_ns, o.endNs - o.startNs AS duration_ns,
                   o.waitNs AS wait_ns
            FROM COMMUNICATION_OP o
            LEFT JOIN STRING_IDS n ON n.id = o.opName
            LEFT JOIN STRING_IDS g ON g.id = o.groupName
            WHERE o.startNs >= ? AND o.startNs < ?
            ORDER BY o.startNs, o.opId LIMIT 2
        """, (start, start, end)).fetchall()

        groups = db.execute("""
            SELECT o.groupName AS local_group_id, g.value AS group_name,
                   COUNT(*) AS operation_count, COUNT(o.waitNs) AS wait_sample_count,
                   SUM(o.waitNs) AS total_wait_ns,
                   SUM(o.endNs - o.startNs) AS total_operation_duration_ns
            FROM COMMUNICATION_OP o
            LEFT JOIN STRING_IDS g ON g.id = o.groupName
            WHERE o.startNs >= ? AND o.startNs < ?
            GROUP BY o.groupName, g.value
            ORDER BY operation_count DESC, o.groupName
        """, (start, end)).fetchall()

    analysis = database.with_name("analysis.db")
    summary = None
    if analysis.is_file():
        with sqlite_read(analysis) as db:
            row = db.execute("SELECT * FROM StepTraceTime WHERE step = ?", (str(step),)).fetchone()
            summary = dict(row) if row is not None else None
    return {
        "rank": rank, "device_id": device, "step_start_ns": start, "step_end_ns": end,
        "step_duration_ns": end - start, "profiler_db": str(database.relative_to(root)),
        "analysis_db": str(analysis.relative_to(root)) if summary is not None else None,
        "step_summary_us": summary, "first_communication_ops": [dict(row) for row in operations[:1]],
        "communication_sample_truncated": len(operations) > 1,
        "communication_groups": [dict(row) for row in groups],
    }


def register(root, registry, identity, trace_ref):
    identity = profile_identity(identity)
    ranks = []
    for database in sorted(root.rglob("ascend_pytorch_profiler_*.db")):
        rank = summarize_rank(root, database, int(identity["step_id"]))
        if rank is not None:
            ranks.append(rank)
    if not ranks or len({item["rank"] for item in ranks}) != len(ranks):
        raise ValueError("expected unique rank data for the requested Step")
    summary = {
        "identity": identity, "trace_ref": trace_ref, "ranks": ranks,
        "clock_alignment": {"basis": "unverified"},
        "coverage": {"scope": "provided captures", "complete_communication_group": "unverified"},
        "communication_scope": "Operations starting within the Step window. Durations may overlap; totals do not measure Step wall time or transport time.",
        "source_tables": {
            "profiler_db": ["STEP_TIME", "RANK_DEVICE_MAP", "COMMUNICATION_OP", "STRING_IDS"],
            "analysis_db": ["StepTraceTime"],
        },
    }
    encoded = (json.dumps(summary, indent=2, allow_nan=False) + "\n").encode()
    if len(encoded) > MAX_BYTES:
        raise ValueError("profile summary exceeds registry size limit")
    destination = registry.joinpath(*(identity[key] for key in IDENTITY[:-1]), identity["step_id"] + ".json")
    registry = registry.resolve()
    if not destination.resolve().is_relative_to(registry):
        raise ValueError("profile destination is outside the registry")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
        temp.write(encoded)
    Path(temp.name).replace(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--trace-ref", required=True)
    for key in IDENTITY:
        parser.add_argument("--" + key.replace("_", "-"), required=True)
    args = parser.parse_args()
    print(register(args.capture, args.registry, vars(args), args.trace_ref))
