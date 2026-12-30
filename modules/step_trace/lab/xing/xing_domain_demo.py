"""Generate synthetic, partial A3 windows for offline domain comparisons."""
import argparse
import json
from copy import deepcopy
from pathlib import Path

from .xing_physical import fixture
from .xing_topology import build
from .xing_window import require

SCENARIOS = ("device", "host", "superpod", "common", "mixed", "wait", "missing")


def scenario(config, name):
    require(name in SCENARIOS, "unknown simulation")
    data = fixture(config)
    mesh = build(config)
    template = data["batch"]["windows"][4]
    data["batch"]["windows"] = []
    bindings = data["config"]["bindings"]
    binding = bindings["138"].copy()
    # The pod/host placement below is only a fixture for the documented mesh order.
    for pod in range(3):
        for offset in (10, 11):
            rank = 256 * pod + offset
            gid = mesh["ranks"][rank]["groups"]["shard"]
            members = mesh["views"]["shard"]["members"][gid]
            require(members == [rank, rank+128], "demo needs the default 1024 mesh order")
            w = deepcopy(template)
            w.update(id=f"shard-{gid}", nodes={str(r): f"demo-{r//8}" for r in members})
            w["scope"]["group_id"] = gid
            data["batch"]["windows"].append(w)
            for r in members:
                bindings[str(r)] = dict(binding, node=w["nodes"][str(r)], node_uid=f"demo-host{r//8}",
                                        superpod=f"demo-pod{pod}", physical_npu=f"demo-npu{r}",
                                        exporter_vdie_id=f"demo-die{r%8}")
            for step in w["steps"]:
                for row, r in zip(step["rows"], members):
                    slow = {"device": r == 138, "host": r in (138, 139), "superpod": pod == 0,
                            "common": True, "mixed": r in (138, 394),
                            "wait": r == 138, "missing": r == 138}[name]
                    extra = 20 if slow and step["kind"] == "incident" else 0
                    wait = extra if name == "wait" else 0
                    row.update(rank=r, progress_ms=80+extra, ready_ms=80+extra,
                               compute_ms=60+extra-wait, upstream_wait_ms=wait)
                finish = max(row["ready_ms"] for row in step["rows"]) + 5
                for row in step["rows"]:
                    row["end_ms"] = finish
    if name == "missing":
        del bindings["139"]
    if name != "device":
        data["telemetry"]["samples"] = []
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("scenario", choices=SCENARIOS)
    args = parser.parse_args()
    print(json.dumps(scenario(json.loads(args.config.read_text()), args.scenario), indent=2))
