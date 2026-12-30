"""One synthetic, scoped trigger/control pair for every catalog metric, using real fleet and audit code."""
from collections import Counter
from .metric_samples import series, identity_for, STEP, END
from .fleet_budget import fixture
from ..src import batch, catalog_checks as checks, fleet, metric_audit, policy, rules
from ..src.inspection_catalog import catalog

def case(field, mode):
    name = field.name
    identity = identity_for(field,"one")
    names = [name]
    if name in rules.RATIOS:
        names.append(rules.RATIOS[name][0])
    if name in policy.DEPENDENCIES:
        names.append(policy.DEPENDENCIES[name])
    if name == checks.FREQUENCY:
        names.append(checks.UTIL)
    plan = dict(inspection_id="library-test",source="synthetic",cluster_id="lab",start_ms=END-30*STEP,
                end_ms=END, max_gap_ms=STEP,progress_limit_ms=60000,
                groups=[dict(inventory=[identity], metrics=names)])

    def fetch(source,path,fields,timeout):
        response = fixture(set())(source,path,fields,timeout)
        if source == "prom":
            if mode=="missing":
                response["data"]["result"] = []
            for row in response["data"]["result"]:
                external = row["metric"]["__name__"]
                if name in checks.INDEXED:
                    assert external == name[:-1]+identity[checks.INDEXED[name]]
                    assert checks.INDEXED[name] not in row["metric"]
                    external=name
                values = series(external, mode=="trigger", name)
                row["values"] = [[(END-(len(values)-1-i)*STEP)//1000,str(v)] for i,v in enumerate(values)]
        return response

    rows = []
    fleet.inspect_fleet(plan, trusted_prom=True, fetch=fetch, emit=rows.append, namespace="training")
    metric = next(m for row in rows for m in row.get("metrics",[]) if m["metric"]==name)
    resource, = metric["resources"]
    return metric_audit.decide(plan,metric,resource,None)[:2]


def verify():
    results = {}
    for c in catalog():
        name = c.name
        control, trigger, missing = (case(c,m) for m in ("control","trigger","missing"))
        if name in checks.DERIVED | {batch.ERROR_CODE}:
            assert trigger[0] == control[0] == "support" and trigger[1]!=control[1], (name, control,trigger)
        elif name in checks.SUPPORT:
            assert control[0]=="support" and trigger[0]=="unknown", (name, control, trigger)
        else:
            assert control[0]=="normal_samples", (name, control)
            expected = "signal" if name in rules.HEALTH | rules.ERRORS else "candidate"
            assert trigger[0]==expected, (name,trigger)
        assert missing[0]=="not_evaluated", (name,missing)
        results[name]=(control,trigger,missing)
    return results


def full_registry():
    """Separate the target of each check from any necessary support series."""
    groups, assets, profiles = [], [], {}
    targets = {}
    for idx, c in enumerate(catalog(),1):
        tag = f"sample-{idx:03}"
        identity = identity_for(c,tag)
        metrics = [c.name]
        if c.name in rules.RATIOS:
            metrics.append(rules.RATIOS[c.name][0])
        if c.name in policy.DEPENDENCIES:
            metrics.append(policy.DEPENDENCIES[c.name])
        if c.name == checks.FREQUENCY:
            metrics.append(checks.UTIL)
        profiles[tag]=metrics
        assets.append(dict(profile=tag,labels=identity))
        groups.append(dict(inventory=[identity],metrics=metrics))
        targets[tag]=c.name
    scope=dict(source="synthetic",cluster_id="lab",start_ms=END-30*STEP,end_ms=END)
    plan=dict(scope,inspection_id="catalog-a3",groups=groups,max_gap_ms=STEP,progress_limit_ms=60000)
    item=dict(plan=plan,users=["operator"],budget=dict(seconds=60),verified_prom=True,
              snapshot=dict(scope,revision="demo-only",capabilities=profiles,assets=assets))
    return dict(namespace="training",plans=[item]), targets


def through_service(mode="trigger"):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    import json
    from ..src import service
    config,targets=full_registry()

    def fetch(source,path,fields,timeout):
        reply=fixture(set())(source,path,fields,timeout)
        if source=="prom":
            for row in reply["data"]["result"]:
                labels=row["metric"]
                tag=next(v for k,v in labels.items() if k!="__name__" and v.startswith("sample-"))
                target=targets[tag]
                name=target if target in checks.INDEXED else labels["__name__"]
                values=series(name,mode=="trigger",target)
                row["values"]=[[(END-(len(values)-1-i)*STEP)//1000,str(v)] for i,v in enumerate(values)]
            if mode=="missing":
                reply["data"]["result"]=[]
        return reply

    with TemporaryDirectory() as d:
        root=Path(d)
        path=root/"registry.json"
        path.write_text(json.dumps(config))
        api=service.Inspections(root/"db","training",path,fetch=fetch)
        try:
            first=api.call(service.START,{"plan_id":"catalog-a3"},"operator")
        finally:
            api.close()
        args={"task_id":first["task_id"]}
        replies=[first,api.call(service.STATUS,args,"operator"),api.call(service.SUMMARY,args,"operator")]
        from contextlib import closing
        with closing(api.connect()) as db:
            rows=list(metric_audit.decisions(db,args["task_id"],config["plans"][0],None))
        primary={}
        for pos,row in enumerate(rows):
            tag=next(v for v in row["labels"].values() if v.startswith("sample-"))
            if row["metric"]==targets[tag]:
                primary[row["metric"]]=row["decision"],row["reason"]
            if row.get("reason")=="window_shift_high" and len(replies)==3:
                replies.append(api.call(service.EVIDENCE,dict(args,ref="metric-checks",position=pos),"operator"))
        return primary,replies,api.report(args["task_id"],"operator")

if __name__ == "__main__":
    from pathlib import Path
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report",type=Path,help="New file for the synthetic trigger report")
    args = parser.parse_args()
    cases = verify()
    for i, mode in enumerate(("control","trigger","missing")):
        result, replies, report = through_service(mode)
        if result != {k: row[i] for k,row in cases.items()}:
            raise ValueError("inconsistent audit in "+mode)
        print(mode, len(result), dict(Counter(v[0] for v in result.values())))
        if mode=="trigger" and args.report:
            with args.report.open("xb") as file:
                file.write(report)
