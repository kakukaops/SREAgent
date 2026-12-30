"""Build the historical registry from read-only Kubernetes, RankTable and inventory snapshots."""
import argparse
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from fcntl import LOCK_EX, flock
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from subprocess import CalledProcessError, TimeoutExpired, check_output

from modules.common.training_identity import IDENTITY, profile_identity
from modules.topology.src.fabric_links import active_links, bind_chain
from modules.topology.src.training_topology import timestamp

OPTIONAL_BINDING = ("exporter_vdie_id", "container_cgroup_id", "storage_device", "switch", "switch_uid",
                    "port", "hccs_link", "optical_lane", "fabric_plane")


def rank_rows(snapshot, identity):
    workload_uid = snapshot["workload_uid"]
    if not isinstance(workload_uid, str) or not workload_uid:
        raise ValueError("expected a Kubernetes workload UID")
    table = snapshot["rank_table"]
    if table.get("kind") == "ConfigMap":
        metadata = table["metadata"]
        if metadata.get("namespace") != identity["namespace"] or not any(
                row.get("uid") == workload_uid for row in metadata.get("ownerReferences", [])):
            raise ValueError("RankTable ConfigMap ownership cannot be verified")
        table = json.loads(table["data"]["hccl.json"])
    if table.get("status", "completed") != "completed":
        raise ValueError("RankTable is incomplete")
    nodes = {row["metadata"]["name"]: row["metadata"]["uid"] for row in snapshot["nodes"]["items"]}
    owners = {row["metadata"]["uid"]: row["metadata"].get("ownerReferences", []) for row in snapshot.get("owners", [])}

    def belongs(pod):
        seen = set()
        pending = list(pod["metadata"].get("ownerReferences", []))
        while pending:
            uid = pending.pop()["uid"]
            if uid == workload_uid:
                return True
            if uid not in seen:
                seen.add(uid)
                pending.extend(owners.get(uid, []))
        return False

    pods_by_host = {}
    for pod in snapshot["pods"]["items"]:
        metadata = pod["metadata"]
        if (metadata["namespace"] == identity["namespace"] and not metadata.get("deletionTimestamp")
                and belongs(pod) and pod.get("status", {}).get("phase") == "Running"):
            host = pod["status"].get("hostIP")
            if host:
                pods_by_host.setdefault(host, []).append(pod)
    inventory = {}
    for device in snapshot["inventory"]:
        key = device["node_uid"], str(device["device_id"])
        if key in inventory:
            raise ValueError("ambiguous physical device inventory")
        inventory[key] = device
    links, occupied = {}, set()
    for row in snapshot.get("fabric_links", []):
        key = row["link_id"]
        if key in links:
            raise ValueError("ambiguous fabric link inventory")
        if not active_links([row], timestamp(snapshot["observed_at"])):
            continue
        endpoints = {(row[end]["device"], row[end]["port"]) for end in ("left", "right")}
        if len(endpoints) != 2 or endpoints.intersection(occupied):
            raise ValueError("fabric endpoint has multiple peers at snapshot time")
        occupied.update(endpoints)
        links[key] = row
    bindings = {}
    for server in table["server_list"]:
        host = server.get("host_ip") or server["server_id"]
        for device in server["device"]:
            rank = int(device["rank_id"])
            if rank < 0 or rank in bindings:
                raise ValueError("duplicate or invalid RankTable rank")
            matches = []
            for pod in pods_by_host.get(host, ()):
                node = pod["spec"].get("nodeName")
                if node not in nodes:
                    continue
                node_uid = nodes[node]
                asset = inventory.get((node_uid, str(device["device_id"])))
                assigned = pod["metadata"].get("annotations", {}).get("huawei.com/AscendReal", "")
                if asset and asset["allocation_token"] in {t.strip() for t in assigned.split(",") if t.strip()}:
                    matches.append((pod, node, node_uid, asset))
            if len(matches) != 1:
                raise ValueError(f"cannot verify allocation for RankTable rank {rank}")
            pod, node, node_uid, asset = matches[0]
            binding = {"pod_uid": pod["metadata"]["uid"], "node": node, "node_uid": node_uid,
                       "physical_npu": asset["physical_npu"], "source": snapshot["source"],
                       "communication_groups": [group for group in snapshot.get("communication_groups", [])
                                                if rank in group["members"]]}
            binding.update({key: asset[key] for key in OPTIONAL_BINDING if asset.get(key)})
            if snapshot["source"] == "customer_observed":
                # A cgroup belongs to a particular container instance, not to a physical Die.
                binding.pop("container_cgroup_id", None)
            paths = asset.get("verified_paths", [])
            if not isinstance(paths, list) or any(not isinstance(path, str) or not path for path in paths):
                raise ValueError("invalid inventory path references")
            binding["verified_paths"] = paths
            refs = asset.get("fabric_link_ids", [])
            if not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in links for ref in refs):
                raise ValueError("unknown link referenced by device inventory")
            if refs:
                binding["physical_links"] = bind_chain(binding, [links[ref] for ref in refs], snapshot["source"])
            if snapshot.get("container_name"):
                containers = [state for state in pod["status"].get("containerStatuses", [])
                              if state["name"] == snapshot["container_name"] and state.get("containerID")]
                if len(containers) != 1:
                    raise ValueError(f"cannot verify container for RankTable rank {rank}")
                binding["container_id"] = containers[0]["containerID"]
                binding["restart_count"] = containers[0]["restartCount"]
                cgroup = snapshot.get("cgroups", {}).get(binding["container_id"])
                if cgroup:
                    binding["container_cgroup_id"] = cgroup
            bindings[rank] = binding
    if not bindings or set(bindings) != set(snapshot["expected_ranks"]):
        raise ValueError("RankTable does not cover the declared complete snapshot")
    return bindings


