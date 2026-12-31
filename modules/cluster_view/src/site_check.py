"""Offline cross-check of normalized, anonymized site inventories. No import into demo state."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path


def unique(rows, key):
    indexed={}
    for row in rows:
        obj=row[key]
        if not isinstance(obj,str) or not obj.strip() or obj in indexed:
            raise ValueError(f"empty or duplicate {key}")
        indexed[obj]=row
    return indexed


def check(data):
    scope=data["scope"]
    for k in ("cluster","job","attempt","revision"):
        if not isinstance(scope[k],str) or not scope[k].strip():
            raise ValueError("incomplete scope")
    if not all(type(scope[k]) is int for k in ("from_ms","at_ms","until_ms")) or not (
            0<=scope["from_ms"]<=scope["at_ms"]<scope["until_ms"]):
        raise ValueError("inventory not valid at observation")
    nodes=unique(data["devices"],"id")
    domains, dies, links=defaultdict(set),set(),Counter()
    used=set()
    for obj,row in nodes.items():
        if row["kind"] not in ("card","l1","l2","leaf","spine"):
            raise ValueError("unknown device kind")
        if row["kind"]!="spine" and not row.get("physical_domain"):
            raise ValueError("physical domain required")
        if row["kind"] in ("card","l1") and not row.get("node_uid"):
            raise ValueError("host identity required")
        if row["kind"] in ("l1","l2") and (type(row.get("plane")) is not int or row["plane"]<0):
            raise ValueError("missing plane")
        if row["kind"]=="card":
            for die in unique(row["dies"],"id"):
                if die in dies:
                    raise ValueError("Die must have globally unique identity")
                dies.add(die)
            if len(row["dies"])!=2:
                raise ValueError("dual Die profile requires two Die per card")
    wires={}
    nics=defaultdict(set)
    for link in data["links"]:
        a,b=link["left"],link["right"]
        for ep in (a,b):
            k=ep["device"],ep["port"]
            if k in used or k[0] not in nodes or not isinstance(k[1],str) or not k[1].strip():
                raise ValueError("unregistered or duplicate endpoint")
            used.add(k)
        x,y=nodes[a["device"]],nodes[b["device"]]
        kind=x["kind"],y["kind"]
        if kind not in {("card","l1"),("l1","l2"),("card","leaf"),("leaf","spine")}:
            raise ValueError("invalid link layers")
        if y["kind"] in ("l1","l2") and x["physical_domain"]!=y["physical_domain"]:
            raise ValueError("cross-domain UB edge")
        if kind==("card","l1") and x["node_uid"]!=y["node_uid"]:
            raise ValueError("cross-host electrical link")
        if kind==("l1","l2") and x["plane"]!=y["plane"]:
            raise ValueError("cross-plane optical link")
        if x["kind"]=="card":
            if a.get("die") not in {d["id"] for d in x["dies"]}:
                raise ValueError("invalid Die binding")
            if y["kind"]=="leaf":
                nics[a["die"]].add(a["port"])
        links["-".join(kind)]+=1
        wires[a["device"],a["port"]]=(b["device"],b["port"])
    bound={}
    for row in data["members"]:
        rank=row["rank"]
        card=nodes[row["card"]]
        if type(rank) is not int or rank<0 or rank in bound or card["kind"]!="card":
            raise ValueError("duplicate rank or invalid card")
        if (card["node_uid"]!=row["node_uid"] or row["die"] not in {d["id"] for d in card["dies"]}
                or row["die"] in bound.values() or not row.get("logical_group")):
            raise ValueError("rank/host/Die conflict")
        bound[rank]=row["die"]
        domains[row["logical_group"]].add(card["physical_domain"])
    if not bound or set(bound)!=set(range(scope["world_size"])):
        raise ValueError("incomplete rank inventory")
    if any(len(v)>1 for v in domains.values()):
        raise ValueError("logical group crosses physical domain")
    for card in (r for r in nodes.values() if r["kind"]=="card"):
        for die in card["dies"]:
            other=die.get("backup_die")
            if other is not None and (other==die["id"] or other not in {v["id"] for v in card["dies"]}
                                      or not nics[other] or not nics[die["id"]]):
                raise ValueError("unverified backup mapping")
    missing=0
    for expected in data["expected_links"]:
        if wires.get((expected["local"],expected["port"]))!=(expected["peer"],expected["peer_port"]):
            missing+=1
    return dict(rank_count=len(bound),logical_groups=len(domains),physical_domains=len(set().union(*domains.values())),
                cards=sum(r["kind"]=="card" for r in nodes.values()),dies=len(dies),links=dict(links),
                missing_or_mismatched=missing,unverified=len(data["expected_links"])==0,
                extra_links=len(wires.keys()-{(r["local"],r["port"]) for r in data["expected_links"]}))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("inventory",type=Path)
    args=parser.parse_args()
    try:
        result=check(json.loads(args.inventory.read_text()))
    except (ValueError,KeyError,TypeError,OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result,ensure_ascii=False))
    if result["missing_or_mismatched"] or result["unverified"] or result["extra_links"]:
        raise SystemExit(1)
