"""Offline check of normalized, already captured msPTI records. No profiling."""
import argparse
import json
from pathlib import Path

from .bucket_link import same_key

SCOPE = ("run_id", "attempt_id", "rank", "process", "session")
COMM = ("name", "commName", "deviceId", "streamId", "dataType", "count")


def uint(value, minimum=0):
    return type(value) is int and minimum <= value < 2**64


def named(value):
    return isinstance(value, str) and bool(value.strip())


def check(batch):
    """One complete isolated window, dedicated external kind, one comm per ticket."""
    def stop(reason):
        return dict(status="unresolved", reason=reason, links=[])

    if not isinstance(batch, dict) or batch.get("complete") is not True:
        return stop("coverage_unknown")
    scope = batch.get("scope")
    if not isinstance(scope, dict) or not all(
            uint(scope.get(k)) if k == "rank" else named(scope.get(k)) for k in SCOPE):
        return stop("invalid_scope")
    records = batch.get("records")
    if not isinstance(records, list) or not records:
        return stop("no_records")
    launches, external, communications = {}, {}, {}
    for row in records:
        if not isinstance(row, dict) or not same_key(row.get("scope"), scope):
            return stop("mixed_session")
        kind = row.get("kind")
        if kind == "launch":
            ticket = row.get("serial")
            if not uint(ticket, 1) or ticket in launches:
                return stop("invalid_or_reused_ticket")
            launches[ticket] = row
        elif kind in ("external", "communication"):
            cid = row.get("correlationId")
            if not uint(cid, 1):
                return stop("invalid_correlation")
            if kind == "external":
                if row.get("externalKind") != "CUSTOM0" or not uint(row.get("externalId"), 1):
                    return stop("external_namespace")
                if cid in external:
                    return stop("ambiguous_external")
                external[cid] = row["externalId"]
            else:
                if cid in communications:
                    return stop("reused_correlation")
                communications[cid] = row
        else:
            return stop("unsupported_record")
    if not launches or not communications:
        return stop("missing_records")
    links = {}
    for cid, row in communications.items():
        ticket = external.get(cid)
        if ticket not in launches or ticket in links:
            return stop("unmatched_or_ambiguous")
        expected = launches[ticket]
        if (not all(named(row.get(k)) and row[k].lower() != "na" for k in ("name", "commName", "dataType"))
                or not uint(row.get("deviceId")) or not uint(row.get("streamId"))
                or not uint(row.get("count"), 1)
                or any(type(expected.get(k)) is not type(row[k]) or expected[k] != row[k] for k in COMM)):
            return stop("metadata_mismatch")
        start, end = row.get("start"), row.get("end")
        if not uint(start, 1) or not uint(end, 1) or end <= start or end == 2**64-1:
            return stop("invalid_device_time")
        links[ticket] = dict(serial=ticket, correlationId=cid, start_ns=start, end_ns=end)
    if links.keys() != launches.keys():
        return stop("missing_communication")
    # External scopes can also emit API IDs. Only IDs present on Communication qualify.
    return dict(status="matched_ids", scope=scope, links=[links[t] for t in sorted(links)])


def example():
    scope = dict(run_id="lab", attempt_id="a1", rank=10, process="p1", session="s1")
    metadata = dict(scope=scope, name="HcclAllGather", commName="shard10", streamId=3,
                    deviceId=2, dataType="bf16", count=2048)
    records = []
    for ticket, cid, start in ((101, 51, 1000), (102, 82, 3000)):
        records.extend([dict(metadata, kind="launch", serial=ticket),
                        dict(scope=scope, kind="external", externalKind="CUSTOM0",
                             externalId=ticket, correlationId=cid),
                        dict(metadata, kind="communication", correlationId=cid, start=start, end=start+500)])
    return dict(scope=scope, complete=True, records=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, nargs="?")
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    if args.example:
        print(json.dumps(example(), indent=2))
    elif args.file:
        print(json.dumps(check(json.loads(args.file.read_text())), indent=2))
    else:
        parser.error("provide a normalized JSON file or --example")
