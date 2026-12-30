"""Executable scope contracts. Only scalar observations go to the ordinary diagnostic path."""
import json
from pathlib import Path

from .blind_worker import run
from .inject import CASES, cluster, inject
from .paired_loss import expand

HERE = Path(__file__).parents[1]
SEED = 41
# Source fixture, deterministic mutation, expected scope, expected UID set, observed limitation.
# "all" refers to the fixture key, never to the output of the diagnostic engine.
BASE = {
    "healthy": ("normal", "none", "更新耗时处于健康范围", "未触发慢步流程。"),
    "transient": ("pending", "none", "只有第 8 步出现尖峰", "等待后续更新。重复读取同一步不能补足连续三步。"),
    "compute": ("review", "all", "同卡计算反复延长，频率从 1500 降至 950 MHz", "复核该卡所在节点。还需核实降频原因与上游影响。"),
    "host": ("review", "all", "Host 阶段反复延长，同机 CPU PSI 升高", "复核该主机。PSI 不能区分容器争用与具体进程。"),
    "data": ("review", "all", "取数阶段反复延长，绑定盘读时延从 2 升至 40 ms", "复核取数受影响节点。仅凭本机记录无法区分本地盘与共享后端。"),
    "same_node": ("review", "all", "同机两张卡都有独立计算及频率旁证", "按节点 UID 合并，保留两条 Rank 证据。"),
    "within": ("review", "all", "同一 CP 组的两个节点分别出现计算退化和降频", "两台都列入。组内仍有足量可比的同伴。"),
    "across": ("review", "all", "不同 CP 组的三台节点分别出现计算退化和降频", "按 UID 取并集，保留三台。"),
    "wait": ("review", "all", "TP 一人迟到，传输正常，迟到者有计算与降频证据", "只复核迟到者所在节点。其余三人是可能等待者，同机时也不能把等待当成证据。"),
    "cp_wait": ("review", "all", "CP 跨机迟到，传输正常，迟到者有独立旁证", "只复核迟到者所在节点。其他 31 人只记录可能等待。"),
    "shared": ("shared_domain", "none", "TP 成员就绪接近，传输从 20 延长到 65 ms", "交通信组复查。缺少实际路径及双端信号，不能指定端口或坏机。"),
    "common": ("shared_domain", "none", "CP 组内多步整体偏慢，组内没有足够的个体偏离", "保留比较组。共同偏移不能区分负载、上游与共享设施。"),
    "work": ("partial", "none", "工作量由 100 增到 180，耗时也增加", "仅保留时序候选。先按同工作量分层比较。"),
    "late": ("review", "all", "目标步结束 2.5 秒后才可读阶段摘要", "首轮未闭合，第二轮读到重复退化及旁证。这里只验证可见性。"),
    "unordered": ("review", "all", "同一批事件乱序返回，时间与更新号一致", "按更新号复原顺序。乱序与重复、错步需分开处理。"),
    "missing": ("partial", "none", "异常成员三个慢步均无进度点，也无通信迟到记录", "只能确认作业慢。当前查询没有可追查成员，不能按其他人等待时长补出故障机。"),
    "unbound": ("partial", "none", "同步前偏慢，事故时没有有效绑定", "止于 Rank。补事故时间对应的节点、Pod 和物理卡绑定。"),
    "one_step": ("partial", "none", "第 6、7 步阶段摘要缺失，仅有目标步", "缺少同一绑定的重复阶段证据。单步旁证不足。"),
    "no_signal": ("partial", "none", "计算反复延长，设备频率没有对应变化", "保留调查对象。独立旁证未达到支持条件。"),
    "too_many": ("review", "all", "九台独立异常，单轮最多读取八个 Rank", "第一轮查八台，第二轮补一台。绑定和事故一致时九台均可复核。"),
    "confounded": ("partial", "none", "负载由 100 增到 180，伴随同卡降频", "负载不可比时，降频也不能单独证明计算故障。"),
}

