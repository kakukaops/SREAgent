"""Rebuild the static scenario guide using local catalog checks and synthetic fleet calls only."""
import ast
import json
from collections import Counter
from html import escape
from pathlib import Path

from modules.cluster_inspection.lab import baseline_demo
from modules.cluster_inspection.lab.fleet_budget import fixture
from modules.cluster_inspection.src import baseline, batch, fleet, rules
from modules.cluster_inspection.src.inspection_catalog import catalog
from modules.cluster_inspection.tests import test_events, test_log_evidence, test_rule_pipeline

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/scenario-matrix.html"


def check(condition, case):
    if not condition:
        raise AssertionError(case)


def replay():
    """Pairs of inputs that should produce different conclusions even at equal query coverage."""
    def inspect(plan, fetch, trusted=True):
        details = []
        summary = fleet.inspect_fleet(plan, fetch=fetch, trusted_prom=trusted, emit=details.append)
        return summary, details

    def series(values):
        return inspect(test_rule_pipeline.case(list(values)), test_rule_pipeline.timeline(values))

    def rule_of(rows, name):
        return next(m["resources"][0]["rule"] for record in rows if record.get("source") == "prom"
                    for m in record["metrics"] if m["metric"] == name)

    values = {rules.CHIP: [0, 1], rules.NETWORK: [1, 1]}
    summary, detail = series(values)
    check(summary["signal_nodes"] == 1 and rule_of(detail, rules.CHIP)["evidence"]["last_value"] == 1, "A")
    yield "A", "同一 Die 健康 0 → 1", summary, "窗内信号保留，最近有效点为 1。"

    values = {rules.CHIP: [0, 1], rules.NETWORK: [0, 1]}
    summary, _ = series(values)
    check(summary["correlated_targets"] == 1 and summary["signal_nodes"] == 1, "B")
    yield "B", "两项健康同时报 0", summary, "一台主机，一项联合证据。"

    values[rules.NETWORK] = [1, 0]
    summary, _ = series(values)
    check(not summary["correlated_targets"] and summary["signal_nodes"] == 1, "C")
    yield "C", "两项健康先后报 0", summary, "一台主机，两个采样时点，未产生同时异常证据。"

    for tag, counts in [("D", [0, 5, 10, 20]), ("E", [0, 10, 5, 20])]:
        summary, detail = series({rules.ECC_DOUBLE: counts})
        rule = rule_of(detail, rules.ECC_DOUBLE)
        check(summary["coverage"] == "complete" and rule["status"] == ("signal" if tag == "D" else "unknown"), tag)
        yield tag, f"多比特 ECC {counts}", summary, (
            "可确认新增 20，仍需核实资产代次。" if tag == "D" else "首末和极值相同，但发生回退。增量未知。")

    summary, detail = series({rules.CFS: [0, 8], rules.PERIODS: [0, 10]})
    check(rule_of(detail, rules.CFS)["evidence"]["ratio"] == .8 and not summary["signal_nodes"], "F")
    yield "F", "限流周期增 8，总周期增 10", summary, "周期比 0.8，程序不按未经批准的阈值报障。"

    summary, detail = series({rules.READ_TIME: [0, 2], rules.READS: [4, 4]})
    check(rule_of(detail, rules.READ_TIME)["reason"] == "zero_denominator", "G")
    yield "G", "读耗时增 2 秒，完成数未变", summary, "无有效平均读时延。"

    for tag, opts in [("H", {}), ("I", {"counters": {}}), ("J", {"network": set()})]:
        plan = json.loads(test_events.PLAN.read_text())
        summary, _ = inspect(plan, test_events.backend(**opts))
        check((summary["shared_events"], summary["attachment_only_events"], summary["signal_nodes"]) ==
              {"H": (1, 0, 2), "I": (0, 1, 2), "J": (0, 0, 0)}[tag], tag)
        desc, result = {
            "H": ("两台网络异常，各自直连口有同窗入向丢弃", "共享证据 1 组，不证明交换机损坏。"),
            "I": ("同两台异常，端口计数均未增加", "只有共同接入信息。"),
            "J": ("只有交换端口丢弃新增", "保留端口增量，节点和共享事件均为 0。")
        }[tag]
        yield tag, desc, summary, result

    for tag, stage in [("K", "train"), ("L", "eval")]:
        plan = baseline_demo.plan_for_comparison()
        plan["baseline"]["members"][1]["cohort"]["stage"] = stage
        summary, _ = inspect(plan, baseline_demo.fetch)
        counts = summary["baseline"]["counts"]
        check(summary["coverage"] == "complete" and not summary["signal_nodes"]
              and counts.get("dual" if tag == "K" else "unknown") == 4, tag)
        yield tag, ("五台有效对照" if tag == "K" else "一台对照变为评估期，仅余四台"), summary, (
            "四项双基线偏移，只列一台候选。" if tag == "K" else "四项均未决，样本完整仍不足以比较。")

    def codes(*args):
        result = fixture(set())(*args)
        for row in result.get("data", {}).get("result", []):
            row["values"] = [[1767225600, "42"]]
        return result

    plan = test_log_evidence.plan()
    plan["groups"][0]["metrics"] = sorted(batch.CODE_FIELDS)
    summary, _ = inspect(plan, codes)
    check(summary["code_observations"]["count"] == 1 and not summary["signal_nodes"], "M")
    yield "M", "同 Die 同刻十个码槽都给数值 42", summary, "合成为一次代码观察，不进入节点信号。"

    plan = test_log_evidence.plan()
    first = test_log_evidence.row()
    second = dict(first, event_id="b"*64, origin_event_id=first["event_id"])
    ref = test_log_evidence.citation(first)
    plan["diagnostic_refs"] = [ref, dict(ref, tool="nightingale")]
    summary, _ = inspect(plan, test_log_evidence.engine([first, second]))
    check(summary["log_evidence"]["groups"] == 1 and summary["log_evidence"]["citations"] == 2, "N")
    yield "N", "两条转载记录与两份报告引用，另有健康 0", summary, "日志仅一个来源组。节点信号来自独立输入的健康读数。"

    summary, _ = inspect(test_log_evidence.plan(), test_log_evidence.engine([]), trusted=False)
    check(summary["signal_nodes"] == 1 and summary["coverage"] == "partial", "O")
    yield "O", "有有效健康 0，但后端完整性未核实", summary, "已有局部信号保留，不能声称查全。"


