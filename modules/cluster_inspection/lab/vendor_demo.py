"""Demonstrate the opt-in vendor frequency check on synthetic samples."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .fleet_budget import fixture
from .token_budget import SKILL, estimate_rounds
from ..src import batch, service, vendor_rules as fd


def example():
    config = json.loads((Path(__file__).parents[1]/"examples/vendor-a3.json").read_text())
    config["plans"][0]["verified_prom"] = True
    values = {fd.FREQ:[1600,1490,1500,1510,1500], fd.POWER:[260,245,231,226,228],
              fd.TEMP:[90,96,100,105,99], fd.UTIL:[75,87,85,84,90]}

    def fetch(*args):
        reply = fixture(set())(*args)
        for row in reply.get("data",{}).get("result",[]):
            seq = values[row["metric"]["__name__"]]
            row["values"] = [[1767225600+15*i,str(v)] for i,v in enumerate(seq)]
        return reply

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root/"registry.json"
        path.write_text(json.dumps(config))
        api = service.Inspections(root/"jobs", "training", path, fetch=fetch)
        try:
            first = api.call(service.START, {"plan_id":"vendor-a3"}, "operator")
        finally:
            api.close()
        args = {"task_id":first["task_id"]}
        return [first, api.call(service.STATUS,args,"operator"), api.call(service.SUMMARY,args,"operator"),
                api.call(service.EVIDENCE,dict(args,ref="metric-checks"),"operator")]


if __name__ == "__main__":
    import tiktoken
    enc = tiktoken.get_encoding("o200k_base")
    replies = example()
    sizes = [len(enc.encode_ordinary(batch.encode(r).decode())) for r in replies]
    print(json.dumps(dict(evidence=replies[-1]["evidence"], tokens=sizes,
                          budget=estimate_rounds(len(enc.encode_ordinary(SKILL.read_text())),sizes))))
