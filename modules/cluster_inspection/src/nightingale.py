"""Read through Nightingale's standard datasource proxy using its native auth."""
import os
import re
from urllib.parse import urlsplit

from . import batch


def binding(item):
    ids = item["nightingale"]
    if (not isinstance(ids, dict) or set(ids) not in ({"prom", "es"}, {"prom"})
            or any(type(v) is not int or not 0 < v < 2**63 for v in ids.values())
            or ids["prom"] == ids.get("es")):
        raise ValueError("expected Prometheus ID and an optional distinct Elasticsearch ID")
    base = os.getenv("SRE_INSPECTION_QUERY_URL", "http://nightingale:17086").rstrip("/")
    parts = urlsplit(base)
    if (not parts.hostname or parts.username is not None or parts.query or parts.fragment or parts.path
            or not (parts.scheme == "https" or base == "http://nightingale:17086"
                    or parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1"))):
        raise ValueError("invalid Nightingale origin")
    return dict(origin=base, **ids)


def reader(item):
    route = binding(item)
    token = os.getenv("SRE_INSPECTION_N9E_TOKEN")
    headers = {"X-User-Token": token} if token else {}

    def query(source, path, fields, timeout):
        if not (source == "prom" and path == "/api/v1/query" or source == "es" and re.fullmatch(
                r"/[a-z0-9][a-z0-9_-]{0,126}/_search\?allow_partial_search_results=false", path)):
            raise ValueError("not an inspection read")
        if source not in route:
            raise ValueError("unconfigured Nightingale source")
        url = f'{route["origin"]}/api/n9e/proxy/{route[source]}{path}'
        return batch.post_query(source, url, fields, timeout, headers)

    return query
