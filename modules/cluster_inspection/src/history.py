"""Operator-side read-only allocation observations and offline incident registry builder."""
import argparse
from bisect import bisect_right
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from modules.common.tool_contract import JOB_NAME
from modules.topology.src.import_rank_snapshots import capture, rank_rows
from modules.topology.src.training_topology import timestamp
from . import batch, mindcluster, service, workload

SCOPE = ("source", "cluster_id", "namespace", *workload.IDENTITY, "inventory_revision")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def load(path):
    return json.loads(path.read_text(), object_pairs_hook=service._unique_fields)


def publish(path, value):
    """Publish one complete private artifact without replacing earlier evidence."""
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        try:
            json.dump(value, tmp, indent=2, allow_nan=False)
            tmp.write("\n")
            tmp.flush()
            os.link(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def epoch_us(value):
    delta = timestamp(value) - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds


def observe(raw):
    """Reuse the topology resolver with stricter inventory and RankTable admission."""
    identity = raw["identity"]
    scope = {k: identity[k] for k in ("namespace", "cluster_id", "run_id", "attempt_id")}
    scope.update(job_uid=raw["workload_uid"], source=raw["source"], inventory_revision=raw["inventory_revision"])
    if not workload._tokens(scope, SCOPE) or scope["source"] not in ("customer_observed", "synthetic"):
        raise ValueError("invalid observation identity")
    table = raw["rank_table"]
    if table.get("kind") != "ConfigMap" or not workload._tokens(table["metadata"], ("uid", "resourceVersion")):
        raise ValueError("expected a versioned RankTable ConfigMap")
    payload = json.loads(table["data"]["hccl.json"], object_pairs_hook=service._unique_fields)
    if payload.get("status") != "completed":
        raise ValueError("RankTable completion not confirmed")
    for server in payload["server_list"]:
        if not (server.get("host_ip") or server.get("server_id")):
            raise ValueError("missing host identity")
        for device in server["device"]:
            if any(type(device[k]) not in (int, str) or not str(device[k]).isascii()
                   or not str(device[k]).isdigit() for k in ("rank_id", "device_id")):
                raise ValueError("invalid RankTable rank or device")
    expected = raw["expected_ranks"]
    if (not isinstance(expected, list) or not expected or any(type(r) is not int for r in expected)
            or sorted(expected) != list(range(len(expected)))):
        raise ValueError("expected a complete zero-based rank set")
    for rows, fields in ((raw["nodes"]["items"], ("name", "uid")), (raw["pods"]["items"], ("uid",)),
                         (raw.get("owners", []), ("uid",))):
        for field in fields:
            values = [r["metadata"][field] for r in rows]
            if not all(values) or len(values) != len(set(values)):
                raise ValueError("ambiguous Kubernetes object identity")
    if any(r["metadata"].get("namespace") != scope["namespace"] for r in raw.get("owners", [])):
        raise ValueError("owner outside namespace")
    tokens = set()
    for asset in raw["inventory"]:
        token = asset["allocation_token"]
        if (not isinstance(token, str) or not token.strip() or token.strip() != token
                or (asset["node_uid"], token) in tokens):
            raise ValueError("empty or ambiguous device allocation token")
        tokens.add((asset["node_uid"], token))
    rows = rank_rows(raw, identity)
    members = []
    seen = set()
    for rank, row in sorted(rows.items()):
        member = dict(rank=rank, node_uid=row["node_uid"], physical_npu=row["physical_npu"],
                      vdie_id=row.get("exporter_vdie_id"), pod_uid=row["pod_uid"])
        key = member["node_uid"], member["vdie_id"]
        if not workload._tokens(member, workload.MEMBER) or key in seen:
            raise ValueError("missing or ambiguous device binding")
        seen.add(key)
        members.append(member)
    observed = epoch_us(raw["observed_at"])
    started = epoch_us(raw.get("capture_started_at", raw["observed_at"]))
    if started > observed:
        raise ValueError("capture clock moved backwards")
    roster = dict(scope=scope, members=members, table_uid=table["metadata"]["uid"],
                  table_version=table["metadata"]["resourceVersion"])
    return dict(roster=roster, roster_id=digest(roster), started_us=started, observed_us=observed)


def collect(config):
    """One existing kubectl capture. Never let a capture config supply additional objects."""
    fields = {"identity", "workload_resource", "workload_name", "pod_selector", "inventory_file",
              "expected_ranks", "inventory_revision", "job_uid"}
    allowed = {"jobs", *(resource[0] for resource in mindcluster.RESOURCES.values())}
    if (not fields <= set(config) <= fields | {"rank_configmap"} or config["workload_resource"] not in allowed
            or not JOB_NAME.fullmatch(config["workload_name"]) or not config["pod_selector"].strip()
            or not JOB_NAME.fullmatch(config["identity"]["namespace"])
            or not JOB_NAME.fullmatch(config.get("rank_configmap", "default"))):
        raise ValueError("invalid capture config")
    start = datetime.now(timezone.utc).isoformat()
    raw = capture(config)
    if raw["workload_uid"] != config["job_uid"]:
        raise ValueError("workload name resolved to a different UID")
    return observe(dict(raw, capture_started_at=start))


def build(template, namespace, plan_id, observations, periods):
    """Only independently attested intervals can supply incident membership."""
    config = load(template)
    item = next((i for i in config["plans"] if i["plan"]["inspection_id"] == plan_id), None)
    if not item or config["namespace"] != namespace or item["workload"]["segments"]:
        raise ValueError("expected a matching empty workload template")
    job, plan = item["workload"], item["plan"]
    scope = {k: job[k] for k in SCOPE}
    if not isinstance(periods, list):
        raise ValueError("expected scheduler intervals")
    periods = sorted(periods, key=lambda p: p["start_ms"])
    starts, used = [], set()
    previous = None
    for period in periods:
        lo, hi = period["start_ms"], period["end_ms"]
        pods = period["pod_uids"]
        if (set(period) != {"start_ms", "end_ms", "source_ref", "scope", "table_uid", "table_version", "pod_uids"}
                or period["scope"] != scope or not isinstance(pods, list) or not pods
                or not all(isinstance(uid, str) and batch.ID.fullmatch(uid) for uid in pods)
                or len(set(pods)) != len(pods)
                or type(lo) is not int or type(hi) is not int or not 0 < lo <= hi
                or (previous is not None and lo <= previous)
                or not workload._tokens(period, ("table_uid", "table_version", "source_ref"))
                or period["source_ref"] in used):
            raise ValueError("invalid, overlapping or duplicate allocation intervals")
        previous = hi
        used.add(period["source_ref"])
        starts.append(lo * 1000)

    # Input order is immaterial. A late conflicting observation must not replace an earlier one.
    matches = {}
    for observation in observations:
        roster = observation["roster"]
        start, end = observation["started_us"], observation["observed_us"]
        if (roster["scope"] != scope or digest(roster) != observation["roster_id"]
                or type(start) is not int or type(end) is not int or start > end
                or len(roster["members"]) != job["world_size"]):
            raise ValueError("wrong or altered roster evidence")
        i = bisect_right(starts, end) - 1
        if i < 0:
            continue
        period = periods[i]
        until = (period["end_ms"] + 1) * 1000
        if start >= until:
            continue
        if (start < starts[i] or end >= until
                or any(roster[k] != period[k] for k in ("table_uid", "table_version"))
                or {m["pod_uid"] for m in roster["members"]} != set(period["pod_uids"])
                or (i in matches and matches[i] != roster)):
            raise ValueError("conflicting observation or capture crossing an allocation boundary")
        matches[i] = roster

    for i, period in enumerate(periods):
        lo, hi = max(period["start_ms"], plan["start_ms"]), min(period["end_ms"], plan["end_ms"])
        if lo <= hi and i in matches:
            job["segments"].append(dict(start_ms=lo, end_ms=hi, source_ref=period["source_ref"],
                                        members=matches[i]["members"], **{k: job[k] for k in workload.IDENTITY}))
    # Keep the table revisions and scheduler evidence in the generated revision as well.
    job["revision"] = "history-" + digest([periods, job["segments"]])
    plans = service.validate_registry(config, namespace)
    audit = dict(plans[plan_id][4])
    audit["periods_without_observation"] = sum(
        i not in matches and p["start_ms"] <= plan["end_ms"] and p["end_ms"] >= plan["start_ms"]
        for i, p in enumerate(periods))
    return config, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for name in ("extract", "capture"):
        sub = modes.add_parser(name)
        sub.add_argument("input", type=Path)
        sub.add_argument("output", type=Path)
    sub = modes.add_parser("build")
    sub.add_argument("template", type=Path)
    sub.add_argument("namespace")
    sub.add_argument("plan_id")
    sub.add_argument("points", type=Path)
    sub.add_argument("periods", type=Path)
    sub.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.mode != "build":
        point = (collect if args.mode == "capture" else observe)(load(args.input))
        publish(args.output, point)
        print(json.dumps(dict(roster_id=point["roster_id"], ranks=len(point["roster"]["members"]))))
        return
    if not args.points.is_dir():
        parser.error("expected directory of extracted observations")
    inputs = (load(p) for p in sorted(args.points.glob("*.json")))
    config, audit = build(args.template, args.namespace, args.plan_id, inputs, load(args.periods))
    publish(args.output, config)
    print(json.dumps(audit))


if __name__ == "__main__":
    main()
