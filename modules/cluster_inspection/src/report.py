"""Render the same self-contained SRE report from a completed JSONL run or authorized job."""
import argparse
import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from . import events, inventory, joint, policy
from .workload import Allocation
from .rules import HEALTH

SCOPE = ("inspection_id", "cluster_id", "source", "start_ms", "end_ms")
STATUS = {"normal_samples": "样本正常", "no_rule": "无单项规则", "observed": "有值", "unknown": "未决", "missing": "缺测", "not_queried": "未查询",
          "failed": "失败", "truncated": "截断", "complete": "完整", "no_event_series": "无事件序列",
          "dual": "双侧偏移", "peer_only": "仅同类偏移", "history_only": "仅历史偏移",
          "no_persistent_shift": "未持续偏移", "signal": "信号"}


def utc(ms):
    if ms is None:
        return "—"
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def labels(row):
    return " / ".join(f"{k}={v}" for k, v in row.items() if k != "cluster_id")


def counts(values):
    return " · ".join(f"{STATUS.get(k,k)} {n:,}" for k, n in sorted(values.items()) if n) or "—"


def distinct(values):
    return "、".join(sorted(set(values)))


class Report:
    def __init__(self):
        self.batches = Counter()
        self.pairs = Counter()
        self.kinds = Counter()
        self.refs = set()
        self.dependencies = set()
        self.signals = defaultdict(list)
        self.rows = defaultdict(list)
        self.coverage_gap = False
        self.remaining = None
        self.allocation = None
        self.checks = None
        self.knowledge = {}
        self.signal_sources = {}
        self.mark_sources = {}
        self.outcomes = Counter()
        self.unresolved = 0
        self.subjects = set()

    def gap(self, ref, what, status, reason, targets):
        self.rows["gap"].append((ref, what, STATUS.get(status, status), reason or "—", distinct(targets)))

    def read_batch(self, row):
        ref, source = row["ref"], row["source"]
        self.batches[source] += 1
        if source == "es":
            logs = row["logs"]
            if logs["query_status"] != "complete":
                self.coverage_gap = True
                self.gap(ref, "设备日志", logs["query_status"], logs["reason"], map(labels, row["targets"]))
            self.rows["queries"].append((ref, "ES", "设备日志", logs["query_status"],
                                         f'{len(logs["events"])} 条可回查', logs["reason"]))
            return
        if source != "prom":
            raise ValueError("invalid batch source")
        for metric in row["metrics"]:
            name = metric["metric"]
            grouped = defaultdict(list)
            latest = {}
            actual = Counter()
            for item in metric["resources"]:
                key, state = item["labels"], item["status"]
                if key["cluster_id"] != self.scope["cluster_id"]:
                    raise ValueError("inconsistent resource scope")
                actual[state] += 1
                screen = item.get("review", {})
                if screen.get("status") == "candidate":
                    self.rows["catalog_checks"].append((ref,labels(key),name,screen["reason"],screen["value"],
                        screen.get("reference_limit","—"),utc(screen["start_ms"]),utc(screen["end_ms"])))
                elif screen.get("status") == "unknown" and item.get("rule",{}).get("status") != "unknown":
                    grouped["unknown",screen["reason"]].append(labels(key))
                    self.unresolved += 1
                if "faultdiag" in item:
                    fd = item["faultdiag"]
                    if fd["status"] == "unknown":
                        self.unresolved += 1
                        self.gap(ref, name, "降频复核未决", fd["reason"], [labels(key)])
                    if fd["status"] == "candidate":
                        self.rows["vendor"].append((ref, labels(key), fd["rule"], fd["profile"], fd["source_ref"],
                            "现场额定" if fd["reference"] == "rated" else "工具回退值", fd["limit_mhz"],
                            fd["min_mhz"], fd["peak_c"], fd["points"], utc(fd["start_ms"]), utc(fd["end_ms"]),
                            "低频伴高温" if fd["reason"] == "fd_low_frequency_hot" else "持续低频"))
                if self.checks:
                    self.checks.add(ref, metric, item)
                if self.checks and name in self.checks.spec.get("thresholds", {}):
                    verdict = item["threshold"]
                    if any(verdict[k] != v for k, v in self.checks.spec["thresholds"][name].items()):
                        raise ValueError("threshold configuration mismatch")
                    if verdict["status"] == "unknown":
                        self.gap(ref, name, "判据未决", verdict["reason"], [labels(key)])
                    if verdict["status"] == "candidate":
                        disk = self.checks.disks.get((key.get("node_uid"), key.get("device")))
                        self.rows["thresholds"].append((ref, labels(key), name, verdict["op"], verdict["limit"],
                            verdict["consecutive"], verdict["value"], utc(verdict["first_ms"]), utc(verdict["last_ms"]),
                            disk["backend"] if disk else "—", disk["source_ref"] if disk else "—"))
                if self.remaining is not None:
                    inventory.remove_planned(self.remaining, key, [name])
                    self.outcomes[inventory.outcome(metric, item)] += 1
                if state not in ("observed", "no_event_series"):
                    grouped[state, metric["reason"]].append(labels(key))
                rule = item.get("rule", {})
                if rule.get("status") == "unknown":
                    self.unresolved += 1
                    grouped["unknown", rule["reason"]].append(labels(key))
                if "vdie_id" in key:
                    latest[key["node_uid"], key["vdie_id"]] = item
            if dict(actual) != metric["counts"] or sum(actual.values()) != metric["expected"]:
                raise ValueError("inconsistent metric coverage")
            if (metric["query_status"] != "complete" or not metric["complete"]
                    or actual["observed"] != metric["expected"]):
                self.coverage_gap = True
            self.pairs.update(actual)
            for (status, reason), targets in grouped.items():
                self.gap(ref, name, status, reason, targets)
            if metric["query_status"] != "complete" and not grouped:
                self.gap(ref, name, metric["query_status"], metric["reason"],
                         (labels(r["labels"]) for r in metric["resources"]))
            for signal in metric["signals"]:
                key = signal["labels"]
                uid, die = key["node_uid"], key["vdie_id"]
                if key["cluster_id"] != self.scope["cluster_id"] or signal["metric"] != name:
                    raise ValueError("inconsistent signal scope")
                sample = latest[uid, die]
                t = signal["timestamp_ms"]
                if self.allocation:
                    self.signal_sources[ref, uid, die, name] = t, metric["query_status"]
                info = signal["evidence"]
                if name in HEALTH:
                    fact = "健康值 0"
                    after = f'{sample["last_value"]:g} @ {utc(sample["last_sample_ms"])}'
                else:
                    fact = f'新增 {info["interval_delta"]:g}，区间起点不含 {utc(info["interval_start_ms"])}'
                    after = "累计量，不能推断当前状态"
                linked = distinct(c["reason"] for c in info.get("correlations", []))
                self.signals[uid].append((uid, die, name, utc(t), fact, after, linked or "—", ref))
            self.rows["queries"].append((ref, "Prometheus", name, metric["query_status"],
                                         counts(actual), metric["reason"]))

    def add(self, row):
        kind = row["kind"]
        if kind == "node":  # CLI-only redundant projection of the same batch signals
            return
        ref = row["ref"]
        if ref in self.refs:
            raise ValueError("duplicate record reference")
        self.refs.add(ref)
        self.kinds[kind] += 1
        if kind == "batch":
            self.read_batch(row)
            return
        data = row["evidence"]
        log_ref = (row.get("log_lookup") or {}).get("ref", "—")
        if log_ref != "—":
            self.dependencies.add(log_ref)
        for item in data:
            for key in ("ref", "batch_ref", "event_ref", "port_ref"):
                if item.get(key):
                    self.dependencies.add(item[key])
        if kind == "node_event":
            if self.allocation:
                for position, mark in enumerate(data):
                    self.read_allocation(row, position, mark)
            self.rows["events"].append((ref, row["node_uid"], utc(row["timestamp_ms"]), row["die_count"],
                                        row["mapped_card_count"], distinct(r["ref"] for r in data), log_ref))
        elif kind == "domain_event":
            state = "共享域证据" if row["status"] == "shared_evidence" else "仅共同接入"
            for item in data:
                self.rows["domains"].append((ref, row["switch_uid"], utc(row["timestamp_ms"]), state,
                    item["node_uid"], item["port"], item.get("discard_delta", "—"),
                    "是" if item["supports_domain"] else "否", item["event_ref"], item.get("port_ref", "—"), log_ref))
        elif kind == "baseline":
            item = data[0]
            labels = item.get("labels",item)
            if row["status"] == "dual" and "node_uid" in labels:
                self.subjects.add(labels["node_uid"])
            if row["status"] != "no_persistent_shift":
                detail = ", ".join(f"{k}={v}" for k,v in item.get("labels",{}).items()
                                   if k not in ("node_uid","cluster_id"))
                self.rows["baseline"].append((ref, labels.get("node_uid","—"), detail or item.get("vdie_id","—"), item["metric"],
                    STATUS[row["status"]], item.get("reason", "偏低" if item["direction"] == "low" else "偏高"),
                    item["history_count"], item["peer_hosts"], item["batch_ref"]))
        elif kind == "code_event":
            self.rows["codes"].append((ref, row["node_uid"], row["vdie_id"], utc(row["timestamp_ms"]),
                                       row["code_family"], row["code"], distinct(r["ref"] for r in data)))
        elif kind == "log_context":
            self.rows["context"].append((ref, row.get("node_uid") or row["switch_uid"], utc(row["timestamp_ms"]),
                                         distinct(r["ref"] for r in data), distinct(r["relation"] for r in data)))
        elif kind == "log_event":
            first = data[0]
            flags = [k for k in ("origin_conflict", "action_conflict") if row.get(k)]
            if first.get("multiple_codes"):
                flags.append("多码" if first.get("codes") else "仅首码")
            if first.get("codes_truncated"):
                flags.append("错误码已截断")
            for family, code in policy.codes(first):
                version = first.get("product_version")
                check = self.knowledge.get((family, code, version))
                if check or first.get("codes"):
                    self.rows["knowledge"].append((ref, family, code, version or "—", check or "未匹配版本化知识"))
            self.rows["logs"].append((ref, row.get("node_uid") or row["switch_uid"], first["timestamp"],
                first.get("code_family", "未分类"), first.get("code", "—"), first.get("action", "—"),
                distinct(flags) or "—", distinct(r["ref"] for r in data if "ref" in r),
                distinct(r["tool"] + "/" + r["report_id"] for r in data if "tool" in r) or "—"))
        else:
            raise ValueError("unrecognized inspection record")

    def read_allocation(self, event, position, mark):
        labels = mark["labels"]
        t, start = mark["timestamp_ms"], mark["interval_start_ms"]
        if (labels["cluster_id"] != self.scope["cluster_id"] or labels["node_uid"] != event["node_uid"]
                or t != event["timestamp_ms"] or not self.scope["start_ms"] <= t <= self.scope["end_ms"]
                or (start is not None and not self.scope["start_ms"] <= start < t)):
            raise ValueError("invalid workload evidence scope")
        key = mark["ref"], labels["node_uid"], labels["vdie_id"], mark["metric"]
        previous = self.mark_sources.get(key)
        if previous and previous[1] != mark["query_status"]:
            raise ValueError("inconsistent query status in device observations")
        self.mark_sources[key] = max(t, previous[0] if previous else t), mark["query_status"]
        match = self.allocation.record(event["ref"], position, mark)
        if mark.get("allocation") != match:
            raise ValueError("workload evidence disagrees with history")
        status = {"member": "分配设备", "other_device": "非本次分配", "missing_rank": "成员不全",
                  "cross_segment": "跨分段", "history_gap": "历史断档", "card_conflict": "物理卡冲突",
                  "unverified_query": "查询未核实"}
        self.rows["allocation"].append((event["ref"], utc(t), labels["node_uid"], labels["vdie_id"],
            mark["metric"], status[match["status"]], match.get("rank", "—"), match.get("pod_uid", "—"),
            match.get("physical_npu", "—"), match.get("source_ref", "—"), match.get("switch_uid", "—"),
            match.get("port", "—"), match.get("link_ref", "—")))

    def finish(self, summary):
        if summary.get("policy") != (self.checks.summary() if self.checks else None):
            raise ValueError("policy summary mismatch")
        if self.checks:
            for (backend, start, end), nodes in self.checks.shared.items():
                if len(nodes) >= 2:
                    self.rows["storage"].append((backend, utc(start), utc(end), len(nodes), distinct(nodes)))
        if self.mark_sources != self.signal_sources:
            raise ValueError("workload marks disagree with batch signal references")
        if summary.get("workload") != (self.allocation.summary() if self.allocation else None):
            raise ValueError("workload summary disagrees with evidence")
        if (any(self.scope[k] != summary[k] for k in SCOPE)
                or self.mapping_revision != summary.get("mapping_revision")):
            raise ValueError("inspection identity or time changed")
        if self.remaining is not None:
            unplanned = 0
            for key, names in self.remaining.items():
                for name in sorted(names):
                    self.gap("inventory", name, "未接入" if inventory.disconnected(name) else "计划外",
                             "not_connected" if inventory.disconnected(name) else "unplanned", [labels(dict(key))])
                    unplanned += 1
            audit = summary["inventory"]
            if (audit["revision"] != self.inventory_revision or audit.get("unplanned", 0) != unplanned
                    or audit["planned_pairs"] != sum(self.pairs.values())
                    or audit["expected_pairs"] != unplanned + sum(self.pairs.values())
                    or self.outcomes != Counter(summary["sample_outcomes"])):
                raise ValueError("inventory totals or outcome mismatch")
            self.coverage_gap |= bool(unplanned)
        elif "inventory" in summary:
            raise ValueError("inventory snapshot missing")
        if (summary["source"] not in ("synthetic", "customer_observed")
                or (summary["coverage"] == "complete" and (self.coverage_gap or summary.get("issues")))
                or summary["coverage"] not in ("complete", "partial")
                or self.batches != Counter(summary["batches"])
                or self.pairs != Counter(summary["target_metric_pairs"])
                or len(self.signals) != summary["signal_nodes"]
                or self.dependencies - self.refs
                or self.kinds["node_event"] != summary["node_events"]
                or self.kinds["domain_event"] != summary["shared_events"] + summary["attachment_only_events"]
                or self.kinds["log_event"] != summary.get("log_evidence", {}).get("groups", 0)
                or self.kinds["code_event"] != summary.get("code_observations", {}).get("count", 0)
                or self.kinds["baseline"] != sum(summary.get("baseline", {}).get("counts", {}).values())):
            raise ValueError("incomplete or inconsistent inspection report")
        for uid, rows in sorted(self.signals.items()):
            self.rows["signals"].extend(sorted(rows))
        return self


