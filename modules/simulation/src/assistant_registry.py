"""Build a stable, synthetic-only registration for manual Nightingale inspections."""
import json
from pathlib import Path
import sys

from modules.cluster_inspection.src import service
from . import inspection_data as sim


def build(prom=2, es=4, *, targets=()):
    # The demo has a constant placement. Never infer this interval for customer jobs.
    lo, hi = 1767225600000, 1893455999999  # 2026 through 2029 UTC
    config = sim.registry(lo + 3600000, 150, prom, es, target=targets)
    item, = config["plans"]
    for scope in (item["plan"], item["snapshot"]):
        scope["start_ms"] = lo
    item["workflow"].update(valid_from_ms=lo, valid_to_ms=hi, window_seconds=3600)
    item["workload"]["segments"][0].update(start_ms=lo, end_ms=hi)
    for source in item["log_scan"]["sources"]:
        if "history_offsets_ms" in source:
            source["history_offsets_ms"] = [i * 3600001 for i in range(1, 4)]
    item["budget"]["seconds"] = 240
    service.validate_registry(config, sim.NAMESPACE)
    return config


if __name__ == "__main__":
    target = Path(sys.argv[1])
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(build()))
    temp.replace(target)
