"""Join retained facts without treating shared evidence as independent faults."""
from bisect import bisect_right
from collections import Counter, defaultdict
import json

from .evidence_pages import findings as _pages, metrics
from . import related_checks, log_library, batch, events, log_scan, metric_audit, rules, rule_library, workload

RELATION = {"attempt":"目标尝试", "allocated":"分配设备", "host":"同机旁证", "other":"其他作业或未分配",
            "unknown":"归属未决", "cluster":"仅集群事实", "shared":"共享资源"}
STATE = {"matched":"已匹配告警", "unmatched":"范围内未匹配", "unknown":"告警未知", "alert":"告警记录"}
SOURCES = {"alerts":"告警", "metric-checks":"指标", "log-checks":"日志"}


class Membership:
    def __init__(self, item):
        self.job = item.get("workload")
        if not self.job:
            return
        plan = item["plan"]
        devices = {tuple(sorted(dict(t,cluster_id=plan["cluster_id"]).items()))
                   for group in plan["groups"] for t in group["inventory"]}
        self.allocation = workload.Allocation(plan, self.job["namespace"], item["snapshot"], self.job,
                                              events.bindings(plan, devices))
        self.hosts = defaultdict(set)
        self.pod_nodes = defaultdict(set)
        for i, segment in enumerate(self.job["segments"]):
            for m in segment["members"]:
                self.hosts[i,m["node_uid"]].add(m["pod_uid"])
                self.pod_nodes[i,m["pod_uid"]].add(m["node_uid"])

    def enrich(self, labels, start, end):
        if not self.job or "node_uid" in labels or "pod_uid" not in labels:
            return labels
        if labels.get("namespace") != self.job["namespace"] or any(
                k in labels and labels[k]!=self.job[k] for k in workload.IDENTITY):
            return labels
        i = bisect_right(self.allocation.starts,end)-1
        if i < 0 or start < self.allocation.starts[i] or end > self.job["segments"][i]["end_ms"]:
            return labels
        nodes = self.pod_nodes.get((i,labels["pod_uid"]),())
        return dict(labels,node_uid=next(iter(nodes))) if len(nodes)==1 else labels

    def resolve(self, labels, start, end):
        if not self.job:
            return "cluster"
        if any(k in labels and labels[k] != self.job[k] for k in workload.IDENTITY):
            return "other"
        if "switch_uid" in labels or "storage_uid" in labels:
            return "shared"
        if "node_uid" not in labels:
            return "attempt" if "job_uid" in labels and "attempt_id" in labels else "cluster"
        i = bisect_right(self.allocation.starts,end)-1
        if i < 0 or start < self.allocation.starts[i] or end > self.job["segments"][i]["end_ms"]:
            return "unknown"
        pods = self.hosts[i,labels["node_uid"]]
        full = len(self.allocation.members[i]) == self.job["world_size"]
        if not pods or ("pod_uid" in labels and labels["pod_uid"] not in pods):
            return "other" if full else "unknown"
        if "vdie_id" in labels:
            match = self.allocation.resolve(dict(labels=labels, timestamp_ms=end,
                interval_start_ms=start, query_status="complete"))
            if match["status"] == "other_device":
                return "other"
            if match["status"] != "member" or any(k in labels and labels[k] != match[k]
                                                  for k in ("pod_uid", "physical_npu")):
                return "unknown"
            return "allocated"
        return "attempt" if "pod_uid" in labels else "host"


def _object(labels):
    for key in ("node_uid", "switch_uid", "storage_uid", "job_uid", "pod_uid"):
        if key in labels:
            return key, labels[key]
    return "cluster_id", labels["cluster_id"]


def _fact(member, labels, start, end, ref, position, name, decision, status, binding_start=None):
    labels = member.enrich(labels, start if binding_start is None else binding_start, end)
    key, uid = _object(labels)
    return dict(entity=uid, entity_type=key, start_ms=start, end_ms=end,
                relation=member.resolve(labels, start if binding_start is None else binding_start, end), alert=status,
                evidence=[dict(ref=ref, position=position, name=name, decision=decision, start_ms=start, end_ms=end)])


