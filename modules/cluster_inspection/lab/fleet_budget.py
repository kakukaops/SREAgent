"""Offline fleet sizing. The fake backend reads the selectors issued by the scheduler."""
import json
import re
from itertools import product

from ..src.batch import encode
from ..src.fleet import inspect_fleet
from .token_budget import METRICS, SKILL, estimate


def plan_for(size):
    return dict(inspection_id="fleet-001", cluster_id="lab-a3", source="synthetic",
                start_ms=1767225600000, end_ms=1767225900000,
                groups=[dict(metrics=METRICS, inventory=[
                    dict(node_uid=f"node-{i//8:04d}", vdie_id=str(i % 8)) for i in range(size)])])


def fixture(signal_nodes, die_owners=None):
    def fetch(source, path, fields, timeout):
        if source == "es":
            return dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                        hits=dict(total=dict(value=0, relation="eq"), hits=[]))
        query = fields["query"]
        name = query.split("{")[0]
        labels = {key: value.split("|") for key, value in re.findall(r'(\w+)=~?"([^"]+)"', query)}
        normal = dict(zip(METRICS, ["1", "1", "62", "285", "0.86", "1600", "46080", "65536"]))
        rows = []
        for values in product(*labels.values()):
            item = dict(zip(labels, values))
            if "vdie_id" in item and "node_uid" not in item and die_owners is not None:
                item["node_uid"] = die_owners[item["vdie_id"]]
            fault = name == METRICS[0] and item.get("node_uid") in signal_nodes
            value = normal.get(name, "0")
            rows.append(dict(metric=dict(__name__=name, **item),
                             values=[[1767225600, value], [1767225900, "0" if fault else value]]))
        return dict(status="success", data=dict(resultType="matrix", result=rows))
    return fetch


def main():
    import tiktoken
    enc = tiktoken.get_encoding("o200k_base")
    skill = len(enc.encode_ordinary(SKILL.read_text()))
    for size, faults in ((1024, 2), (8192, 0), (8192, 2), (8192, 1024)):
        signals = {f"node-{i:04d}" for i in range(faults)}
        result = inspect_fleet(plan_for(size), fetch=fixture(signals), trusted_prom=True)
        assert result["health_signal_nodes"] == faults and result["coverage"] == "complete"
        raw = encode(result)
        tokens = len(enc.encode_ordinary(raw.decode()))
        print(json.dumps(dict(targets=size, signals=faults, skill=skill, batches=result["batches"],
                              queries=result["queries"], shown=len(result["examples"]),
                              summary_bytes=len(raw), summary_tokens=tokens,
                              basic=estimate(skill, tokens, 2000), extended=estimate(skill, tokens, 2000, 2))))


if __name__ == "__main__":
    main()
