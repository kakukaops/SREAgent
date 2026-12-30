"""Offline timing contracts for a single dependency chain. No collection hooks."""
import json
from math import isfinite
from pathlib import Path

from .inject import DEFAULT, cluster
from modules.step_trace.lab.xing.xing_topology import build

HERE = Path(__file__).parents[1]
TIMES = {
    "B": "同一更新起点", "C": "R138 计算开始", "K": "R138 计算结束",
    "R": "R138 最后输入写完", "A": "R10 最后输入写完",
    "S": "R138 通信设备开始", "D": "R10 通信设备开始",
    "E": "R10 本地通信完成", "N": "R10 消费流需要输入", "L": "R10 消费流放行",
    "T": "R10 下游 TP 输入就绪", "Q": "同次 TP 其余三人最晚就绪",
    "F": "消费分支到达最终汇合", "P": "其余必需分支最晚到达汇合", "U": "成功更新结束",
}
CONTEXT = {
    "identity": "更新、微批、操作、流及成员一一匹配",
    "clock": "跨设备同一时间坐标，单端误差有界",
    "work": "健康计算历史及同角色工作量可比",
    "edge": "核实计算到输入、通信到消费的单一依赖",
    "join": "核实 TP 和最终汇合的所有必需前驱",
    "stable": "替换计算后排队、传输与后续工作时长保持不变的假设",
    "binding": "事故时有效的物理绑定", "signal": "同卡同期有独立支持信号",
}
OUTPUTS = {
    "step": "更新耗时", "extra": "计算增量", "progress": "R138 输入进度",
    "late": "唯一最晚输入", "tail": "就绪后尾段", "transfer": "估计传输段",
    "wait": "实等", "block": "生产者阻塞", "rest": "放行剩余间隔",
    "tp": "TP 最晚就绪", "gain": "仅恢复计算的收益", "review": "单步本地退化线索",
}
MODES = {"exposed": "独占关键路径", "hidden": "完全掩盖", "tie": "并列关键路径",
         "queue": "通信开始延后", "release": "放行另有延迟", "early": "提前完成"}


def example(mode):
    # A synthetic device clock shared only by these fixtures. Q and P are
    # sufficient statistics of complete, independently observed sibling sets.
    if mode not in MODES:
        raise ValueError(mode)
    values = dict(B=0, C=20, K=100, R=100, A=80, S=100, D=80, E=105, N=78, L=105,
                  T=120, Q=100, F=130, P=90, U=130)
    values.update({
        "hidden": dict(F=120, P=130), "tie": dict(P=130),
        "queue": dict(S=104), "release": dict(L=110, T=125, F=135, U=135),
        "early": dict(N=110, L=110, T=125, F=135, U=135),
    }.get(mode, {}))
    return values | dict.fromkeys(CONTEXT, True) | dict(healthy_compute=60, error=.1)


def evaluate(x, uid):
    out = dict.fromkeys(OUTPUTS)
    if x.get("identity") is not True:
        return out

    def have(*keys):
        return all(x.get(k) is True if k in CONTEXT else
                   type(x.get(k)) in (int, float) and isfinite(x[k]) and x[k] >= 0 for k in keys)

    def ordered(keys):
        return have(*keys) and all(x[a] <= x[b] for a, b in zip(keys, keys[1:]))

    aligned = have("clock", "error")
    if ordered("BU") and x["U"] > x["B"]:
        out["step"] = x["U"] - x["B"]
    if ordered("CK") and have("work", "healthy_compute") and x["healthy_compute"] > 0:
        out["extra"] = x["K"] - x["C"] - x["healthy_compute"]
    if ordered("BR") and aligned:
        out["progress"] = x["R"] - x["B"]
    if aligned and have("R", "A"):
        if abs(x["R"] - x["A"]) > 2*x["error"]:
            out["late"] = "R138" if x["R"] > x["A"] else "R10"
        if have("E") and x["E"] >= max(x["R"], x["A"]):
            out["tail"] = x["E"] - max(x["R"], x["A"])
    if aligned and ordered("SE") and ordered("DE"):
        out["transfer"] = x["E"] - max(x["S"], x["D"])
    if ordered("NL"):
        out["wait"] = x["L"] - x["N"]
    if have("edge", "N", "E"):
        out["block"] = max(0, x["E"] - x["N"])
        if ordered("NL") and ordered("EL"):
            out["rest"] = out["wait"] - out["block"]
    if aligned and have("T", "Q"):
        out["tp"] = max(x["T"], x["Q"])
    # Single-step lead only. Multi-step qualification lives in node_scope.
    if (have("binding", "signal", "edge") and out["late"] == "R138"
            and ordered("CKR") and out["extra"] is not None and out["extra"] > 2*x["error"]):
        out["review"] = uid
    # Conservative admission for this specific replay, not a claim that
    # every runtime must export each of these quantities separately.
    if not (have("join", "stable") and all(out[k] is not None for k in OUTPUTS if k not in ("gain", "review"))
            and out["late"] == "R138" and out["extra"] > 2*x["error"]
            and ordered("BCKRSELTF") and ordered("BADE") and ordered("BN")
            and ordered("BQF") and ordered("BP") and x["U"] == max(x["F"], x["P"])):
        return out
    end = max(x["S"] - out["extra"], x["D"]) + out["transfer"]
    release = max(x["N"], end) + out["rest"]
    tp = max(release + x["T"] - x["L"], x["Q"])
    finish = max(tp + x["F"] - out["tp"], x["P"])
    out["gain"] = x["U"] - finish
    return out


def report():
    mesh = cluster(1024)
    views = build(json.loads(DEFAULT.read_text()))["views"]
    if views["shard"]["members"]["10"] != [10, 138] or views["tp"]["members"]["2"] != [8, 9, 10, 11]:
        raise ValueError("unexpected shard")
    uid = mesh["assets"][138][1]
    cases = {}
    for mode in MODES:
        x = example(mode)
        full = evaluate(x, uid)
        drops = {}
        for k in TIMES | CONTEXT:
            truncated = x.copy()
            del truncated[k]
            result = evaluate(truncated, uid)
            drops[k] = [field for field in OUTPUTS if full[field] is not None and result[field] is None]
        cases[mode] = dict(times={k:x[k] for k in TIMES}, full=full, drops=drops)
    return dict(times=TIMES, context=CONTEXT, outputs=OUTPUTS, modes=MODES, cases=cases)


def render():
    data = json.dumps(report(), ensure_ascii=False, separators=(",", ":"))
    return (HERE/"lab/observation_points.tpl").read_text().replace("__DATA__", data)


if __name__ == "__main__":
    (HERE/"docs/observation-points.html").write_text(render())