def _attach(groups, fact, check):
    # The underlying matcher requires an explicit rule, object keys and time overlap.
    if check["alert"] == "matched":
        pos = check["alert_position"]
        if type(pos) is not int or not 0 <= pos < len(groups) or groups[pos]["evidence"][0]["ref"] != "alerts":
            raise ValueError("invalid alert reference")
        target = groups[pos]
        start, end = max(target["start_ms"],fact["start_ms"]), min(target["end_ms"],fact["end_ms"])
        if start > end:
            raise ValueError("inconsistent alert interval")
        same_object = (target["entity_type"],target["entity"]) == (fact["entity_type"],fact["entity"])
        # Do not transfer attribution across an allocation change or a conflicting attempt.
        if same_object and target["relation"] == fact["relation"] and fact["relation"] != "unknown":
            target["alert"] = "matched"
            target["evidence"].extend(fact["evidence"])
            return
        fact["related_alert"] = pos
    groups.append(fact)


def _metric_rows(db, task):
    for offset, rows in metrics.pages(db, task):
        for i, row in enumerate(rows):
            if row["decision"] in metric_audit.FINDINGS:
                yield offset+i, row


def combine(db, task, item, summary, audit, *, enrich=True):
    related = related_checks.Related() if enrich and item.get("cross_checks", True) else None
    membership = Membership(item)
    plan = item["plan"]
    groups = []
    gaps = {}
    alert_data = db.execute("SELECT summary,events FROM inspection_alerts WHERE job=?", (task,)).fetchone()
    if alert_data:
        info, alert_rows = map(json.loads, alert_data)
        if info["count"] != len(alert_rows):
            raise ValueError("alert count mismatch")
        if info["coverage"] != "complete":
            gaps["alerts"] = "partial"
        for pos, event in enumerate(alert_rows):
            start = max(plan["start_ms"], event["start_ms"])
            until = event["recover_ms"] or (plan["end_ms"] if event["status"]=="active" else event["last_ms"])
            end = min(plan["end_ms"], until)
            if end < start:
                raise ValueError("alert outside investigation")
            group = _fact(membership,event["labels"],start,end,"alerts",pos,
                          f'{event["source"]} / {event["rule_id"]}',event["status"],"alert")
            group["evidence"][0].update(severity=event["severity"], callback=event.get("callback",False))
            if event["status"] == "conflict":
                group.update(relation="unknown", alert="unknown")
            groups.append(group)
    else:
        gaps["alerts"] = "not_configured"
    if summary["coverage"] != "complete":
        gaps["sampling"] = "partial"
    missing = audit["expected"]-audit["judged"]-audit["outcomes"].get("support",0)
    if missing:
        gaps["metric_unresolved"] = missing
    if summary.get("omitted_marks"):
        gaps["omitted_marks"] = summary["omitted_marks"]
    if membership.job and (membership.allocation.gaps or membership.allocation.incomplete):
        gaps["history"] = "partial"
    if audit["outcomes"].get("no_rule"):
        gaps["no_rule"] = audit["outcomes"]["no_rule"]
    if summary["queries"]["es"].get("truncated"):
        gaps["log_pages"] = summary["queries"]["es"]["truncated"]
    unmatched = defaultdict(list)
    bindings = plan.get("policy",{}).get("alert_rules",{})
    for pos, row in _metric_rows(db,task):
        fact = _fact(membership,row["labels"],row["start_ms"],row["end_ms"],"metric-checks",
                     pos,row["metric"],row["decision"],row["alert"],
                     binding_start=row["start_ms"]-1 if row["metric"] in rules.ERRORS else None)
        fact["evidence"][0].update(value=row["value"], basis=row["basis"])
        if related:
            related.add(fact,membership.enrich(row["labels"],row["start_ms"],row["end_ms"]),
                        row["metric"],related_checks.direction(row))
        if row["alert"] == "unmatched" and fact["relation"] != "unknown":
            for link in bindings.get(row["metric"], []):
                key = (link["source"], link["rule_id"], tuple(sorted(row["labels"].items())))
                unmatched[key].append(fact)
        _attach(groups,fact,row)
    logs = []
    if "log_scan" in item:
        log_info, logs = log_scan.load(db,task)
        if log_info["coverage"] != "complete":
            gaps["log_checks"] = "partial"
        fields = {s["name"]: log_scan.SCOPE[s["scope"]] for s in item["log_scan"]["sources"]}
        routes = {r["id"]:r.get("alerts",[]) for s in item["log_scan"]["sources"] for r in s["rules"]}
        templates = {rule["id"]:rule["match"].get("template") for src in item["log_scan"]["sources"]
                     for rule in src["rules"]}
        for pos,row in enumerate(logs):
            if row["decision"] not in ("signal","candidate"):
                continue
            target = row["target"]
            labels = {fields[row["source"]]:target["uid"]}
            labels.update({k:target[k] for k in ("pod_uid","port") if k in target})
            fact = _fact(membership,labels,row["start_ms"],row["end_ms"],"log-checks",pos,
                         row["rule"],row["decision"],row["alert"])
            fact["evidence"][0]["count"] = row["count"]
            if "code" in row:
                fact["evidence"][0].update(code=row["code"], component=row["component"])
                if related and row.get("code_family") in log_library.FAMILIES:
                    desc = log_library.FAMILIES[row["code_family"]][2].get(row["code"].removeprefix("0x"))
                    if desc:
                        fact["evidence"][0]["meaning"] = desc
            if related:
                template = templates[row["rule"]]
                # C08 uses the registered ES template. Do not treat unrelated
                # API/request timeouts as storage evidence.
                if template in ("storage-timeout","request-timeout"):
                    template = "request-timeout" if row["rule"]=="storage-timeout" else None
                if template or (row["rule"]=="io-retry" and row.get("action")=="retry"):
                    related.add(fact,labels,template or row["rule"],"log")
            if "rate" in row:
                fact["evidence"][0].update(rate=row["rate"],unit=row["unit"])
            if row["alert"] == "unmatched" and fact["relation"] != "unknown":
                # A common configured rule alone is insufficient. Require the same
                # complete identity and an intersecting interval with exactly one metric.
                obj = tuple(sorted(dict(labels,cluster_id=plan["cluster_id"]).items()))
                candidates = {id(m):m for link in routes[row["rule"]]
                    for m in unmatched.get((link["source"],link["rule_id"],obj), ())
                    if m["relation"] == fact["relation"]
                    and any(m["start_ms"] <= t <= m["end_ms"]
                            for t in (fact["start_ms"],fact["end_ms"]))}
                if len(candidates) == 1:
                    anchor = next(iter(candidates.values()))
                    anchor["evidence"].extend(fact["evidence"])
                    continue
            _attach(groups,fact,row)
    else:
        gaps["log_checks"] = "not_configured"
    groups.sort(key=lambda r:(r["start_ms"],r["entity_type"],r["entity"],r["end_ms"],
                              r["evidence"][0]["name"]))
    summary = describe(groups, gaps, summary)
    if related:
        summary["cross_check_groups"] = related.annotate(groups)
        if membership.job and plan.get("network_inventory",{}).get("rail_pairs"):
            from .domains.roce import rail
            summary["cross_check_groups"] += rail.correlate(
                plan, membership, logs, groups, metrics.pages(db,task))
    return summary, groups


