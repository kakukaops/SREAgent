"""Project diagnostic evidence onto topology and render the standalone view."""
import json
from pathlib import Path


def devices(snapshot):
    for pod in snapshot["pods"]:
        for switch in pod["switches"]:
            for host in switch["hosts"]:
                for card in host["devices"]:
                    yield pod, switch, host, card


def project(snapshot, report):
    all_devices = list(devices(snapshot))
    switches = {switch["path"]: switch["id"] for _, switch, _, _ in all_devices}
    switches.update((group["path"], group["id"]) for pod in snapshot["pods"] for group in pod["lingqu_switches"])
    placement = {card["rank"]: (host["id"], card["id"]) for _, _, host, card in all_devices}
    diagnosis = report["diagnosis"]
    ranks, candidates, hosts, affected = set(), set(), set(), set()
    unresolved = False
    for candidate in diagnosis.get("candidates", []):
        if "rank" in candidate:
            rank = candidate["rank"]
            if placement.get(rank) == (candidate.get("node"), candidate.get("physical_npu")):
                ranks.add(rank)
                hosts.add(candidate["node"])
            else:
                unresolved = True
        if candidate.get("domain") == "communication":
            paths = candidate.get("verified_shared_paths", [])
            if not paths or any(path not in switches for path in paths):
                unresolved = True
            candidates.update(switches[path] for path in paths if path in switches)
    for collective in diagnosis.get("collectives", []):
        affected.update(collective.get("affected_ranks", []))
        affected.update(collective.get("potentially_waiting_ranks", []))
        if collective.get("status") == "insufficient_evidence":
            unresolved = True
    exposed = {card["rank"] for _, switch, _, card in all_devices if switch["id"] in candidates or switch["lingqu"] in candidates}
    return {"report": report, "candidate_switches": sorted(candidates), "candidate_hosts": sorted(hosts),
            "candidate_ranks": sorted(ranks), "affected_ranks": sorted(affected & placement.keys()),
            "exposed_ranks": sorted(exposed), "unresolved": unresolved}


def write_page(output, snapshot, scenarios):
    assets = Path(__file__).with_name("topology_ui")
    page = (assets / "index.html").read_text()
    payload = json.dumps({"topology": snapshot, "scenarios": scenarios}).replace("<", "\\u003c")
    page = page.replace("/* INLINE_STYLE */", (assets / "topology.css").read_text())
    page = page.replace("/* INLINE_SCRIPT */", (assets / "topology.js").read_text())
    page = page.replace("/* INLINE_PAYLOAD */", payload)
    (output / "index.html").write_text(page)
    return output / "index.html"