# One row per operator question. Outcome applies to the named fact only.
ROWS = []


def add(group, grade, title, needs, result, boundary, proof):
    ROWS.append((group, grade, title, needs, result, boundary, proof))


add("设备", "局部事实", "芯片健康异常后已恢复？", "同一 cluster_id、node_uid、vdie_id，health_status 有效 0。", "保留该节点和最近一次异常时点，另查最新有效值。", "后续 1 仅证明该时点健康。−1 无效，未验证新鲜度不能说当前已恢复。", "A rules.zero_then_healthy_preserves_signal")
add("设备", "局部事实", "芯片与网络同时异常？", "同一完整实体标签，两个健康值在相同时间戳均为 0。", "在芯片证据附 both_health_zero，按节点 UID 去重。", "同机另一张卡、仅同一查询窗或相差 1 ms 不能联合。两条单项事实仍可保留。", "B C rules.same_host_different_dies_do_not_join")
add("设备", "局部事实", "HBM 多比特错误新增？", "同一绑定期至少两点。生命周期 ECC 多比特计数单调且有正增量。", "报告增量与最近增长区间。增长终点遇同 Die 健康 0 时附联合证据。", "单点非零不算本窗新增。中间回退、精度不可靠或超出配置的最大采样间隔时未决。", "D E rules.joint_signal_uses_raw_order_and_matches_exact_observation")
add("设备", "局部事实", "HBM 单比特或 SIO 错包增加？", "分别核实单比特生命周期计数、SIO 接收或发送计数。", "按各自方向与设备标记错误增加。", "三类计数不可相加。不能从本端计数单独确定损坏部件或业务影响。", "rules.known_metrics_have_explicit_semantics rules.sampling_gap_requires_explicit_budget")
add("设备", "局部事实", "同机多卡同时出现异常？", "同节点同毫秒多个 Die 有信号。映射到多张实际卡须有各自有效的直连库存。", "multi_die_events 与 multi_card_events 分开统计。", "两颗 Die 可能在同一卡。缺拓扑只报多 Die，多时点不能称为同时异常。", "events.multiple_cards_and_independent_port_support events.unknown_mapping_and_stale_revision")
add("设备", "仅线索", "发生过设备故障码？", "按计划读取主码和 _1 至 _9。相同节点、Die、时间与码值去重。", "code_event 记录观测值与来源。不按错误码单独增加 signal_nodes。", "同刻节点事件不证明同一 Die。故障字典、激活和清除状态需独立核实。", "M log_evidence.code_suffixes_deduplicate_only_per_die_and_time")
add("设备", "仅线索", "低频或温度升高？", "明确登记 baseline。频率低或温度高持续越过本机和同类对照带。", "dual 按主机列候选，不将功耗、温度和频率当成多台异常。", "缺负载、固件、有效绑定或独立对照时未决。没有限频事件，不推断热降频。", "K L baseline.one_host_four_metrics_across_batches")
add("设备", "仅线索", "整组功率下降或仅相对同组偏低？", "同机健康历史、同窗同负载主机各自比较。", "history_only、peer_only 或 no_persistent_shift 分列。", "主机共同偏移不证明所有机器各自损坏。未出现双偏移也不排除共享原因。", "baseline.one_sided_and_nonpersistent")
add("设备", "尚未覆盖", "过热关机、掉卡、供电或液冷故障可自动确认吗？", "需实际 BMC SEL、发生与恢复动作、传感器、机型字典和有效硬件绑定。", "知识库可人工查证告警含义。现有查询保留部分状态与日志线索。", "不能由低频、无样本、设备码数值或策略文件反推出关机、液冷或掉卡结论。", "@fault-knowledge")
add("设备", "尚未覆盖", "HBM 可用容量不足或隔离页异常？", "需同一设备额定可见容量、实际分配、保留量、驱动支持与同窗读数。", "部分字段有原始读数摘要，尚无自动容量策略或页隔离归因。", "预分配会造成高占用。A3 DCMI 26.1 的单比特隔离页字段为预留，0 不证明健康。", "@baseline-research")

