"""Read operator-published, time-bounded training rank bindings."""
import json
from datetime import datetime
from pathlib import Path

from modules.common.training_identity import IDENTIFIER, IDENTITY, MAX_BYTES
from modules.topology.src.fabric_links import active_links, bind_chain


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be an ISO 8601 string")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed


def read_topology(root, namespace, args):
    keys = IDENTITY[:-1]
    identity = {key: args.get(key) for key in keys}
    for key, value in identity.items():
        if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
            raise ValueError(f"invalid {key}")
    if identity["namespace"] != namespace:
        raise PermissionError("topology namespace is outside tool scope")
    observed = timestamp(args.get("event_time"))
    rank = args.get("rank")
    if not isinstance(rank, str) or not rank.isascii() or not rank.isdecimal() or len(rank) > 9:
        raise ValueError("rank must be a decimal string")
    result = {"identity": identity, "event_time": args["event_time"], "rank": int(rank)}
    if not root:
        return dict(result, status="unconfigured")
    directory = Path(root).resolve()
    try:
        path = directory.joinpath(*(identity[key] for key in keys), str(int(rank)) + ".json").resolve()
        if not path.is_relative_to(directory):
            raise ValueError("topology path is outside registry")
        with path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("topology file exceeds size limit")
        artifact = json.loads(data)
        if artifact["identity"] != identity or artifact["rank"] != int(rank):
            raise ValueError("topology identity mismatch")
        matches = []
        for row in artifact["bindings"]:
            start = timestamp(row["valid_from"])
            end = timestamp(row["valid_to"]) if row["valid_to"] is not None else None
            if end is not None and start >= end:
                raise ValueError("invalid topology interval")
            if start <= observed and (end is None or observed < end):
                matches.append({key: row[key] for key in (
                    "pod_uid", "node", "physical_npu", "communication_groups",
                    "valid_from", "valid_to", "source",
                )})
                if "verified_paths" in row:
                    paths = row["verified_paths"]
                    if not isinstance(paths, list) or any(not isinstance(path, str) or not path for path in paths):
                        raise ValueError("invalid verified paths")
                    matches[-1]["verified_paths"] = paths
                for label in ("port", "switch", "node_uid", "exporter_vdie_id", "container_cgroup_id",
                              "storage_device", "switch_uid", "hccs_link", "optical_lane", "fabric_plane"):
                    if label in row:
                        if not isinstance(row[label], str) or not row[label]:
                            raise ValueError(f"invalid {label} binding")
                        matches[-1][label] = row[label]
                if row.get("physical_links") and active_links(row["physical_links"], observed):
                    matches[-1]["physical_links"] = bind_chain(
                        matches[-1], row["physical_links"], row["source"])
    except FileNotFoundError:
        return dict(result, status="not_found")
    except (ValueError, TypeError, KeyError, OSError, RuntimeError):
        return dict(result, status="invalid_artifact")
    if len(matches) != 1:
        return dict(result, status="ambiguous" if matches else "not_found")
    return dict(result, status="available", binding=matches[0])
