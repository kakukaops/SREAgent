"""Bounded local record of supplemental scrapes. Never record the simulated fault."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from .inventory import inventory

RETENTION_MS = 4 * 3600 * 1000
FILE = "sampled-endpoints.json"


def _read(directory):
    try:
        return json.loads((Path(directory) / FILE).read_text())
    except FileNotFoundError:
        return []


def record(directory, stamp, target):
    # Serialized by the admin's control lock. Readers see one atomic generation.
    if not target:
        return
    version = inventory().version
    rows = [row for row in _read(directory) if row[0] >= stamp-RETENTION_MS]
    if rows and rows[-1] == [stamp,version,target]:
        return
    rows.append([stamp,version,target])
    with NamedTemporaryFile("w",dir=directory,delete=False) as tmp:
        json.dump(rows,tmp,separators=(",",":"))
    os.replace(tmp.name,Path(directory)/FILE)


def window(directory, start, end):
    version = inventory().version
    selected = set()
    for when, revision, obj in _read(directory):
        if start <= when <= end:
            if revision != version:
                raise ValueError("窗口跨越模拟拓扑版本，请按版本分窗")
            selected.add(obj)
    return tuple(sorted(selected))