add("网络", "局部事实", "NPU 网络不可达或新增坏包？", "网络健康 0，或 RoCE 收坏包、发坏包、接收 FCS 累计增加，分别检查。", "确认设备信号与节点身份，保留方向和时间。", "报错设备不一定是故障源。缺链路映射时保留节点信号和 unmapped_network_marks。", "rules.known_metrics_have_explicit_semantics events.unknown_mapping_and_stale_revision")
add("网络", "共享证据", "多台主机存在直连 RoCE 共同异常？", "至少两台不同主机同刻网络信号，各自有效直连到同交换机的不同端口，均有同区间入向丢弃新增，查询完整且有间隔上限。", "domain_event.status=shared_evidence。按支持节点数和交换机计数，保留每个端口与节点证据引用。", "共同接入不证明共享故障。即使有共享证据，也不能判交换机损坏或由此确定上游根因。", "H events.domain_to_node_to_sample")
add("网络", "仅线索", "相同交换机但端口证据不齐？", "多机同刻信号与共同接入已核实，但缺计数、绑定失效、错端口、错窗或未核实查询完整性。", "仍有两机有效映射时只报 common_attachment。映射不足时不产生域，节点事实独立保留。", "同一主机两张卡不能替代不同主机。时间戳仅相近也不生成共同事件。", "I events.only_common_attachment events.one_host_cannot_form_domain events.different_counter_intervals_are_not_shared_support")
add("网络", "仅线索", "只有交换机入向丢弃增加？", "同一 switch_uid、port 的计数器有有效增量。", "批次资源中可读 delta。没有设备网络信号时不生成节点或共享事件。", "流量变化、策略丢弃、拥塞等均可能导致新增。不能下推故障节点。", "J rules.known_metrics_have_explicit_semantics")
add("网络", "仅线索", "PFC、ECN、CNP 或重传升高？", "核对同 Die、收发方向和单调计数，区分已读值与异常标准。", "可记录增量，未按流量归一化或应用现场阈值。", "流控机制本身可以正常工作。缺队列、实际路径、吞吐与同载对照时不认定拥塞源。", "rules.known_metrics_have_explicit_semantics @rule-engine")
add("网络", "仅线索", "交换机日志记录接口上下线？", "受支持格式的 VRP IF_STATE，端口、动作、时刻、来源与交换机身份匹配。", "保留结构化 up/down。相同时刻相反动作打冲突标记，日志仅作定位引用。", "含两个动作、模糊措辞或无法解析的时间不能确认状态。未确认物理路径不得归因到业务。", "log_evidence.multiple_opposite_actions_retained log_evidence.ambiguous_action_is_not_a_link_transition")
add("网络", "尚未覆盖", "弱光、光模块松脱或 FEC 退化可自动判断吗？", "实际接收与发射门限、同一光路两端及 Lane、部件和版本。", "部分交换端口光功率可读，知识库可查现象。完整光路规则未上线。", "负 dBm 合法。选中链路的合成 CRC 仅覆盖计划内端口，不能套用演示阈值。", "@inspection-catalog @baseline-research")
add("网络", "尚未覆盖", "HCCS 单链路、跨交换机路径故障？", "实际链路编号、动态字段、端口有效映射及当次业务路径。", "HCCS 收发总带宽可作可选基线对照。跨跳链路自动定位尚未实现。", "总带宽下降不能定位损坏链路。直连 RoCE 共享判据不适用于 HCCS、L1/L2 或多跳路径。", "@baseline @events")