def describe(groups, gaps, fleet):
    kinds, states, examples = Counter(), Counter(), {}
    nodes, multi = set(), 0
    for pos, group in enumerate(groups):
        scope = group["relation"]
        kinds[scope] += 1
        states[group["alert"]] += 1
        if scope in ("allocated","attempt","host") and group["entity_type"] == "node_uid":
            nodes.add(group["entity"])
        if len({e["ref"] for e in group["evidence"]}) > 1:
            multi += 1
        category = scope if scope in ("other","cluster","shared","unknown") else group["alert"]
        examples.setdefault(category, pos)
    if states["unknown"]:
        gaps["alert_unknown"] = states["unknown"]
    if kinds["unknown"]:
        gaps["allocation_unknown"] = kinds["unknown"]
    return dict(ref="joint", groups=len(groups), relations=dict(kinds), alerts=dict(states),
                multi_source=multi, related_nodes=len(nodes), examples=examples, gaps=gaps,
                shared_network=fleet.get("shared_events",0),
                shared_storage=fleet.get("policy",{}).get("shared_storage_windows",0), impact="unconfirmed")


def compact(row):
    result = dict(row)
    # One example per channel. Original evidence remains in the authorized attachment.
    first = {}
    for e in row["evidence"]:
        first.setdefault(e["ref"],e)
    result["evidence"] = list(first.values())
    result["omitted"] = len(row["evidence"])-len(first)
    return result


