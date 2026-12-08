"""Read the same dual-ended inventory used by fabric replay and rank bindings."""
from datetime import datetime


def link_id(link):
    return "|".join(f'{end["device"]}:{end["port"]}' for end in (link["left"], link["right"]))


def active_links(rows, observed):
    def bound(row, field):
        value = row.get(field)
        if value is None:
            return None
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("link effective times require a timezone")
        return parsed

    for row in rows:
        start, end = bound(row, "valid_from"), bound(row, "valid_to")
        if start and end and start >= end:
            raise ValueError("invalid physical link interval")
        if (start and observed < start) or (end and observed >= end):
            return False
    return True


def bind_chain(asset, rows, source):
    """Validate an ordered prefix from this physical Die to its evidence port."""
    if not rows or len(rows) > 32:
        raise ValueError("expected a bounded physical link chain")
    current = asset["physical_npu"]
    seen = {current}
    for index, row in enumerate(rows):
        left, right = row["left"], row["right"]
        for end in (left, right):
            if any(not isinstance(end.get(key), str) or not end[key] for key in ("device", "port")):
                raise ValueError("incomplete physical link endpoint")
        if (row["source"] != source or row["link_id"] != link_id(row) or left["device"] != current
                or right["device"] in seen):
            raise ValueError("physical links are inconsistent or discontinuous")
        if source == "customer_observed" and not row.get("source_ref"):
            raise ValueError("physical link has no inventory provenance")
        if index == 0 and asset.get("node_uid") != left.get("node_uid"):
            raise ValueError("physical link starts on a different server")
        if asset.get("fabric_plane") and not row["segment"].startswith(asset["fabric_plane"] + "_"):
            raise ValueError("physical links cross fabric planes")
        current = right["device"]
        seen.add(current)
    if asset.get("switch") and asset.get("port") and not evidence_link(asset, rows):
        raise ValueError("physical links do not reach the evidence port")
    return rows


def evidence_link(binding, rows=None):
    """Find the link touching the exact switch asset and panel port."""
    for row in binding.get("physical_links", []) if rows is None else rows:
        for end in (row["left"], row["right"]):
            if (end["device"] == binding.get("switch") and end["port"] == binding.get("port")
                    and (not binding.get("switch_uid") or end.get("device_uid") == binding["switch_uid"])):
                return row["link_id"]
    return None
