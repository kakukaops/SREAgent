"""Read-only checks of frozen diagnosis windows and optional, aligned point records."""
import argparse
import json
from html import escape
from math import isfinite
from pathlib import Path

from modules.step_trace.src.isolation.fault_isolation import baseline, step_key
from .observation_points import TIMES, CONTEXT, OUTPUTS, example, evaluate


def valid(v):
    return type(v) in (int, float) and isfinite(v) and v >= 0


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def text(v):
    return isinstance(v, str) and bool(v.strip())


def group(op):
    members = op.get("members")
    if (not isinstance(members, list) or len(members) < 2 or
            any(type(i) is not int or i < 0 for i in members) or len(set(members)) != len(members)):
        raise ValueError("invalid collective members")
    ready = op.get("ready_ms") or {}
    names = set(map(str, members))
    seen = {r for r, t in ready.items() if valid(t)}
    problems = []
    if seen != names or set(ready) != names:
        problems.append("成员就绪记录不全或多余")
    if not text(op.get("group_id")) or not text(op.get("sequence_id")):
        problems.append("缺组或操作序号")
    if not valid(op.get("clock_error_ms")) or not text(op.get("clock_alignment_ref")):
        problems.append("缺时钟依据")
    if op.get("same_operation_and_bytes") is not True:
        problems.append("操作或字节量未核实")
    latest = None
    if not problems:
        a, b = sorted(members, key=lambda r: ready[str(r)], reverse=True)[:2]
        if ready[str(a)] - ready[str(b)] > 2*op["clock_error_ms"]:
            latest = a
        else:
            problems.append("最晚输入无法唯一确定")
    return dict(group=op.get("group_id"), seq=op.get("sequence_id"), count=len(names & seen),
                total=len(names), latest=latest, problems=problems,
                transfer=op["transfer_ms"] if valid(op.get("transfer_ms")) else None)


def sample():
    x = example("exposed")
    return dict(format="r138-v1", source="synthetic", run="lab", attempt="a1", step=8,
                microbatch=2, generation=1, operation="shard-10/8:1", clock_ref="demo",
                unit="ms", shard=[10,138], tp=[8,9,10,11], branches=["parallel"],
                tp_ready={"8": 99,"9": 100,"11": 99}, other_finish={"parallel": 90},
                points={k:x[k] for k in TIMES if k not in ("P","Q")},
                checks={k:True for k in CONTEXT}, healthy_compute=60, error=.1)


def points(obj):
    if obj.get("unit") != "ms" or not all(text(obj.get(k)) for k in ("run","attempt","operation")):
        raise ValueError("need run, attempt, operation and millisecond units")
    if any(type(obj.get(k)) is not int or obj[k] < 0 for k in ("step","microbatch","generation")):
        raise ValueError("invalid point identity")
    if obj.get("shard") != [10,138] or obj.get("tp") != [8,9,10,11]:
        raise ValueError("r138-v1 only supports the declared example membership")
    raw = obj["points"]
    if set(raw) - (set(TIMES)-{"Q","P"}):
        raise ValueError("unknown point or supplied aggregate")
    x = {k:v for k,v in raw.items() if valid(v)}
    gaps = []
    for key, field, members in (("Q","tp_ready", ["8","9","11"]), ("P","other_finish", obj.get("branches"))):
        values = obj.get(field, {})
        if (isinstance(members,list) and members and all(map(text,members)) and len(set(members))==len(members)
                and isinstance(values,dict) and set(values)==set(members) and all(map(valid,values.values()))):
            x[key] = max(values.values())
        else:
            gaps.append(field+" 成员不全、重复或时间无效")
    x.update({k:obj["checks"].get(k) is True for k in CONTEXT})
    x["clock"] &= text(obj.get("clock_ref")) and valid(obj.get("error"))
    x["work"] &= valid(obj.get("healthy_compute")) and obj["healthy_compute"] > 0
    x.update(error=obj.get("error"), healthy_compute=obj.get("healthy_compute"))
    timing_errors = []
    for chain in ("BCKRS","BADE","BNLT","EL","TFU","BQF","BPU","SE"):
        for a,b in zip(chain,chain[1:]):
            if a in x and b in x and x[a] > x[b]:
                timing_errors.append(f"{a} 晚于 {b}，需复核时间域或依赖")
    if all(k in x for k in "FPU") and x["U"] != max(x["F"],x["P"]):
        gaps.append("汇合与更新结束不一致")
    if timing_errors:
        gaps.extend(timing_errors)
        x["identity"] = False
    if gaps:
        x["join"] = False
    missing = [k for k in TIMES if k not in x]
    gaps.extend(CONTEXT[k] for k in CONTEXT if not x[k])
    values = evaluate(x,None)
    values.pop("review")
    return dict(source=obj["source"], name=obj["run"], step=obj["step"], missing=missing,
                gaps=gaps, values=values, groups=[], stages=[])