def collect(records):
    records = iter(records)
    first = next(records, None)
    if not first or first.get("kind") != "plan":
        raise ValueError("expected fleet JSONL starting with plan")
    report = Report()
    report.scope = {k: first[k] for k in SCOPE}
    if "policy" in first:
        report.checks = policy.Index(first["policy"])
        report.knowledge = {policy.code_key(v): v["check"] for v in first["policy"].get("knowledge", [])}
    report.mapping_revision = first.get("mapping_revision")
    if "snapshot" in first:
        report.remaining = inventory.expected(first["snapshot"], first)
        report.inventory_revision = first["snapshot"]["revision"]
    if "workload" in first:
        devices = {tuple(sorted((*key, ("cluster_id", first["cluster_id"])))) for key in report.remaining or ()}
        report.allocation = Allocation(first, first.get("namespace"), first.get("snapshot"), first["workload"],
                                       events.bindings(first, devices))
        for start, end in report.allocation.gaps:
            report.gap("history", "作业成员", "历史断档", "history_gap", [utc(start), utc(end)])
        for segment in first["workload"]["segments"]:
            for m in segment["members"]:
                report.rows["members"].append((utc(segment["start_ms"]), utc(segment["end_ms"]), m["rank"],
                    m["pod_uid"], m["node_uid"], m["physical_npu"], " / ".join([m["vdie_id"], *m.get("die_ids", [])]), segment["source_ref"]))
            missing = first["workload"]["world_size"] - len(segment["members"])
            if missing:
                report.gap(segment["source_ref"], "作业成员", "成员不全", f"缺 {missing} 个 Rank",
                           [utc(segment["start_ms"]), utc(segment["end_ms"])])
    for row in records:
        if row["kind"] == "summary":
            if next(records, None) is not None:
                raise ValueError("trailing data after summary")
            report.summary = row
            return report.finish(row)
        report.add(row)
    raise ValueError("inspection did not finish; missing summary")