@contextmanager
def registry_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".rank-snapshot.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        yield


def import_snapshot(root, snapshot):
    if snapshot["source"] not in {"synthetic", "customer_observed"}:
        raise ValueError("invalid snapshot source")
    identity = profile_identity(dict(snapshot["identity"], step_id="0"))
    del identity["step_id"]
    observed = timestamp(snapshot["observed_at"]).astimezone(timezone.utc)
    at = observed.isoformat()
    expected = rank_rows(snapshot, identity)
    directory = root.joinpath(*(identity[key] for key in IDENTITY[:-1]))
    changed = {}
    with registry_lock(directory):
        digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
        receipt = directory / ".snapshots" / digest
        if receipt.is_file():
            return 0
        current = {int(path.stem): json.loads(path.read_text()) for path in directory.glob("*.json")}
        for rank in sorted(expected.keys() | current.keys()):
            artifact = current.get(rank, {"identity": identity, "rank": rank, "bindings": []})
            if artifact["identity"] != identity or artifact["rank"] != rank:
                raise ValueError("historical registry identity mismatch")
            history = artifact["bindings"]
            active = history[-1] if history and history[-1]["valid_to"] is None else None
            new = expected.get(rank)
            if history:
                last = history[-1]["valid_to"] or history[-1]["valid_from"]
                if observed < timestamp(last):
                    raise ValueError("historical snapshots must be imported in time order")
            if active and {k: v for k, v in active.items() if k not in {"valid_from", "valid_to"}} == new:
                continue
            if active:
                if observed == timestamp(active["valid_from"]):
                    raise ValueError("conflicting snapshots at the same time")
                active["valid_to"] = at
            if new:
                history.append(dict(new, valid_from=at, valid_to=None))
            changed[rank] = artifact
        for rank, artifact in changed.items():
            with NamedTemporaryFile("w", dir=directory, delete=False) as handle:
                staged = Path(handle.name)
                try:
                    json.dump(artifact, handle, ensure_ascii=False, allow_nan=False)
                    handle.write("\n")
                    handle.flush()
                    os.chmod(staged, 0o644)
                    staged.replace(directory / f"{rank}.json")
                finally:
                    staged.unlink(missing_ok=True)
        receipt.parent.mkdir(exist_ok=True)
        receipt.touch()
    return len(changed)


def capture(config):
    """Read existing objects and a separately maintained inventory using kubectl."""
    identity = profile_identity(dict(config["identity"], step_id="0"))
    namespace = identity["namespace"]

    def get(*args, namespaced=True):
        scope = ["--namespace", namespace] if namespaced else []
        return json.loads(check_output(["kubectl", *scope, "--request-timeout=10s", "get", *args, "-o", "json"],
                                       timeout=15))

    workload = get(config["workload_resource"], config["workload_name"])
    pods = get("pods", "--selector", config["pod_selector"])
    node_names = sorted({row["spec"]["nodeName"] for row in pods["items"] if row["spec"].get("nodeName")})
    nodes = {"items": [get("node", node, namespaced=False) for node in node_names]}
    if "rank_table_file" in config:
        rank_table = json.loads(Path(config["rank_table_file"]).read_text())
    else:
        rank_table = get("configmap", config.get("rank_configmap", f'rings-config-{config["workload_name"]}'))
    inventory = json.loads(Path(config["inventory_file"]).read_text())
    links = []
    if config.get("fabric_links_file"):
        with Path(config["fabric_links_file"]).open() as handle:
            links = [json.loads(row) for row in handle]
    return dict(config, source="customer_observed", identity={key: identity[key] for key in IDENTITY[:-1]},
                observed_at=datetime.now(timezone.utc).isoformat(), workload_uid=workload["metadata"]["uid"],
                pods=pods, nodes=nodes, inventory=inventory, rank_table=rank_table, fabric_links=links)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    parser.add_argument("snapshots", type=Path, help="Snapshot file, timestamp-ordered directory, or capture config")
    parser.add_argument("--capture", action="store_true", help="Read Kubernetes objects from a capture config")
    parser.add_argument("--poll-seconds", type=int, help="Poll a directory for new snapshots")
    args = parser.parse_args()
    if args.poll_seconds is not None and (args.poll_seconds < 1 or (not args.capture and not args.snapshots.is_dir())):
        parser.error("--poll-seconds requires a directory or capture config and a positive interval")
    seen = set()
    while True:
        if args.capture:
            try:
                snapshot = capture(json.loads(args.snapshots.read_text()))
                print(f"capture: {import_snapshot(args.registry, snapshot)} updated ranks", flush=True)
            except (CalledProcessError, TimeoutExpired, ValueError, OSError) as error:
                if args.poll_seconds is None:
                    raise
                print(f"capture failed: {error}", flush=True)
            if args.poll_seconds is None:
                break
            sleep(args.poll_seconds)
            continue
        files = sorted(args.snapshots.glob("*.json")) if args.snapshots.is_dir() else [args.snapshots]
        for path in files:
            if path in seen:
                continue
            snapshot = json.loads(path.read_text())
            print(f"{path.name}: {import_snapshot(args.registry, snapshot)} updated ranks", flush=True)
            seen.add(path)
        if args.poll_seconds is None:
            break
        sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