def audit(obj):
    if not text(obj.get("source")):
        raise ValueError("source required")
    if obj.get("format") == "r138-v1":
        return points(obj)
    ident = obj["identity"]
    if not all(text(ident.get(k)) for k in ("run_id","attempt_id","cluster_id","namespace")):
        raise ValueError("window identity required")
    sid = step_key(ident["step_id"])
    target, = [s for s in obj["steps"] if step_key(s["step_id"]) == sid]
    result = baseline(obj,sid)
    groups = [group(op) for op in target.get("collectives",[])]
    keys = [(g["group"],g["seq"]) for g in groups]
    if len(set(keys)) != len(keys):
        raise ValueError("ambiguous collective identity")
    stages = [f'R{p["rank"]} {p["phase"]}' for p in target.get("rank_phases",[])
              if p.get("comparable") is True and valid(p.get("duration_ms")) and valid(p.get("healthy_ms"))
              and p["healthy_ms"] > 0]
    return dict(source=obj["source"],name=ident["run_id"],step=sid,groups=groups,
                status=result["status"],duration=target.get("duration_ms"),stages=stages,
                missing=list(TIMES),gaps=["普通窗口只检查摘要，未映射到 R138 原始时间轴。缺少映射不代表现场没有该数据。"])


def render(results):
    def e(v):
        return escape(str(v)) if v is not None else "未知"
    rows = []
    for r in results:
        parts = [f'<h2>{e(r["name"])} · Step {e(r["step"])}</h2><p>来源 {e(r["source"])}</p>']
        if "status" in r:
            parts.append(f'<p>更新耗时 {e(r["duration"])} ms　基线状态 {e(r["status"])}　目标步可比阶段摘要 {e("、".join(r["stages"]) or "无")}</p>')
        for g in r["groups"]:
            rank = "未知" if g["latest"] is None else "R"+str(g["latest"])
            parts.append(f'<p>{e(g["group"])} / {e(g["seq"])}　就绪 {g["count"]}/{g["total"]}　唯一最晚输入 {rank}　传输摘要 {e(g["transfer"])} ms（未独立复算）　{e("、".join(g["problems"]))}</p>')
        if "values" in r:
            parts.append("<table>"+"".join(f'<tr><td>{OUTPUTS[k]}</td><td>{e(v)}</td></tr>'
                         for k,v in r["values"].items())+"</table>")
        parts.append("<p>未映射或无效的点　"+e("、".join(r["missing"]) or "无")+"</p>")
        parts.extend("<p>"+e(g)+"</p>" for g in r["gaps"])
        rows.append("<section>"+"".join(parts)+"</section>")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>慢步证据核查</title><style>body{max-width:960px;margin:auto;padding:3%;background:#edf3f6;color:#16364c;font:16px/1.7 system-ui;overflow-wrap:anywhere}section{background:white;padding:12px 24px;margin:15px 0;border-radius:12px}td{padding:5px 16px;border-bottom:1px solid #dae7e9}h2{font-size:20px}</style>
<h1>慢步证据核查</h1><p>只读单窗口。时间单位 ms。普通窗口按声明的成员表检查最晚输入，未核验真实拓扑。R138 模式仅适用示例依赖，身份、时钟、工作量与依赖由输入方声明。结果用于查缺，不代表生产准入、因果证明或驱逐授权。</p>"""+"".join(rows)+"</html>"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="*", type=Path)
    parser.add_argument("--sample", action="store_true", help="print the synthetic point schema")
    args = parser.parse_args()
    if args.sample:
        print(json.dumps(sample(), indent=2))
        return
    if not args.inputs:
        parser.error("provide frozen JSON windows or --sample")
    for path in args.inputs:
        if not path.is_file() or path.stat().st_size > 8*1024*1024:
            parser.error("expected a local JSON file up to 8 MiB")
    try:
        results = [audit(json.loads(path.read_text(),object_pairs_hook=unique)) for path in args.inputs]
    except (OSError,KeyError,ValueError,TypeError,AttributeError,OverflowError) as exc:
        parser.error(f"invalid evidence: {exc}")
    print(render(results))


if __name__ == "__main__":
    main()