add("主机与存储", "仅线索", "容器 CPU 被限流？", "同 node_uid、cgroup、逐点相同时间，限流周期增量除以调度周期增量。", "直接给出区间内限流周期比。", "缺分母、分母零、时间不齐或子区间限流次数超过总次数时未决。0.8 不能换算成计算时间损失 80%。", "F rules.period_ratio_without_alarm_threshold rules.ratio_guards")
add("主机与存储", "仅线索", "主机 CPU 争用？", "同一主机 CPU PSI 等待秒增量除以实际观测秒数。", "给出主机级压力占时。", "无法归到特定容器或租户，未按现场基线自动判高。", "rules.pressure_seconds_scaled_by_observed_time")
add("主机与存储", "仅线索", "本地块设备读变慢？", "同一主机和块设备的读时间与读完成次数逐点对齐。", "计算平均读秒数。完成增量为零时不输出平均值。", "不能用均值代表尾延迟。零完成可能空闲或阻塞。读数有回退不能相减。", "G rules.disk_seconds_per_completion rules.raw_rules_discriminate_identical_batch_summaries")
add("主机与存储", "尚未覆盖", "多节点受同一远端存储故障影响？", "须有挂载和服务端映射、服务实例身份、同一时段后端错误和客户端证据。", "仅客户端读指标或错误日志可供复查，暂无共享存储域联合判断。", "多台机器同时 I/O 慢不能视作多台主机自身异常。", "@rule-research @inspection-catalog")
add("主机与存储", "尚未覆盖", "主机内存压力、OOM、只读挂载、写堵塞？", "实际主机与挂载清单、写入意图、内核事件及受害 Pod、设备和时刻。", "对应候选指标未全部进入可读清单。部分容器退出状态可由作业工具另查。", "不能从无日志或程序退出断言 OOM。只读数据集可以是正常配置。", "@inspection-catalog @integration")

add("作业与日志", "局部事实", "指定容器是否已异常退出？", "作业名解析为 Job UID，直接 owner 关系匹配 Pod UID，检查当前容器终止状态与退出码。", "可报告失败容器及 Pod。提交专项任务前复验 Job UID。", "previous_termination 不自动代表当前终止。仅训练慢的运行中 Pod 不能借此调用 FaultDiag。", "clusterops.test_business_failure_and_healthy_pod_rejection")
add("作业与日志", "仅线索", "ClusterOps 报告能否锁定请求中的 Pod？", "异步任务回执、实际采集范围和证据时间。接口发 job、namespace、refresh。", "保留作业级结果、缓存标记和不完整节点。requested_pod_attribution 仍为 unverified。", "同名作业重建、重试和缓存均可能改变范围。即使 completed 也不能自动证明请求的历史 Pod 被采集。", "clusterops.async_clusterops_partial_and_unverified_pod @log-correlation-research")
add("作业与日志", "仅线索", "CANN、HCCL 或 VRP 记录是否与目标事件有关？", "受控结构化日志、同主机或交换机、事件时刻与允许时钟误差。更细对象需精确同刻、有效实物映射和相同库存版本。", "回查 log_context 与 log_event。相差在误差界内只保留父级时间相容线索。", "同一时间或错误数字都不足以说明根因。HCCL INFO 和 userRank 无法独立证明设备故障。", "log_evidence.micros_and_unknown_error_bound log_evidence.same_number_different_semantics")
add("作业与日志", "局部事实", "两个告警与两个报告是否重复引用？", "同一来源标识、对象、微秒时间、属性一致。登记引用须唯一指向原始记录，作业、尝试、版本均匹配。", "可核实同源记录和引用关系，独立保留原始证据组数。", "不同工具转述不重复计票。冲突的来源标识或报告轮次不符时拒绝附加引用。", "N log_evidence.same_origin_and_explicit_citations log_evidence.unverified_report_does_not_attach")
add("作业与日志", "未决降级", "当前 RankTable 能否补历史失败 Pod 的所在卡？", "当前 ConfigMap、运行 Pod 和宿主 IP 唯一匹配，另需事故时有效分配才可核实历史。", "当前仅给运行主机的候选设备与 HCCL Rank。", "旧 Pod 已退出、仅 IP 相同或间接 owner 链不够。缺历史快照保持未决。", "clusterops.mindcluster_context_keeps_current_ranktable_out_of_failed_pod")
add("作业与日志", "尚未覆盖", "训练变慢究竟由哪台机器引起？", "还需实际更新、同载基线、事故分配及依赖。这里只能给出巡检现象和相关对象。", "提供任务身份、时间窗与证据引用给独立灰色故障模块。", "不把设备信号主机、共享域成员或偏移候选直接称为训练异常源。无调度和驱逐动作。", "@requirements @design")