def save(db, task, item, summary, audit):
    info, groups = combine(db,task,item,summary,audit)
    _pages.save_summary(db, task, info)
    for pos in range(0,len(groups),metric_audit.CHUNK):
        page = [compact(row) for row in groups[pos:pos+metric_audit.CHUNK]]
        _pages.save_page(db, task, pos, page)
    return info


summary = _pages.summary


def stored_groups(db, task):
    seen = 0
    for start, groups in _pages.pages(db, task):
        if start != seen:
            raise ValueError("missing joint evidence page")
        for group in groups:
            yield seen, group
            seen += 1
    if seen != summary(db, task)["groups"]:
        raise ValueError("incomplete joint evidence")


def node_findings(db, task, job, position=0, budget=1900):
    """Legacy node-only view for diagnosis and evidence lookups."""
    nodes = defaultdict(lambda: defaultdict(list))
    for _, group in stored_groups(db, task):
        if group["entity_type"] == "node_uid":
            for entry in group["evidence"]:
                if entry["ref"] in ("metric-checks", "log-checks") and entry["decision"] in metric_audit.FINDINGS:
                    nodes[group["entity"]][entry["ref"]].append((entry, group["relation"]))

    def order(uid):
        return (not any(e["decision"] == "signal" for rows in nodes[uid].values() for e, _ in rows), uid)

    result = dict(ref="node-findings", total=len(nodes), position=position, items=[])
    for uid in sorted(nodes, key=order)[position:]:
        sources = nodes[uid]
        item = dict(node_uid=uid)
        item.update(samples(db, task, job, uid, sources))
        result["items"].append(item)
        if len(batch.encode(result)) > budget-32:
            result["items"].pop()
            break
    offset = position + len(result["items"])
    if offset < len(nodes):
        result["next_position"] = offset
    return result


def samples(db, task, job, uid, sources, *, detailed=False):
    """Pick examples, keeping the original qualification and source position."""
    gauges = rule_library.names("gauge")

    def priority(pair):
        event, relation = pair
        name = event["name"]
        if event["ref"] == "alerts":
            return (event["decision"] != "active", event.get("severity", 99), name, event["position"])
        # Prefer direct signals, then rates with explicit denominators and event deltas.
        rank = (0 if name in rules.HEALTH else 1 if name in rules.ERRORS or name in rules.RATIOS
                else 2 if event.get("basis") == "delta" else 3)
        return (event["decision"] != "signal", rank, name, event["position"])

    def sample(pair):
        event, relation = pair
        record = {k: event[k] for k in ("name", "position", "decision", "basis", "value", "count") if k in event}
        record["relation"] = relation
        if event.get("rail_role"):
            record["rail_role"] = event["rail_role"]
        if detailed:
            record.update({k: event[k] for k in ("start_ms", "end_ms", "severity", "rate", "unit", "code") if k in event})
            if event["ref"] == "log-checks":
                detail = log_scan.evidence(db, task, event["position"])
                if detail:
                    log = detail["evidence"]
                    record.update({k: log[k] for k in ("source", "action", "history_median", "peer_median", "requests", "alert") if k in log})
                    record.update({k: log["target"][k] for k in ("pod_uid", "port") if k in log["target"]})
        if event["ref"] == "metric-checks":
            detail = metrics.evidence(db, task, event["position"])
            if detail:
                labels = detail["evidence"]["labels"]
                record.update({k: labels[k] for k in ("vdie_id", "device") if k in labels})
                if detailed:
                    record.update({k: labels[k] for k in ("port", "lane", "mountpoint", "rank", "phase", "pod_uid") if k in labels})
                    row = detail["evidence"]
                    record.update({k: row[k] for k in ("reason", "limit", "op", "baseline_ref", "alert") if k in row})
                    if row.get("review", {}).get("status") == "candidate":
                        record.update({k: row["review"][k] for k in ("reference_limit", "reference_count")
                                       if k in row["review"]})
            field = rule_library.FIELDS.get(event["name"])
            if field and field.method == "gauge":
                record["unit"] = field.unit
            if event["name"] in rules.RATIOS and event.get("basis") in (
                    "ratio_high", "ratio_low", rules.RATIOS[event["name"]][1]):
                record["unit"] = rules.RATIOS[event["name"]][1]
        return record

    def binding(uid, sources):
        # Only affirm a placement when the evidence interval fits a single registered
        # segment. A host-level observation does not establish device or job impact.
        if not job:
            return None
        for pairs in sources.values():
            for event, relation in pairs:
                if relation not in ("host", "attempt", "allocated"):
                    continue
                for segment in job["segments"]:
                    if segment["start_ms"] <= event["start_ms"] <= event["end_ms"] <= segment["end_ms"]:
                        ranks = sorted(m["rank"] for m in segment["members"] if m["node_uid"] == uid)
                        if ranks:
                            return dict(job_uid=job["job_uid"], at_ms=event["end_ms"],
                                        ranks=ranks[:8], rank_count=len(ranks))
        return None

    item = {}
    if uid and (match := binding(uid, sources)):
        item["verified_job_host"] = match
    for ref, key in (("metric-checks", "metrics"), ("log-checks", "logs"), ("alerts", "alerts")):
        rows = sorted(sources.get(ref, []), key=priority)
        if not rows and (detailed or key == "alerts"):
            continue
        chosen = rows[:2]
        if key == "metrics":
            gauge = next((pair for pair in rows[2:] if pair[0]["name"] in gauges), None)
            if gauge:
                chosen.append(gauge)
        if detailed:
            # Distinct direct observations must remain reachable even on a busy host.
            chosen.extend(pair for pair in rows[2:4] if pair[0]["decision"] == "signal" and pair not in chosen)
            remaining = [pair[0]["position"] for pair in rows if pair not in chosen]
            if remaining:
                item[key+"_more_positions"] = remaining[:8]
        item[key] = [sample(pair) for pair in chosen]
        item[key+"_total"] = len(rows)
    return item


