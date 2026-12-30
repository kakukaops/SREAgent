"""Audit a local exported msProf SQLite DB, without starting any collection."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

# Required for duration/association checks; optional fields vary by CANN build.
FIELDS = {
    "COMMUNICATION_OP": "opId groupName deviceId startNs endNs connectionId",
    "COMMUNICATION_TASK_INFO": "opId groupName globalTaskId timestampNs taskType",
    "TASK": "globalTaskId deviceId startNs endNs",
    "CANN_API": "connectionId startNs endNs",
    "STRING_IDS": "id value",
}
OPTIONAL = {
    "COMMUNICATION_OP": "opName opType algType count dataType retry relay",
    "COMMUNICATION_TASK_INFO": "notifyId planeId srcRank dstRank transportType linkType rdmaType size",
    "CANN_API": "globalTid name",
}


def audit(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        tables = {}
        for name, fields in FIELDS.items():
            columns = {row[1] for row in db.execute(f'PRAGMA table_info("{name}")')}
            item = tables[name] = {"missing": sorted(set(fields.split()) - columns),
                                   "optional_present": sorted(set(OPTIONAL.get(name, "").split()) & columns)}
            if not columns:
                continue
            item["rows"] = db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            if {"startNs", "endNs"} <= columns:
                count, mean = db.execute(f'''SELECT count(*), avg(endNs-startNs)/1e6 FROM "{name}"
                    WHERE typeof(startNs)='integer' AND typeof(endNs)='integer'
                    AND startNs>0 AND endNs>=startNs''').fetchone()
                item.update(valid_intervals=count, mean_interval_ms=mean)
        result = {"tables": tables}
        if all(not tables[n]["missing"] for n in ("COMMUNICATION_OP", "COMMUNICATION_TASK_INFO", "TASK")):
            # Count exact unique matches. Reused IDs and timestamp mismatches stay unresolved.
            query = """
                WITH ops AS (
                  SELECT opId, groupName, min(deviceId) dev, count(*) n
                  FROM COMMUNICATION_OP GROUP BY opId,groupName
                ), tasks AS (
                  SELECT globalTaskId,deviceId,startNs,count(*) n,min(endNs) finish
                  FROM TASK GROUP BY globalTaskId,deviceId,startNs
                )
                SELECT count(*)
                FROM COMMUNICATION_TASK_INFO c
                JOIN ops o ON c.opId=o.opId AND c.groupName=o.groupName AND o.n=1
                JOIN tasks t ON c.globalTaskId=t.globalTaskId AND t.deviceId=o.dev
                    AND c.timestampNs=t.startNs AND t.n=1
                WHERE typeof(t.startNs)='integer' AND typeof(t.finish)='integer'
                    AND t.startNs>0 AND t.finish>=t.startNs
            """
            matched = db.execute(query).fetchone()[0]
            result["unique_task_matches"] = matched
            result["unresolved_tasks"] = tables["COMMUNICATION_TASK_INFO"]["rows"] - matched
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(audit(args.database), indent=2))
    except (OSError, sqlite3.Error) as exc:
        parser.error(str(exc))
