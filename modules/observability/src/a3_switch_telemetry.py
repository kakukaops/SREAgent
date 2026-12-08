"""Apply an explicit, model-specific mapping to decoded switch telemetry JSON."""
import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

from modules.fault_isolation.src.resource_evidence import SWITCH_COUNTER, SWITCH_OPTICAL
from modules.topology.src.training_topology import timestamp

FIELDS = {"rx_discards": SWITCH_COUNTER, "rx_power_dbm": SWITCH_OPTICAL, "rx_power_mw": SWITCH_OPTICAL}


def switch_samples(record, mapping):
    """Return normalized switch samples for the verified inventory port."""
    if mapping["model"] != record["model"] or mapping["firmware"] != record["firmware"]:
        raise ValueError("switch telemetry mapping model or firmware mismatch")
    labels = {key: record[key] for key in ("cluster_id", "switch_uid", "port")}
    if any(not isinstance(value, str) or not value for value in labels.values()):
        raise ValueError("switch telemetry requires an inventory port identity")
    observed = round(timestamp(record["event_time"]).timestamp() * 1000)
    result = []
    for field, path in mapping["fields"].items():
        metric = FIELDS[field]
        value = record["data"]
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            continue
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"invalid switch telemetry {field}")
        sample_labels = dict(labels)
        if field == "rx_discards":
            if value < 0 or value != int(value):
                raise ValueError("invalid ingress discard count")
        else:
            if not isinstance(record.get("lane"), str) or not record["lane"]:
                raise ValueError("optical power requires a lane identifier")
            sample_labels["lane"] = record["lane"]
            if field == "rx_power_mw":
                if value <= 0:
                    continue
                value = 10 * math.log10(value)
        result.append({"metric": metric, "value": value, "labels": sample_labels, "timestamp_ms": observed})
    if len({row["metric"] for row in result}) != len(result):
        raise ValueError("mapping contains multiple units for the same optical sample")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("samples", type=Path, help="Decoded telemetry JSON Lines")
    args = parser.parse_args()
    mapping = json.loads(args.mapping.read_text())
    series = defaultdict(list)
    with args.samples.open() as handle:
        for line in handle:
            for row in switch_samples(json.loads(line), mapping):
                series[row["metric"]].append(row)
    for metric, rows in sorted(series.items()):
        family = metric.removesuffix("_total")
        print(f"# TYPE {family} {'gauge' if family == metric else 'counter'}")
        for row in sorted(rows, key=lambda item: item["timestamp_ms"]):
            labels = ",".join(f"{key}={json.dumps(value)}" for key, value in sorted(row["labels"].items()))
            print(f'{metric}{{{labels}}} {row["value"]} {row["timestamp_ms"] / 1000:.3f}')
    print("# EOF")


if __name__ == "__main__":
    main()
