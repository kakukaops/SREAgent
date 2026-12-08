"""Normalize CANN/HCCL and Huawei VRP text logs to replayable Elasticsearch Bulk."""
import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from modules.topology.src.training_topology import timestamp

INDEX = "sre-a3-device-evidence-v1"
CANN = re.compile(r"\[(ERROR|WARNING|INFO|DEBUG|EVENT)\]\s+([A-Z_]+)(?:\([^)]*\))?:"
                  r"(\d{4}-\d\d-\d\d-\d\d:\d\d:\d\d)\.(\d{3})(?:\.(\d{3}))?\s+(.*)")
VRP = re.compile(r"%?(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)(\.\d+(?:\.\d+)?)?"
                 r"(Z|[+-]\d\d:\d\d)?\s+\S+\s+%%\d{2}([A-Z_]+)/([0-7])/([A-Z0-9_]+)"
                 r"(?:\([a-z]\))?(?:\[\d+\])?:(.*)")
PORT = re.compile(r"\b((?:[0-9]+GE|GigabitEthernet|XGigabitEthernet|Ethernet|Eth-Trunk)\d[\w./:-]*)\b")
HCCL_KEYS = ("userRank", "hostIp", "devicePhyId", "deviceIp", "superPodId", "useSuperPodMode")


def normalize_line(line, metadata, line_number):
    """Preserve event time and only trust collector-supplied asset identities."""
    family = metadata["family"]
    if family not in {"cann", "hccl", "vrp"} or metadata["source"] not in {"synthetic", "customer_observed"}:
        raise ValueError("unsupported A3 event source")
    zone = ZoneInfo(metadata["timezone"])
    event = {"kind": "a3_resource_event", "cluster_id": metadata["cluster_id"], "source": metadata["source"],
             "collected_at": timestamp(metadata["collected_at"]).isoformat(), "source_family": family,
             "source_ref": metadata["source_ref"], "line_number": line_number}
    if family == "vrp":
        match = VRP.search(line)
        if not match:
            return None
        observed, fraction, offset, component, severity, code, message = match.groups()
        if fraction:
            event["clock_suffix"] = fraction
        precision = ("." + fraction.split(".")[1]) if fraction else ""
        observed = datetime.fromisoformat(observed + precision + (offset or ""))
        parsed_port = PORT.search(message)
        event.update(component=component, severity=int(severity), code=code, switch_uid=metadata["switch_uid"])
        if parsed_port:
            event["port"] = parsed_port[1]
    else:
        match = CANN.search(line)
        if not match:
            return None
        severity, component, wallclock, millis, micros, message = match.groups()
        if family == "hccl" and component != "HCCL":
            return None
        observed = datetime.strptime(wallclock, "%Y-%m-%d-%H:%M:%S").replace(
            microsecond=int(millis + (micros or "000")))
        event.update(component=component, severity=severity, node_uid=metadata["node_uid"])
        for field in ("physical_npu", "pod_uid"):
            if metadata.get(field):
                event[field] = metadata[field]
        code = re.search(r"\b(?:event_id\s*=|error code\s*=)\s*(0[xX][a-fA-F0-9]+|\d+)\b", message)
        if code:
            event["code"] = code[1]
        if component == "HCCL" and "LocalRank Key Info" in message:
            event["local_rank_info"] = {key: value for key, value in re.findall(r"(\w+)\[([^\]]+)\]", message)
                                        if key in HCCL_KEYS}
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=zone)
    event["@timestamp"] = observed.isoformat()
    event["raw"] = line.rstrip("\n")
    key = (event["cluster_id"], event["source"], event.get("node_uid"), event.get("switch_uid"),
           event["source_ref"], line_number, event["raw"])
    event["event_id"] = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return event


def bulk_lines(events, index=INDEX):
    for event in events:
        yield json.dumps({"index": {"_index": index, "_id": event["event_id"]}}, ensure_ascii=False)
        yield json.dumps(event, ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", type=Path, help="File identity, collection time and timezone JSON")
    parser.add_argument("log", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--index", default=INDEX)
    args = parser.parse_args()
    metadata = json.loads(args.metadata.read_text())
    count = 0
    with args.log.open() as log, args.output.open("x") as output:
        for line_number, line in enumerate(log, 1):
            event = normalize_line(line, metadata, line_number)
            if event:
                output.writelines(row + "\n" for row in bulk_lines([event], args.index))
                count += 1
    print(f"{count} normalized events")


if __name__ == "__main__":
    main()
