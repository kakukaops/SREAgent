"""Read the current synthetic window through Nightingale, using the production inspection service."""
from contextlib import closing
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from modules.cluster_inspection.src import service, workflow
from . import inspection_data as sim


def run(config, end, user, *, publish=None):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        path = folder/"example.json"
        path.write_text(json.dumps(config))
        api = service.Inspections(folder/"results",sim.NAMESPACE,path)
        try:
            task = api.call(workflow.MANUAL,dict(job_name=sim.JOB["job_uid"],end_ms=end),user)["task_id"]
        finally:
            api.close()
        result = api.call(service.SUMMARY,dict(task_id=task),user)
        if result["state"]!="completed":
            raise RuntimeError(result["state"])
        joint = api.call(service.DIAGNOSIS,dict(task_id=task),user)["joint"]
        summary=result["summary"]
        metrics=result["metric_checks"]
        details = dict(start_ms=summary["start_ms"],end_ms=end,coverage=summary["coverage"],
                    observed=metrics["observed"],expected=metrics["expected"],outcomes=metrics["outcomes"],
                    issues=summary.get("issues"),logs=result["log_checks"],joint=joint)
        html=api.report(task,user)
        if publish:
            from .inspection_results import snapshot
            with closing(api.connect()) as db:
                publish(snapshot(db,task,details),html)
        return details,html


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end-ms",type=int,default=int(time.time()*1000)-4000)
    parser.add_argument("--seconds",type=int,default=150,choices=range(30,601),metavar="30..600")
    parser.add_argument("--prom",type=int,default=2)
    parser.add_argument("--es",type=int,default=4)
    parser.add_argument("--user",default="root")
    parser.add_argument("--registry",type=Path,help="Save a fixed registration instead of reading the sources")
    parser.add_argument("--report",type=Path)
    args=parser.parse_args()
    config=sim.registry(args.end_ms,args.seconds,args.prom,args.es,args.user)
    if args.registry:
        with args.registry.open("x") as f:
            json.dump(config,f,indent=2)
        return
    os.environ.setdefault("SRE_INSPECTION_QUERY_URL","http://127.0.0.1:17086")
    result,html=run(config,args.end_ms,args.user)
    print(json.dumps(result,ensure_ascii=False))
    if args.report:
        with args.report.open("xb") as f:
            f.write(html)
    if result["coverage"]!="complete" or result["observed"]!=result["expected"]:
        raise SystemExit(2)


if __name__=="__main__":
    main()