SECTIONS = {
    "inspection_domains": ("分领域覆盖与判定", "领域|执行状态|应查指标项|有值|已判定|直接信号|候选|日志检查项|日志信号|日志候选|缺口原因"),
    "catalog_checks": ("内置规则复核候选", "批次|对象|指标|条件|变化值或末值|窗内参考边界|开始 UTC|结束 UTC"),
    "vendor": ("FaultDiag 同卡复核候选", "批次|对象|规则|来源版本|现场依据|频率依据|参考 MHz|最低 MHz|峰温 ℃|连续点|开始 UTC|结束 UTC|候选类型"),
    "joint": ("联合诊断时间线", "位置|开始 UTC|结束 UTC|对象|作业关系|告警关系|证据来源|线索|点查引用|建议复核"),
    "log_findings": ("日志异常、恢复与频次", "位置|来源|对象|Pod UID 或端口|规则|动作|判定|去重次数|转发重复|排除计划内|分母|单位|当前|历史中位|同类中位|告警匹配|首次 UTC|末次 UTC|索引|记录 ID"),
    "log_coverage": ("日志源与判定缺口", "位置|来源|对象|规则|判定|缺口|历史有效窗|同类主机|历史缺口|版本"),
    "metric_findings": ("指标异常与告警匹配", "位置|对象|指标|判定|取值口径|值|条件|开始 UTC|结束 UTC|告警状态|匹配缺口|批次|批内位置|基线引用"),
    "metric_counts": ("逐指标对账", "指标|读取|判定|原因|目标数"),
    "alert_events": ("事故窗口告警", "位置|凭据组 / 业务组 / 数据源|等级|规则 ID|规则名|当前规则|发生 UTC|恢复 UTC|状态|对象|作业关系|触发匹配|原始事件 ID"),
    "alert_sources": ("告警检索范围", "凭据组 / 业务组 / 数据源|查询|页数|已读|总数|缺口"),
    "thresholds": ("现场判据候选", "批次|对象|指标|比较|界限|连续样本或区间数|末值、增量或比率|开始 UTC|结束 UTC|存储后端|绑定依据"),
    "storage": ("共享存储同窗线索", "后端|开始 UTC|结束 UTC|节点数|节点 UID"),
    "knowledge": ("错误码与版本化复核建议", "事件组|码族|原码|产品版本|复核建议"),
    "allocation": ("设备信号与作业分配", "引用|UTC|节点 UID|Die|指标|分配关系|Rank|Pod UID|物理卡|分配依据|接入交换机|端口|连接依据"),
    "members": ("事故窗口成员记录", "开始 UTC|结束 UTC|Rank|Pod UID|节点 UID|物理卡|Die|分配依据"),
    "signals": ("设备异常信号", "节点 UID|Die|指标|末次信号 UTC|窗口内事实|最后有效读数|同 Die 关联|批次"),
    "domains": ("共享网络域", "引用|交换机 UID|UTC|结论|节点 UID|端口|丢弃增量|支持该域|节点事件|端口批次|日志"),
    "baseline": ("需复核的基线比较", "引用|节点 UID|对象明细|指标|结果|方向或缺口|历史窗|同类对象|批次"),
    "gap": ("未决范围与查询缺口", "批次|对象|状态|原因|相关目标"),
    "events": ("节点事件", "引用|节点 UID|UTC|Die 数|已绑定卡数|信号批次|日志"),
    "context": ("时间关联", "引用|UID|观测 UTC|原始组|时间关系"),
    "logs": ("日志来源与引用", "记录组|UID|原始时间|编码体系|代码|动作|冲突|批次|报告引用"),
    "codes": ("设备错误码观测", "引用|节点 UID|Die|UTC|编码体系|数字码|批次"),
    "queries": ("查询覆盖", "批次|数据源|指标或日志|查询状态|样本覆盖|原因"),
}


