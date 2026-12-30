"""SQLite evidence layout. Callers own transactions and validate report contents."""
import json
import zlib

from .batch import encode

CHUNK = 256
_TABLES = {
    "metric_checks": ("metric-checks", "expected"),
    "log_checks": ("log-checks", "checked"),
    "joint_findings": ("joint", "groups"),
}


class EvidencePages:
    def __init__(self, table):
        self.ref, self.count = _TABLES[table]
        self.insert = f"INSERT INTO {table} VALUES (?,?,?)"
        self.select = f"SELECT data FROM {table} WHERE job=? AND offset=?"
        self.scan = f"SELECT offset,data FROM {table} WHERE job=? AND offset>=0 ORDER BY offset"

    def save_summary(self, db, task, info):
        db.execute(self.insert, (task, -1, encode(info)))

    def save_page(self, db, task, offset, rows):
        db.execute(self.insert, (task, offset, zlib.compress(encode(rows), 1)))

    def summary(self, db, task):
        row = db.execute(self.select, (task, -1)).fetchone()
        return json.loads(row[0]) if row else None

    def pages(self, db, task):
        for offset, blob in db.execute(self.scan, (task,)):
            yield offset, json.loads(zlib.decompress(blob))

    def evidence(self, db, task, position):
        info = self.summary(db, task)
        if not info or not 0 <= position < info[self.count]:
            return None
        offset = position // CHUNK * CHUNK
        page = db.execute(self.select, (task, offset)).fetchone()
        if not page:
            return None
        result = dict(ref=self.ref, position=position, matches=info[self.count],
                      evidence=json.loads(zlib.decompress(page[0]))[position-offset])
        if position + 1 < result["matches"]:
            result["next_position"] = position + 1
        return result


metrics = EvidencePages("metric_checks")
logs = EvidencePages("log_checks")
findings = EvidencePages("joint_findings")