# The operation in the communication controls is an independent TP observation.
EXTRA = {
    "normal_op": ("compute", "正常通信与计算异常并存", "review", "all", "同机 TP 就绪差 0 ms，传输 20 ms，计算独立退化", "正常通信不否决计算旁证，也不产生通信候选。"),
    "clock": ("compute", "时钟误差跨越阈值", "partial", "none", "就绪差 0 ms，单端误差 7 ms，健康上界 12 ms", "最大可能偏差为 14 ms。无法排除传播，相关成员暂停复核。"),
    "unmatched": ("compute", "操作或字节数不可比", "partial", "none", "同组有通信记录，但未确认同操作和同字节量", "不能用正常传输值消除疑点。核实操作身份及工作量。"),
    "mixed": ("wait", "同时迟到和传输变慢", "partial", "none", "就绪偏差显著，传输也从 20 增到 50 ms", "两类延迟共存。当前规则没有分离两者的依据，保留未决。"),
    "incomplete": ("cp_wait", "同次通信缺一名成员", "partial", "none", "CP 就绪记录缺一个时间戳", "不能确定最晚成员。补齐同组同次记录，相关组暂缓节点复核。"),
    "only_late": ("wait", "只有迟到线索", "partial", "none", "通信识别出迟到者，缺进度及阶段明细", "保留迟到 Rank 和可能等待者。即使有降频也不能直接报节点。"),
    "late_detail": ("cp_wait", "进度缺测，迟到者有本地证据", "partial", "all", "CP 迟到者自身进度缺失，已有阶段摘要和同卡旁证", "通过迟到成员补查已有明细。可复核该节点，进度覆盖缺口仍阻止整单交接。"),
    "other_gap": ("compute", "其他四组缺测", "partial", "all", "R896–1023 缺第 7、8 步，其余成员证据完整", "保留局部复核节点。四个缺证组仍需核实。"),
    "independent": ("compute", "独立节点与另一个共享域并存", "partial", "all", "计算节点有旁证，另一个 TP 组传输变慢", "保留局部节点及共享组。节点名单不能覆盖全部影响。"),
    "reverse": ("compute", "资源方向与假设冲突", "partial", "none", "计算变慢，频率由 1500 升至 2100 MHz", "方向与降频假设相反。调查负载和其他资源，不升级为节点复核。"),
    "target": ("compute", "只有前两步有阶段证据", "partial", "none", "第 6、7 步阶段退化，第 8 步缺记录", "目标步必须有同阶段证据。不能沿用旧结论。"),
    "deadline": ("compute", "明细超过本次重试窗口", "partial", "none", "阶段明细在 7 秒后可读，最后一次查询在 6.5 秒", "本轮三次均未读到。检查日志晚到，不能按健康处理。"),
    "baseline": ("compute", "健康基线不足", "insufficient_baseline", "none", "缺一次健康更新耗时，仅四次有效", "没有足量同配置健康样本。未进入节点初筛。"),
    "unknown": ("compute", "作业慢但观测点无变化", "undetermined", "none", "保留慢步总耗时，观测到的进度、阶段和频率全部正常", "未观测区间可有多种解释。查更新、保存、依赖与计时边界，不能指定故障机。"),
}

METRICS = {"compute": "npu_clock_hertz", "host": "host_cpu_psi_ratio", "data": "storage_io_latency_seconds"}


def scenarios(mesh):
    if BASE.keys() != CASES.keys():
        raise ValueError("new injection requires a scope contract")
    for name, (status, selection, evidence, limit) in BASE.items():
        frame, key = inject(mesh, name, SEED)
        yield name, CASES[name], status, selection, evidence, limit, frame, key
    for name, (source, title, status, selection, evidence, limit) in EXTRA.items():
        frame, key = inject(mesh, source, SEED)
        rank = key["ranks"][0]
        if name in {"normal_op", "clock", "unmatched"}:
            group = next(g for g in mesh["tp"] if rank in g)
            frame["operations"] = [dict(members=group, ready_ms={str(r): 60 for r in group},
                group_id=f"tp-{group[0]}", sequence_id="8:1", transfer_ms=20, healthy_transfer_ms=20,
                same_operation_and_bytes=name != "unmatched", clock_error_ms=7 if name == "clock" else 1,
                clock_alignment_ref="lab-clock", healthy_arrival_skew_ms=12)]
        elif name == "mixed":
            frame["operations"][0]["transfer_ms"] = 50
        elif name == "incomplete":
            frame["operations"][0]["ready_ms"].popitem()
        elif name in {"only_late", "late_detail"}:
            frame["progress"][rank][5:] = [None]*3
            if name == "only_late":
                frame["phases"][rank] = [None]*3
        elif name == "other_gap":
            for r in range(896, 1024):
                frame["progress"][r][6:] = [None, None]
        elif name == "independent":
            frame["operations"] = inject(mesh, "shared", SEED)[0]["operations"]
        elif name == "reverse":
            frame["frequency"][rank] = 2100
        elif name == "target":
            frame["phases"][rank][-1] = None
        elif name == "deadline":
            frame["detail_delay_ms"] = 7000
        elif name == "baseline":
            frame["durations"][0] = None
        elif name == "unknown":
            healthy, _ = inject(mesh, "healthy", SEED)
            for metric in ("progress", "phases", "frequency"):
                frame[metric] = healthy[metric]
        else:
            raise ValueError(name)
        yield name, title, status, selection, evidence, limit, frame, key