def h(value):
    return escape(str(value), quote=True)


def render(records, *, task_id=None, domain_results=None, diagnosis=None, alert_scan=None, metric_summary=None, metric_tables=None, log_checks=None, combined=None):
    report = collect(records)
    s = report.summary
    source = "合成回放" if s["source"] == "synthetic" else "客户观测"
    observed = report.pairs["observed"]
    planned = sum(report.pairs.values())
    unknown = s.get("baseline", {}).get("counts", {}).get("unknown", 0)
    logs = s.get("log_evidence", {})
    warnings = []
    if s["coverage"] != "complete":
        warnings.append("有未覆盖的设备、指标或日志。先核对未决列表，不得据此排除其他异常。")
    if report.unresolved or unknown:
        warnings.append(f"{report.unresolved} 项指标判据、{unknown} 项基线比较未决。有采样不表示能判定。")
    if s.get("omitted_marks") or s.get("code_observations", {}).get("omitted"):
        warnings.append(f'历史信号省略 {s.get("omitted_marks", 0)} 条，错误码省略 {s.get("code_observations", {}).get("omitted", 0)} 条。')
    if s.get("unmapped_network_marks"):
        warnings.append(f'{s["unmapped_network_marks"]} 条网络信号缺少有效端口映射。')
    for key, title in (("origin_conflicts", "来源冲突"), ("conflicting_records", "状态冲突"),
                       ("unresolved_citations", "未核实报告引用")):
        if logs.get(key):
            warnings.append(f'{title} {logs[key]} 项，须核对原记录。')
    lead = (f'窗口内有 {len(report.signals)} 台主机出现设备信号' if report.signals
            else "已取得的样本中未发现已支持的设备信号")
    if s["shared_switches"]:
        lead += f'，涉及 {s["shared_switches"]} 个有双端旁证的接入交换机'
    if report.subjects:
        lead += f'，另列 {len(report.subjects)} 台基线偏移候选'
    cards = [("信号主机", len(report.signals)), ("共享域事件", s["shared_events"]),
             ("仅共同接入", s["attachment_only_events"]), ("偏移候选主机", len(report.subjects)),
             ("有值 / 计划目标指标对", f"{observed:,} / {planned:,}")]
    def preview(values):
        names = sorted(values)
        return "、".join(names[:8]) + (f" 等 {len(names)} 台" if len(names) > 8 else "")

    overview = []
    if domain_results:
        from .domains.coverage import report_rows
        report.rows["inspection_domains"] = list(report_rows(domain_results))
        overview.append("分领域状态仅覆盖登记的指标与日志检查项。已执行不表示健康，未登记不表示现场没有该组件。告警覆盖单独核对。")
    if "history_requests" in s.get("baseline",{}):
        overview.append(f'历史指标只读请求 {s["baseline"]["history_requests"]} 次，计划上限 {s["baseline"]["history_request_cap"]} 次。')
    if log_checks:
        info, records = log_checks
        if info["alerts"]:
            lead += f'，另有 {sum(info["alerts"].values())} 项日志线索'
        decisions = {"candidate":"频次异常候选","signal":"已知异常模式","recovery":"恢复记录",
                     "unknown":"未决","zero":"零命中","history_only":"仅历史偏移","peer_only":"仅同类偏移",
                     "below_limit":"未达到判据"}
        overview.append(f'日志检查 {info["checked"]} 项 · 已知异常模式 {info["decisions"].get("signal",0)} 项 · '
                        f'频次候选 {info["decisions"].get("candidate",0)} 项 · '
                        f'已查范围未匹配告警 {info["alerts"].get("unmatched",0)} 项。按来源、实体和规则统计。')
        if info["coverage"] != "complete":
            warnings.append("部分日志源或历史比较缺证，零命中不能排除日志异常。")
        for pos, record in enumerate(records):
            target = record["target"]
            state = decisions[record["decision"]]
            report.rows["log_coverage"].append((pos, record["source"], target["uid"], record["rule"], state,
                record.get("issue","—"), record.get("history_count","—"), record.get("peer_count","—"),
                counts(record.get("history_issues",{})), record["revision"]))
            if record.get("count") or record.get("excluded"):
                match = {"matched":"已匹配", "unmatched":"未匹配", "unknown":"未知","na":"—"}[record["alert"]]
                report.rows["log_findings"].append((pos,record["source"],target["uid"],target.get("pod_uid",target.get("port","—")),
                    record["rule"],record.get("action","—"),state,record["count"],record["forwarded"],record["excluded"],
                    record.get("requests","—"),record.get("unit","—"),record.get("rate","—"),
                    record.get("history_median","—"),record.get("peer_median","—"),match,
                    utc(record.get("start_ms")),utc(record.get("end_ms")),record["index"],record.get("document","—")))
    if metric_summary:
        m = metric_summary
        if (m["observed"] != observed or m["expected"] != s.get("inventory", {}).get("expected_pairs", planned)
                or sum(m["outcomes"].values()) != m["expected"]):
            raise ValueError("inconsistent metric assessment")
        counts_by_alert = m["alerts"]
        if counts_by_alert:
            lead = (f'发现 {sum(counts_by_alert.values())} 项指标异常线索，涉及 {m["finding_nodes"]} 台有节点标识的主机'
                    f'，其中 {counts_by_alert.get("unmatched", 0)} 项在已查范围内未匹配告警')
        scope = "库存" if m["scope"] == "inventory" else "登记计划"
        overview.append(f'{scope}应查 {m["expected"]} 项 · 有读数 {observed} 项 · 有效判定 {m["judged"]} 项 · '
                        f'直接信号 {m["outcomes"].get("signal",0)} 项 · 候选 {m["outcomes"].get("candidate",0)} 项')
        overview.append(f'异常项中已匹配告警 {counts_by_alert.get("matched",0)} 项，'
                        f'已查范围内未匹配 {counts_by_alert.get("unmatched",0)} 项，'
                        f'告警情况未知 {counts_by_alert.get("unknown",0)} 项。按对象和指标计数。')
        if m["judged"] < m["expected"]:
            warnings.append("有读数不代表已判定。辅助分母、未配置、无规则和未决项目均不计入有效判定。")
        if metric_tables:
            report.rows.update(metric_tables)
    if alert_scan is not None:
        info = alert_scan["summary"]
        if info["count"] != len(alert_scan["events"]):
            raise ValueError("inconsistent alert count")
        overview.append(f'事故窗口内检索到 {info["count"]} 组告警。告警与指标信号可能来自同一事件，不能相加。')
        if info.get("rules_unknown"):
            warnings.append(f'有 {info["rules_unknown"]} 组告警未核实当前规则状态。当前配置不代表事故发生时的配置。')
        if info.get("callback") == "unconfirmed":
            warnings.append("触发通知未能唯一匹配列表记录，请复核事件身份、投递时间和来源。")
        if info["coverage"] != "complete":
            warnings.append("告警查询不完整。不能据此排除其他告警。下方查询覆盖仅统计指标与日志。")
        for stream in alert_scan["streams"]:
            report.rows["alert_sources"].append((stream["source"], stream["stream"], stream["pages"],
                stream["rows"], stream.get("total", "—"), "、".join(stream["issues"]) or "—"))
        states = {"active":"仍活跃", "recovered":"已恢复", "observed":"有历史记录，恢复未核实", "conflict":"记录冲突"}
        relations = {"same_attempt":"同一尝试", "resource_overlap":"分配资源重合", "different_job":"其他作业或尝试",
                     "cluster_only":"仅集群事实"}
        for i,event in enumerate(alert_scan["events"]):
            report.rows["alert_events"].append((i, event["source"], event["severity"], event["rule_id"],
                event["rule_name"], event["rule_now"], utc(event["start_ms"]), utc(event["recover_ms"]),
                states[event["status"]], labels(event["labels"]), relations[event.get("relation","cluster_only")],
                "是" if event.get("callback") else "—", distinct(k+" / "+str(v) for k,v in event["records"].items())))
    if report.checks:
        info = s["policy"]
        overview.append(f'策略版本 {info["revision"]} · 阈值候选 {info["counts"].get("candidate", 0)} 项 · '
                        f'共享存储同窗线索 {info["shared_storage_windows"]} 组。候选不计为已确认故障。')
    if diagnosis:
        from .investigation import narrative
        overview.extend(narrative(diagnosis))
    if report.allocation:
        job = report.allocation.data
        overview.append(f'命名空间 {job["namespace"]} · Job UID {job["job_uid"]} · 运行 {job["run_id"]} · 尝试 {job["attempt_id"]}')
        overview.append(f'成员版本 {job["revision"]} · 范围标识 {s["workload"]["scope_id"]}')
        overview.append(f'已保留的信号中，{s["workload"]["member_signal_nodes"]} 台节点的异常设备与该尝试的分配匹配。'
                        '分配和接入关系仅说明资源重合，无法据此判定作业变慢原因。其他统计仍按巡检范围展示。')
        if detail := report.allocation.die_coverage():
            overview.append(f'模拟范围 · {detail["cards"]} 张卡，独立 Die 登记 {detail["registered_dies"]}/{detail["expected_dies"]}。'
                            '登记不代表已判定，未登记的 Die 不在逐端点结论内。')
        if report.allocation.incomplete or report.allocation.gaps:
            warnings.append("作业历史存在缺口，不能用未匹配结果排除影响。查询覆盖与成员历史完整性分别统计。")
    if report.remaining is not None:
        audit = s["inventory"]
        overview.append(f'库存版本 {audit["revision"]} · 应查 {audit["expected_pairs"]} 项 · '
                        f'计划内 {audit["planned_pairs"]} 项 · 计划外 {audit.get("unplanned", 0)} 项')
        if not metric_summary:
            overview.append("计划内样本判定　" + counts(report.outcomes))
    if s.get("retry_requests"):
        overview.append(f'追加请求　Prom {s["retry_requests"].get("prom", 0)} · ES {s["retry_requests"].get("es", 0)}')
    if report.mapping_revision:
        overview.append("现场映射版本　" + report.mapping_revision)
    if report.signals:
        overview.append("设备信号主机　" + preview(report.signals))
    if combined:
        cards[0] = ("直接设备信号主机", len(report.signals))
        combined_info, groups = combined
        rows, lines, missing = joint.present(combined_info, groups, utc)
        report.rows["joint"] = rows
        if groups:
            lead = (f'窗口内 {len(groups)} 组线索，{combined_info["multi_source"]} 组有多路证据，'
                    f'{combined_info["alerts"].get("unmatched",0)} 组未匹配告警')
        if combined_info["gaps"].get("alerts"):
            lead = f'告警覆盖不足 · 保留 {len(groups)} 组线索，不能排除遗漏告警'
        elif combined_info["alerts"].get("unknown"):
            lead += f'，{combined_info["alerts"]["unknown"]} 组告警匹配未知'
        if missing:
            warnings.insert(0, "联合诊断缺口　" + missing)
        overview[:0] = lines
    if report.subjects:
        overview.append("基线偏移候选　" + preview(report.subjects))
    switches = {row[1] for row in report.rows["domains"] if row[3] == "共享域证据"}
    if switches:
        overview.append("共享网络域　" + preview(switches))
    def gap_order(row):
        # Put collection failures ahead of secondary, inconclusive threshold checks.
        return row[2] == "判据未决", str(row[0])

    if report.rows["gap"]:
        first = min(report.rows["gap"], key=gap_order)
        overview.append(f"首个缺口　{first[0]} · {first[1]} · {first[2]} · {first[4][:120]}")
    if logs.get("unresolved_citations"):
        overview.append("需核实引用的作业、重启代次和原记录是否匹配。")
    content = []
    for key, (title, columns) in SECTIONS.items():
        rows = report.rows[key]
        if rows:
            content.append([key, title, columns.split("|"), sorted(rows, key=gap_order if key == "gap" else lambda r: str(r[0]))])
    # Never interpolate external text in executable JS, attributes or raw HTML.
    data = json.dumps(content, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    data = data.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    return HEAD + f"""
<header><div class="line"><span>集群巡检　/　{source}</span><span>{h(s['cluster_id'])}</span></div>
<h1>{h(lead)}</h1><div>{utc(s['start_ms'])}　至　{utc(s['end_ms'])}</div>
<p>计划　{h(s['inspection_id'])}　任务　{h(task_id or '本地记录')}</p></header>
<div class="cards">{''.join(f'<article>{h(k)}<strong>{h(v)}</strong></article>' for k,v in cards)}</div>
<section class="notes">{''.join('<p><b>'+h(x)+'</b></p>' for x in overview)}<b>查询与采样覆盖 · {'完整' if s['coverage']=='complete' else '部分'}</b>
<p>{h(counts(report.pairs))}。日志原始组 {logs.get('groups',0)}，同源重复 {logs.get('duplicate_records',0)}，报告引用 {logs.get('citations',0)}。</p>
{''.join('<p class="warn">'+h(w)+'</p>' for w in warnings)}
<p>主机按 UID 去重。基线候选与设备信号可能重叠，不相加。共享域和日志关联不能证明根因。历史信号不代表当前仍有故障，未见信号也不保证健康。</p>
<details><summary>值班复核顺序</summary>先看设备事件和未决范围，再核对同域端口和日志时间。健康值 0 表示采样当时异常，最后有效读数可能早于窗口结束。计数增量只定位在两个采样点之间。需核实告警码时同时查看设备型号和字典版本。报告不执行任何处置。</details></section>
<div class="bar"><input type="search" id="filter" placeholder="查节点、端口、指标或引用" aria-label="筛选证据"><button id="reset">全部证据</button><span id="count"></span><nav id="sections"></nav></div>
<main id="tables"></main><noscript>要查看本地明细表格，请使用允许 JavaScript 的浏览器打开此文件。</noscript>
<script type="application/json" id="data">{data}</script>""" + FOOT


HEAD = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>夜莺 9.4 · 训练集群巡检报告</title>
<style>
*{box-sizing:border-box}body{margin:auto;max-width:1500px;padding:3vw;background:#f1f5fa;color:#193348;font:16px/1.6 system-ui;overflow-wrap:anywhere}
header{padding:26px;background:#11324b;color:white;border-radius:15px}header p,.line{color:#bfe5ee;margin-bottom:0}.line,.cards{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1{font-size:clamp(23px,3vw,35px);line-height:1.35}h2{font-size:19px}.cards{margin:15px 0}
article,section{padding:16px;background:white;border:1px solid #dfe6ed;border-radius:13px}article{flex:1 1 175px;font-size:14px}strong{display:block;font-size:24px;color:#005e64}
.warn{color:#853900;background:#fff1d8;padding:7px 12px}p{margin:.45em 0}summary,button{cursor:pointer}
.bar{background:#f1f5fa;position:sticky;top:0;padding:10px 0;z-index:1}button,input{font:inherit;border:1px solid #bdd0dc;border-radius:7px;background:white;padding:6px 10px;margin:3px;max-width:95%}input{width:310px}
nav a{color:#075e77;margin:3px 12px 3px 0;display:inline-block}main section{margin-bottom:14px;scroll-margin-top:155px}section div{overflow:auto}
table{width:100%;font-size:14px;border-collapse:collapse}td,th{text-align:left;padding:9px;border-bottom:1px solid #dfe6ed;min-width:86px;vertical-align:top}th{background:#e8f1f8}tr:nth-child(even){background:#f8fafc}td button{font-size:13px;color:#075e77;padding:2px 5px}
@media(max-width:680px){.bar{position:static}main section{scroll-margin-top:0}}
@media print{.bar,button.control{display:none}section div{overflow:visible}table{font-size:10px}td,th{min-width:0;padding:3px}tr{break-inside:avoid}header{color:#193348;background:white}.line,header p{color:#193348}}
</style>"""

FOOT = r"""
<script>
const $=id=>document.getElementById(id),data=JSON.parse($('data').textContent);
function put(parent,tag,value,cls){
  const el=document.createElement(tag); if(value!==undefined)el.textContent=value;
  if(cls)el.className=cls; parent.appendChild(el);return el
}
function filterBy(text){$('filter').value=text;draw();$('tables').scrollIntoView()}
function draw(print=false){
  $('sections').replaceChildren();$('tables').replaceChildren();
  const q=$('filter').value.trim().toLowerCase();let total=0;
  for(const [key,title,cols,records] of data){
    const rows=q?records.filter(r=>r.some(x=>String(x).toLowerCase().includes(q))):records;
    if(!rows.length)continue;
    total+=rows.length;
    put($('sections'),'a',title+' '+rows.length).href='#'+key;
    const area=put($('tables'),'section');area.id=key;
    put(area,'h2',title+' · '+rows.length+' 条');
    let page=0;
    const box=put(area,'div'),controls=put(area,'footer');
    function show(){
      box.replaceChildren();controls.replaceChildren();
      const table=put(box,'table'),head=put(table,'tr');
      for(const col of cols)put(head,'th',col);
      for(const row of (print?rows:rows.slice(page*40,page*40+40))){
        const tr=put(table,'tr');
        for(const value of row){
          const td=put(tr,'td'),text=String(value??'—');
          if(/^(?:(?:prom|es|baseline|code|log|event|domain|context-event|context-domain)-\d+)(?:、(?:prom|es|log)-\d+)*$/.test(text)){
            for(const ref of text.split('、'))put(td,'button',ref).onclick=()=>filterBy(ref)
          }else td.textContent=text
        }
      }
      if(!print&&rows.length>40){
        const prev=put(controls,'button','上一页','control');prev.disabled=!page;prev.onclick=()=>{page--;show()};
        put(controls,'span',' '+(page+1)+' / '+Math.ceil(rows.length/40)+' ');
        const next=put(controls,'button','下一页','control');next.disabled=(page+1)*40>=rows.length;next.onclick=()=>{page++;show()}
      }
    }
    show()
  }
  $('count').textContent=total+' 条明细 · 点击引用联查';
}
$('filter').oninput=()=>draw();$('reset').onclick=()=>filterBy('');
window.onbeforeprint=()=>draw(true);window.onafterprint=()=>draw();draw();
</script></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.input.open(encoding="utf-8") as source:
        html = render(json.loads(line) for line in source)
    with os.fdopen(os.open(args.output, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb") as dest:
        dest.write(html.encode())


if __name__ == "__main__":
    main()