add("数据质量", "未决降级", "设备无指标是健康还是漏采？", "已知适用库存、采样计划和后端完整性。", "只有应采且完整查询无有效样本才标 missing。计划外对象单列，未知完整性为 unknown。", "状态码为零仍是有值。稀疏错误码无序列是 no_event_series。不能把所有端口都当作计划内。", "coverage_check.absence_depends_on_backend_status batch.recovered_signal_and_sparse_code")
add("数据质量", "未决降级", "部分查询失败，已有信号还保留吗？", "各批时间、请求预算、错误与成功证据分别核对。", "信号可与 partial 并存。返回 failed、not_queried、unknown 或 truncated 和相应的范围。", "已取得证据不能抹掉。任务 completed 不代表全部数据成功，缺口不能补零。", "O fleet.query_caps_and_previous_signal_survive fleet.loopback_preserves_results_and_avoids_duplicate_es_requests")
add("数据质量", "未决降级", "已取到全部样本即可判定吗？", "逐项查看 coverage、rule_status、baseline.issues、omitted_marks 与日志缺口。", "计数器回退或参考主机不足时可同时出现 complete 与 unknown。", "无信号也可能因为规则不支持、历史不齐或样本不合格。", "E L baseline.reference_mismatch_and_self_exclusion")
add("数据质量", "未决降级", "所有设备只用了一个槽号，能直接跨主机合并吗？", "按计划规定 vdie_id 在主机或全集群是否唯一，逐条校验后端返回的完整标签。", "声明集群唯一但绑定冲突时拒绝计划。返回对象不符时排除该批。", "复用槽号不代表同一实体。核实时看实际请求数和配额。", "rule_pipeline.unique_identity_conflict_fails_before_access rule_pipeline.mismatched_backend_binding_cannot_signal")
add("数据质量", "未决降级", "摘要中的节点与事件是否完整？", "看 omitted_nodes、omitted_marks、code_observations.omitted 和目标批次引用，按权限逐条回查。", "每序列最多保留最近 64 个事件标记，摘要例子再受字节预算限制。", "只看示例会漏掉其他主机。超出原始标记保留上限的早期关联可能无法重建。", "events.cap_is_visible fleet.8192_keeps_detail_outside_model_context")
add("数据质量", "尚未覆盖", "计划未登记的设备是否正常？", "将有效库存与本次授权计划独立比对，核实数据源覆盖、采样策略和维护计划。", "当前只对显式库存负责，没有自动发现授权范围外的设备。", "全批 complete 不证明真实集群已全覆盖。不得越权扩大查询。", "@fleet service.scope_and_request_validation")