def evidence(db, task, pos):
    result = _pages.evidence(db, task, pos)
    if result is None:
        return None
    result["evidence"]["review"] = advice(result["evidence"])
    return result


def for_report(db, task, item, fleet, audit):
    """Recreate each explanation from its authorized inputs, including omitted references."""
    expected = summary(db,task)
    if expected is None:
        if db.execute("SELECT 1 FROM joint_findings WHERE job=?", (task,)).fetchone():
            raise ValueError("missing joint summary")
        return None
    result, groups = combine(db,task,item,fleet,audit,enrich="cross_check_groups" in expected)
    if result != expected:
        raise ValueError("joint coverage mismatch")
    offset = 0
    for index, stored in _pages.pages(db, task):
        page = [compact(r) for r in groups[offset:offset+metric_audit.CHUNK]]
        if not page or offset != index or stored != page:
            raise ValueError("joint reference mismatch")
        offset += len(page)
    if offset != len(groups):
        raise ValueError("missing joint evidence")
    return result, groups


def advice(group):
    if group.get("cross_check"):
        return group["cross_check"]

    if group["relation"] == "other":
        return "保留集群记录，排除直接作业归属。核实是否共享资源。"
    if group["relation"] == "unknown":
        return "先核实分配有效期、身份或来源冲突。"
    if group["relation"] == "shared":
        return "核实实际访问路径、双端证据和其他作业影响。"
    names = {e["name"] for e in group["evidence"]}
    if rule_library.FREQUENCY in names:
        return "先核实活跃计算、输入供应、通信等待与功耗策略，再查同窗温度和限频事件。"
    if rule_library.WRITE_TIME in names:
        return "核对训练挂载、写请求量、检查点保存时段和同后端写入时延。"
    if names & {rules.READ_TIME, rules.READS}:
        return "核对训练挂载、读请求负载和同后端时延。"
    if names & {rules.NETWORK, rules.RETRIES}:
        return "核对对端端口、丢弃计数及通信窗口。"
    if names & rules.ERRORS:
        return "核对计数增量、复位记录及设备事件。"
    for evidence in group["evidence"]:
        if evidence.get("meaning"):
            return evidence["meaning"]+"。核对实际告警对象、发生与恢复时间。"
    if any(e.get("code") for e in group["evidence"]):
        return "按 Pod 和组件版本回查错误码及首次失败时间，核对作业是否受影响。"
    if group["relation"] == "host":
        return "仅能确认同机。核实 Pod、设备或挂载是否实际受影响。"
    if any(e["ref"] == "log-checks" for e in group["evidence"]):
        return "回查原始事件、重复转发和同期请求量。"
    return "按引用核对原始记录、恢复时刻与训练耗时。"


