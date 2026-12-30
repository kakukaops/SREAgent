"""Offline cost of extracting one complete RankTable observation, no network I/O."""
from copy import deepcopy
import json
from pathlib import Path
from time import perf_counter

from ..src import history


def example(size):
    sample = history.load(Path(__file__).parents[1]/"examples/history/snapshot-a.json")
    data = deepcopy(sample)
    nodes, pods, assets, servers = [], [], [], []
    for i in range(size // 8):
        host = f"10.10.{i // 250}.{i % 250 + 1}"
        uid = f"node-{i:04d}"
        nodes.append(dict(metadata=dict(name=uid, uid=uid)))
        pod = deepcopy(sample["pods"]["items"][0])
        pod["metadata"].update(uid=f"pod-{i:04d}", annotations={
            "huawei.com/AscendReal": ",".join(f"npu-{d}" for d in range(8))})
        pod["spec"]["nodeName"] = uid
        pod["status"]["hostIP"] = host
        pods.append(pod)
        servers.append(dict(server_id=host, device=[dict(device_id=str(d), rank_id=str(i*8+d)) for d in range(8)]))
        assets.extend(dict(node_uid=uid, device_id=str(d), exporter_vdie_id=str(d),
                           physical_npu=f"{uid}-card-{d}", allocation_token=f"npu-{d}") for d in range(8))
    data["rank_table"]["data"]["hccl.json"] = json.dumps(dict(status="completed", server_list=servers))
    data.update(nodes=dict(items=nodes), pods=dict(items=pods), inventory=assets, expected_ranks=list(range(size)))
    return data


if __name__ == "__main__":
    for size in (1024, 8192, 10000):
        data = example(size)
        start = perf_counter()
        point = history.observe(data)
        elapsed = perf_counter() - start
        assert len(point["roster"]["members"]) == size
        print(size, round(elapsed, 3), len(json.dumps(point, indent=2).encode()))
