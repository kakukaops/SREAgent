"""Install the native topology dashboards in an authorized Nightingale group."""
import argparse
import getpass
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

from modules.topology.src.n9e_server_dashboard import card_dashboard, definitions


def append_fabric(overview, routes):
    from modules.topology.src.a3_fabric_dashboard import dashboard

    fabric = dashboard(routes)["configs"]
    configs = overview["configs"]
    configs["var"].extend(fabric["var"][1:])
    # Global candidate counts are in the headline. At device level keep the
    # role-specific maps, which carry the links to port evidence.
    duplicate = {"switch-roce", "switch-lingqu"}
    configs["panels"] = [panel for panel in configs["panels"] if panel["id"] not in duplicate]
    for panel in configs["panels"]:
        if panel["id"].startswith("server-pod-"):
            panel["layout"]["y"] -= 6
    y = max(item["layout"]["y"] + item["layout"]["h"] for item in configs["panels"])
    for item in fabric["panels"]:
        item["layout"]["y"] += y
        configs["panels"].append(item)


def provision(base, group, owner, password, upstream, include_a3_fabric=False, archive=None):
    token = None

    def request(route, payload=None, method=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = json.dumps(payload).encode() if payload is not None else None
        with urlopen(Request(base + "/api/n9e" + route, data, headers, method=method), timeout=15) as response:
            result = json.load(response)
        if error := result.get("err") or result.get("error"):
            raise RuntimeError(error)
        return result.get("dat", result.get("data"))

    token = request("/auth/login", {"username": owner, "password": password})["access_token"]
    name = "sre-topology-replay"
    sources = request("/datasource/list", {})
    if not any(item["name"] == name for item in sources):
        request("/datasource/upsert", {"name": name, "identifier": name, "plugin_type": "prometheus",
                                      "category": "timeseries", "http": {"url": upstream, "timeout": 5000},
                                      "settings": {"prometheus.cluster_name": "default"}})
        sources = request("/datasource/list", {})
    source = next(item["id"] for item in sources if item["name"] == name)
    route = f"/busi-group/{group}/boards"
    existing = {board["ident"]: board["id"] for board in request(route) or []}

    def save(board):
        # Reuse by identifier only in the explicitly selected business group.
        config = json.dumps(board["configs"], ensure_ascii=False)
        if board["ident"] in existing:
            board_id = existing[board["ident"]]
            request(f"/board/{board_id}/configs", {"configs": config}, "PUT")
        else:
            board_id = request(route, dict(board, configs=config))["id"]
            existing[board["ident"]] = board_id
        return board_id

    obsolete = existing.get("sreagent-a3-fabric")
    if archive is not None and obsolete is not None:
        # Save the existing overview configurations before changing live boards.
        snapshot = {ident: request(f"/board/{existing[ident]}")
                    for ident in ("sreagent-a3-fabric", "sreagent-server-fleet") if ident in existing}
        with archive.open("x", encoding="utf-8") as stream:
            json.dump(snapshot, stream, ensure_ascii=False, indent=2)
    _, detail = definitions()
    detail_id = save(detail)
    server_route = f"/dashboards/{detail_id}?prom={source}"
    card_id = save(card_dashboard(server_route))
    rank_board_id = existing.get("sreagent-a3-rank-evidence")
    overview, detail = definitions(server_route, f"/dashboards/{card_id}?prom={source}",
                                   include_verification=True,
                                   rank_route=f"/dashboards/{rank_board_id}?scope=all" if rank_board_id else "")
    inspection_id = existing.get("sreagent-inspection-fleet")
    if inspection_id:
        overview["configs"]["links"].append(dict(title="六节点智能巡检",
            url=f"/dashboards/{inspection_id}",targetBlank=False))
    save(detail)
    ids = {"datasource_id": source, "detail_id": detail_id, "card_detail_id": card_id}
    if include_a3_fabric:
        from modules.topology.src.a3_fabric_dashboard import ROLE_NAMES, detail_dashboard
        overview_id = existing.get(overview["ident"])
        if overview_id is None:
            overview_id = save(overview)
        fabric_url = f"/dashboards/{overview_id}?prom={source}&superpod=A3-02&plane=1"
        routes = {}
        for role in ROLE_NAMES:
            device_id = save(detail_dashboard(role, fabric_url))
            ids[f"fabric_{role}_detail_id"] = device_id
            routes[role] = f"/dashboards/{device_id}?prom={source}"
        append_fabric(overview, routes)
    ids["overview_id"] = save(overview)
    if include_a3_fabric and archive is not None and obsolete is not None:
        request("/boards", {"ids": [obsolete]}, "DELETE")
        ids["archived_overview_id"] = obsolete
    return ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--group", type=int, required=True)
    parser.add_argument("--user", default="root")
    parser.add_argument("--prometheus", required=True, help="URL reachable from Nightingale")
    parser.add_argument("--a3-fabric", action="store_true", help="Install the A3 port metric dashboard")
    parser.add_argument("--archive-obsolete-overview", type=Path,
                        help="Save old board configurations to a new JSON file and remove the merged fabric overview")
    args = parser.parse_args()
    if args.archive_obsolete_overview and not args.a3_fabric:
        parser.error("--archive-obsolete-overview requires --a3-fabric")
    secret = os.getenv("SRE_N9E_PASSWORD") or getpass.getpass("Nightingale password: ")
    print(json.dumps(provision(args.url.rstrip("/"), args.group, args.user, secret, args.prometheus, args.a3_fabric,
                               args.archive_obsolete_overview)))