def entry(token):
    if len(token) == 1:
        return f'<a href="#replay-{token}">对照 {token}</a>'
    if token.startswith("@"):
        slug = token[1:]
        if not (OUTPUT.parent / f"{slug}.html").is_file():
            raise ValueError(slug)
        return f'<a href="{slug}.html">{slug}</a>'
    file, name = token.split(".")
    if not name.startswith("test_"):
        name = "test_" + name
    path = ROOT / "tests" / ("test_" + file + ".py")
    module = ast.parse(path.read_text())
    function = next(f for f in ast.walk(module) if isinstance(f, ast.FunctionDef) and f.name == name)
    return f'<a href="../tests/{path.name}#L{function.lineno}"><code>{path.stem} · {name[5:]}</code></a>'

HEAD = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>第一模块 · 典型故障场景与证据矩阵</title>
<style>
body{font:16px/1.68 system-ui,sans-serif;color:#17374a;background:#f3f7fa;margin:auto;max-width:1420px;padding:3vw}
header{background:#123650;color:white;padding:18px 26px;border-radius:16px}header b{color:#a4eed8}
h1,h2{line-height:1.3}h1{font-size:clamp(25px,4vw,38px)}h2{margin-top:1.65em}
nav a{display:inline-block;margin:0 14px 12px 0}a{color:#075a77}
section{background:white;border:1px solid #d7e4eb;margin:12px 0;border-radius:12px;overflow:auto}
table{border-collapse:collapse;min-width:940px;width:100%;table-layout:fixed}th,td{vertical-align:top;text-align:left;padding:12px;border-bottom:1px solid #e1eaf0;overflow-wrap:anywhere}
th{background:#d7e8ed}tr:nth-child(even){background:#f7fafb}tr:target{background:#fff0ce}
td b{color:#094e69}strong{color:#096353}aside{background:#fff0cf;border-radius:12px;padding:14px}
form{position:sticky;top:0;padding:8px 0;background:#f3f7fa}
input,select,button{max-width:100%;padding:9px;margin:2px;border:1px solid #98b3c3;border-radius:6px;font-size:15px}
input{width:min(90%,300px)}button{background:white;color:#13435b;cursor:pointer}
[data-level="局部事实"] td:first-child{background:#ddf4e9}[data-level="共享证据"] td:first-child{background:#dbeaf9}
[data-level="未决降级"] td:first-child{background:#fff1d5}[data-level="尚未覆盖"] td:first-child{background:#f4e8ed}
code{font:13px/1.5 monospace;overflow-wrap:anywhere}pre{overflow:auto;padding:14px;background:#e2edf5;border-radius:10px}
li{margin:.6em 0}small{color:#425d75}td:last-child a{display:block;margin:.25em 0}
.flow{display:grid;grid-template-columns:repeat(auto-fit,minmax(205px,1fr));gap:12px;padding:12px}.flow div{background:#ecf4f7;padding:15px;border-radius:7px}
@media print{form,nav{display:none}body{font-size:11px}code{font-size:10px}tr{break-inside:avoid}table{min-width:0}section{overflow:visible}tr[hidden]{display:table-row}}
</style>
<nav><a href="index.html">巡检首页</a><a href="#matrix">35 个场景</a><a href="#replay">15 组对照</a><a href="#limits">现场缺口</a><a href="#verify">复验</a></nav>
<header>夜莺 v9.4.0　/　集群智能巡检　/　2026-12-26
<h1>出现训练慢告警，现有巡检能确认什么？</h1>
<p>当前最强的节点级输出是某一主机在观测窗内出现过可核实的设备状态或错误增量。<b>当前健康、历史异常、性能偏移和作业受影响是四个不同问题。</b>直接证据在哪一层成立，就报告到哪一层。所有运行示例均使用合成输入，没有连接客户设备或生产服务。</p>
<p>@@COUNTS@@</p></header>
<p>以上数量按本页的 SRE 问题计数。一个设备可命中多个问题，不能相加当作故障总数、覆盖比例、准确率或生产通过率。</p>
<h2>同一告警的四条证据线</h2>
<section class="flow">
<div><b>先核实查到什么</b><p>查看 task 状态、计划版本、实际窗口、coverage、查询状态及未查范围。检查是否为 synthetic。</p></div>
<div><b>核实对象与信号</b><p>看 signal_nodes 和 rule_status，从节点引用查原始信号或采样点。节点按 UID 去重，不能把目标指标对数当作机器数。</p></div>
<div><b>再查共同变化</b><p>查看 shared_events、attachment_only_events 和 baseline。共同接入、同类偏移和同一故障来源分别表达。</p></div>
<div><b>最后核实来源</b><p>核对 code_observations 与 log_evidence，沿日志与专项报告引用回查。缺业务身份时标记任务影响未知。</p></div>
</section>
<aside>一个反例：两台主机同刻网络健康均为 0。各自直连端口同时有合格丢弃增量时，程序还会给出共享域证据。撤去丢弃增量后仍有两台信号主机，但只能确认共同接入。若仅有丢弃增量而无主机信号，则两种主机结论都不能成立。见 <a href="#replay-H">对照 H–J</a>。</aside>
<h2 id="matrix">场景与证据矩阵</h2>
<p>局部事实表示现有代码直接观察到对应对象状态、变化或引用关系。共享证据表示多条独立端口观察满足同一域的条件。仅线索表示已有值、记录或候选，仍需核对。未决降级表示必要条件缺失。尚未覆盖表示当前没有对应的自动判定。检索不会查询在线系统。</p>
<form onsubmit="return false"><input id="q" type="search" aria-label="搜索场景" placeholder="例如 错包、限流、弱光、未决"><select id="area" aria-label="范围"><option value="">全部范围</option>@@AREAS@@</select><select id="level" aria-label="结论"><option value="">全部结论</option>@@LEVELS@@</select><button type="button" id="reset">全部显示</button> <strong id="count">35 个场景</strong></form>
<section><table><thead><tr><th style="width:19%">问题与结论等级</th><th>必要输入</th><th>当前能报告</th><th>反例、降级与缺口</th><th style="width:16%">复验或依据</th></tr></thead><tbody id="items">@@ROWS@@</tbody></table></section>
<p>复验列给出本页对照编号、现有测试文件和用例名，或设计资料。未实现的功能不以文档代替运行验证。测试链接中的行号对应本轮源码，仓库重构后请以用例名为准。</p>
<h2 id="replay">15 组单条件或组合变化的复验</h2>
<p>通过现有 <a href="../src/fleet.py">inspect_fleet</a> 入口，在内存中注入模拟 Prometheus 与 ES 响应。使用已知完整的模拟后端，只有 O 故意不声明完整性。下表由实际返回值生成。coverage 是该计划中查询和样本的覆盖，signal_nodes 是出现局部设备信号的主机计数。数字 0 并不等于没有故障。</p>
<section><table><thead><tr><th style="width:9%">编号</th><th>输入</th><th style="width:14%">coverage</th><th style="width:14%">signal_nodes</th><th>验证结论</th></tr></thead><tbody>@@RESULTS@@</tbody></table></section>
<h2>核对条件的实现边界</h2>
<ul>
<li><a href="../src/rules.py">原始点判定</a> 需要完整标签与同一有效期。累计项检查原始点顺序、回退和配置的最大间隔。信号计数包含两项健康与七项选定错误增长。协同条件只附加于主信号，不重复计票。健康值 0 是时点，计数新增只能定位到相邻观测的开闭区间。</li>
<li><a href="../src/events.py">直连共享域</a> 只接收网络健康异常、RoCE 坏包与接收 FCS 信号。时间按精确毫秒对齐。每个参与主机的端口必须匹配直连有效快照，有明确 max_gap_ms、完整查询与同一增长区间。多机只提供接入方向的联合线索。只看到多个 Die 或网络事件同时增加，不能推定共享根因。</li>
<li><a href="../src/baseline.py">双基线</a> 仅在计划明确登记时运行。频率、功率、四种利用率及 HCCS 收发带宽查低位，芯片温度、HBM 温度和带宽利用率查高位。要求同型号、固件、角色、阶段、负载、策略，至少 20 个非重叠健康窗和排除本机后的 5 台参考主机。末三点按指定时间格对齐，持续严格越过本机历史带和横向对照带才生成候选。第三方须核实 active 与 healthy 标记真实有效。</li>
<li><a href="../src/log_evidence.py">日志归并</a> 与<a href="../src/batch.py">范围检查</a> 分开。已知错误码的数值相同不足以跨体系合并。原始事件 ID、资产、微秒时间、动作和来源均须匹配。报告引用还要有登记的作业、命名空间、尝试、库存修订与唯一原件。时间相容只形成回查入口。知识库不自动给出严重度。</li>
<li><a href="../src/service.py">授权取证</a> 要求原任务所有者、同一命名空间、计划版本与授权。查看状态后再查摘要，按 ref、position 和需要的对象读取证据。若任务失败、版本已变化或权限不足，不得用其他任务的结果补齐。第一模块不要求新增训练 Trace，不提供驱逐决策。</li>
</ul>
<h2 id="limits">生产重开条件</h2>
<section><table><tr><th>对应问题</th><th>缺少什么</th><th>下一份有效证据</th></tr>
<tr><td>有清单，但不知道是否查全</td><td>真实库存、计划内外口径、字段能力和查询截断证明</td><td>同一受控批次的库存、原始响应与实际命中对照，保留错窗、停采和截断样本。</td></tr>
<tr><td>节点或共享域是否可信</td><td>事故时 UID、Die 到物理卡和端口的有效期，网络时钟和路径</td><td>用同一主机换卡、不同网络平面和真实端口增量对照。只有共同接入时停止。</td></tr>
<tr><td>性能偏移能否指向具体部件</td><td>校准负载与基线、设备规格、同实体原始日志和组件版本</td><td>对照已登记配置变更、异常原始事件和健康时间窗。没有独立硬件证据时保留候选。</td></tr>
<tr><td>是否影响当前作业</td><td>失败轮次、实际部署与更新事件、工作负载变化和共享服务关系</td><td>先按失败 Pod 和作业身份核对专项结果。仍在推进且原因不明时只交接身份和证据引用。</td></tr></table></section>
<h2 id="verify">复验和维护</h2>
<p>运行下列第一条命令会验证场景中的测试名称及 15 组合成对照并重建本页。第二条执行本模块测试，少量集成测试使用本地回环 HTTP 服务。生成器不连接生产。当前独立复测记录为 90 项测试、142 个子测试通过，测试数不代表生产能力。</p>
<pre>python3 -B -m modules.cluster_inspection.lab.scenario_matrix
python3 -B -m pytest -q -p no:cacheprovider modules/cluster_inspection/tests/
python3 -B -m pytest -q modules/cluster_inspection/tests/test_events.py -k only_common_attachment</pre>
<p><a href="../lab/scenario_matrix.py">复验生成器</a> · <a href="inspection-catalog.html">字段与采集范围</a> · <a href="fault-knowledge.html">故障知识库</a> · <a href="research-status.html">进展表</a></p>
<script>
const el=id=>document.getElementById(id), rows=[...document.querySelectorAll('#items tr')];
function update(){
 const q=el('q').value.toLowerCase().trim();let n=0;
 for(const row of rows){
  row.hidden=!!((el('area').value&&row.dataset.area!==el('area').value)||(el('level').value&&row.dataset.level!==el('level').value)||!row.textContent.toLowerCase().includes(q));
  if(!row.hidden)n++}
 el('count').textContent=n+' 个场景';
}
for(const id of ['q','level','area'])el(id).addEventListener('input',update);
el('reset').onclick=()=>{for(const id of ['q','area','level'])el(id).value='';update()};
</script></html>"""


def render():
    rows, experiments = [], []
    counts = Counter(row[1] for row in ROWS)
    for index, (group, grade, title, needs, result, boundary, proof) in enumerate(ROWS, 1):
        evidence = "".join(entry(token) for token in proof.split())
        rows.append(f'<tr data-level="{grade}" data-area="{group}"><td><b>{index:02} · {group} / {grade}</b>'
                    f'<br>{escape(title)}</td><td>{escape(needs)}</td><td>{escape(result)}</td>'
                    f'<td>{escape(boundary)}</td><td>{evidence}</td></tr>')
    for tag, desc, report, result in replay():
        experiments.append(f'<tr id="replay-{tag}"><td>{tag}</td><td>{escape(desc)}</td>'
                           f'<td>{report["coverage"]}</td><td>{report["signal_nodes"]}</td><td>{result}</td></tr>')
    check(len(rows) == 35 and len(experiments) == 15, "refresh scenario counts")

    def options(names):
        return "".join(f"<option>{v}</option>" for v in names)

    return (HEAD.replace("@@COUNTS@@", "　·　".join(f"{k} {v}" for k, v in counts.items()))
            .replace("@@AREAS@@", options(dict.fromkeys(row[0] for row in ROWS)))
            .replace("@@LEVELS@@", options(counts)).replace("@@ROWS@@", "\n".join(rows))
            .replace("@@RESULTS@@", "\n".join(experiments)))


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