def expectation(name, status, selection, key, mesh):
    supported = {
        "all": key["ranks"], "none": [],
    }[selection]
    uids = sorted({mesh["assets"][r][1] for r in supported})
    phase = name if name in ("host", "data") else "compute"
    checks = [status] * (3 if status in {"pending", "partial", "undetermined", "insufficient_baseline"} else 1)
    if name in ("late", "too_many"):
        checks = ["partial", "review"]
    waiting, ops = [], []
    if name in {"wait", "only_late", "cp_wait", "late_detail"}:
        axis = "tp" if name in {"wait", "only_late"} else "cp"
        rank = key["ranks"][0]
        waiting = sorted(set(next(g for g in mesh[axis] if rank in g)) - {rank})
        ops = ["late_arrival"]
    if name in {"shared", "independent"}:
        ops = ["communication_slow"]
    if name == "normal_op":
        ops = ["within_baseline"]
    if name in {"clock", "incomplete", "mixed", "unmatched"}:
        ops = ["insufficient_evidence"]
    return dict(status=status, selected=uids, attempts=checks, waiting=waiting, operations=ops,
                shared=["tp-780"] if name in ("shared", "independent") else [],
                common=["cp-14"] if name == "common" else [],
                unbound=key["ranks"] if name == "unbound" else [],
                support=[dict(rank=r, phase=phase, metric=METRICS[phase], wait_excluded=True, supporting_steps=[6, 7, 8])
                         for r in sorted(supported)])


def verify(name, frame, expected):
    r = run(frame, audit=True)
    scope = r["scope"]
    nodes = scope.get("nodes", [])
    coverage = scope.get("coverage", {})
    actual = {k: r[k] for k in ("status", "selected", "attempts", "waiting", "shared")}
    actual.update(operations=[op["status"] for op in r["operations"]],
                  common=[g["group_id"] for g in scope.get("common_shifts", [])],
                  unbound=scope.get("unresolved_ranks", []),
                  support=sorted((p for node in nodes if node["status"] == "review" for p in node["support"]),
                                 key=lambda p: p["rank"]))
    for k, value in expected.items():
        if actual[k] != value:
            raise AssertionError((name, len(frame["inventory"]), k, value, actual[k]))
    if scope and (scope["eviction_authorized"] is not False or scope["review_node_uids"] != r["selected"]):
        raise AssertionError((name, "unsafe or inconsistent delivery"))
    if max(r["pages"], default=0) > 8 or r["resources"] > 32 or r["details"] > 100:
        raise AssertionError((name, "query budget exceeded"))
    if name == "too_many" and (r["pages"] != [8, 1] or len(nodes) != 9 or coverage["detail_unqueried"]):
        raise AssertionError("nine-host contract changed")
    if name in {"late_detail", "only_late"} and (coverage["candidate_count"] or r["pages"] != [1, 1, 1]):
        raise AssertionError("late rank did not receive the sole detail slot")
    if name == "other_gap" and coverage["incomplete_group_count"] != 4:
        raise AssertionError("remote groups lost")
    if name == "reverse" and "conflicting_evidence" not in nodes[0]["reasons"]:
        raise AssertionError("contradiction lost")
    return dict(actual, comparable=r["comparable"], detail=coverage.get("detail_ranks", []),
                candidates=coverage.get("candidate_count"), pages=r["pages"],
                investigate=[node["node_uid"] for node in nodes if node["status"] == "investigate"])


def audit():
    mesh = cluster(1024)
    healthy, _ = inject(cluster(8192), "healthy", SEED)
    rows = []
    for name, title, status, selection, evidence, limit, frame, key in scenarios(mesh):
        expected = expectation(name, status, selection, key, mesh)
        small = verify(name, frame, expected)
        large = verify(name, expand(frame, healthy), expected)
        for field in small.keys() - {"comparable"}:
            if small[field] != large[field]:
                raise AssertionError((name, field, "changed with healthy expansion"))
        if small["comparable"] is not None and large["comparable"] != small["comparable"] + 7168:
            raise AssertionError((name, "unexpected coverage after expansion"))
        rows.append(dict(name=name, title=title, evidence=evidence, limit=limit, expected=expected,
                         small=small, large=large))
    return rows


def render(rows):
    payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    return (HERE / "lab/scope_audit.tpl").read_text().replace("__ROWS__", payload)


if __name__ == "__main__":
    rows = audit()
    (HERE / "docs/scope-audit.html").write_text(render(rows))
    print(f"{len(rows)} scope contracts passed at 1024 and 8192 ranks")