def facts_text(group):
    descriptions = []
    for e in group["evidence"]:
        if e["ref"] == "metric-checks":
            if e["name"] == rule_library.WRITE_TIME:
                text = f'平均写延迟 {e["value"]*1000:g} ms'
            elif e["name"] == rules.READ_TIME:
                text = f'平均读延迟 {e["value"]*1000:g} ms'
            else:
                text = f'{e["name"]} · {e["basis"]} {e["value"]:g}'
        elif e["ref"] == "log-checks":
            text = f'{e["name"]} · {e["count"]} 次'
            if "code" in e:
                text += f' · {e["component"]} {e["code"]}'
            if e.get("unit") == "per_request":
                text += f' · 每百次请求 {e["rate"]*100:g} 次'
            elif "rate" in e:
                text += f' · 每分钟 {e["rate"]:g} 次'
        else:
            text = f'{e["name"]} · 等级 {e["severity"]}'
            if e["decision"] == "recovered":
                text += " · 已恢复"
        descriptions.append(text)
    return "、".join(descriptions)


def present(info, groups, utc):
    """Bound the prose, retain every reference in the searchable report."""
    lines = []
    for relation, title in (("attempt", "目标尝试"), ("allocated", "分配设备"),
                            ("host", "仅同机旁证"), ("other", "排除直接归属"),
                            ("unknown", "身份未决"), ("shared", "共享资源"), ("cluster", "仅集群事实")):
        entities = sorted({g["entity"] for g in groups if g["relation"] == relation})
        if entities:
            lines.append(f'{title}　{"、".join(entities[:6])}' + (f" 等 {len(entities)} 个对象" if len(entities)>6 else ""))
    for key in ("matched", "unmatched"):
        if key in info["examples"]:
            row = groups[info["examples"][key]]
            lines.append(f'{STATE[key]} · {row["entity"]}　{facts_text(compact(row))}。{advice(row)}')
    if info.get("cross_check_groups"):
        lines.append(f'有 {info["cross_check_groups"]} 组已有证据可交叉复核，见各行关联引用。未增加故障计数。')
    if info["multi_source"]:
        lines.append(f'多路证据重合 {info["multi_source"]} 组。优先核对时间线中的引用及对应采样区间。')
    if info["shared_network"] or info["shared_storage"]:
        lines.append(f'共享域旁证　网络事件 {info["shared_network"]} 组，存储同窗线索 {info["shared_storage"]} 组。请核对实际路径。')
    lines.append("有告警时以事件引用归并，无告警时需核对规则映射、完整对象和区间。组数不等于故障数，资源重合不能证明训练变慢原因。")
    labels = {"alerts":"告警检索", "sampling":"指标或标准事件覆盖", "metric_unresolved":"未判定指标",
              "log_checks":"日志异常检查", "history":"作业成员历史", "alert_unknown":"告警匹配未知",
              "allocation_unknown":"归属未决", "omitted_marks":"省略的历史信号"}
    labels.update(no_rule="其中无规则", log_pages="标准日志截断批次")
    missing = "，".join(f'{labels[k]} {"未配置" if v=="not_configured" else "不完整" if v=="partial" else v}'
                       for k,v in info["gaps"].items())
    rows = []
    for pos,group in enumerate(groups):
        refs = group["evidence"]
        rows.append((f"{pos:06d}", utc(group["start_ms"]), utc(group["end_ms"]), group["entity"],
                     RELATION[group["relation"]], STATE[group["alert"]],
                     "、".join(SOURCES[k] for k in dict.fromkeys(e["ref"] for e in refs)),
                     facts_text(group),
                     "、".join(f'{e["ref"]} #{e["position"]}' for e in refs), advice(group)))
    return rows, lines, missing
