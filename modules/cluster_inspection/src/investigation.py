"""Bounded evidence selection. The model may select an action, never a query or a verdict."""
import json
import os
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from . import batch, log_scan, rules

STOP = {"complete": "可用证据已核对", "deadline": "总时限已到", "token_budget": "补证预算不足",
        "step_limit": "达到补证轮数上限", "no_gain": "未获得新证据", "model_stop": "选择停止",
        "selector_error": "模型不可用或选择无效", "source_budget": "日志查询额度不足"}
ACTIONS = {"pattern":"核对异常日志与比较依据", "device": "核对设备与作业分配", "domain": "核对共享域", "log": "核对日志引用",
           "narrow": "缩小异常节点日志窗口", "baseline": "核对基线"}


def select_model(facts, cap, timeout):
    """Optional administrator-provided chat endpoint. Only counts and action names leave the service."""
    url = os.environ["SRE_INSPECTION_MODEL_URL"]
    target = urlsplit(url)
    if (not target.hostname or target.username or target.query or target.fragment
            or not (target.scheme == "https" or (target.scheme == "http" and target.hostname in ("127.0.0.1", "::1")))):
        raise ValueError("invalid selector endpoint")
    body = dict(model=os.environ["SRE_INSPECTION_MODEL"], max_tokens=cap, temperature=0,
                messages=[dict(role="system", content="Select one remaining action to corroborate training slowdown. "
                               "device=allocation, domain=switch, log=existing event, pattern=log finding, narrow=focused log search, "
                               "baseline=peer comparison. Return only an available action or stop."),
                          dict(role="user", content=json.dumps(facts))])
    headers = {"Content-Type": "application/json"}
    if token := os.getenv("SRE_INSPECTION_MODEL_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    with build_opener(batch.NoRedirect()).open(Request(url, batch.encode(body), headers), timeout=timeout) as res:
        payload = res.read(16385)
    if len(payload) > 16384:
        raise ValueError("selector response too large")
    data = json.loads(payload)
    return data["choices"][0]["message"]["content"].strip(), data["usage"]["total_tokens"]


def run(db, task, item, request, summary, deadline, fetch, budget, used, namespace, selector, log_checks=None):
    cfg, plan = item["workflow"], item["plan"]
    job = summary.get("workload")
    example = next(iter(summary["examples"]), {})
    device = job["member_event_ref"] if job else example.get("event_ref")
    position = job["member_event_position"] if job else 0
    domain = summary.get("domain_example", {}).get("ref")
    log = summary.get("log_evidence", {}).get("example_ref")
    baseline = next(iter(summary.get("baseline", {}).get("examples", [])), {}).get("ref")
    remaining = {k: v for k, v in (("device", device), ("domain", domain), ("log", log), ("baseline", baseline)) if v}
    if log_checks:
        pick = next((log_checks["examples"][k] for k in ("unmatched", "matched", "unknown")
                     if k in log_checks["examples"]), None)
        if pick is not None:
            remaining["pattern"] = "log-checks"
    result = dict(source=summary["source"], trigger=(request or {}).get("trigger", "fixed"), symptom=(request or {}).get("symptom", "登记巡检"),
                  steps=[], tokens=0, budget=cfg["token_budget"], stop="complete",
                  mode="model" if cfg.get("model_selector") else "rules",
                  signal_nodes=summary["signal_nodes"], coverage=summary["coverage"])
    if summary.get("policy"):
        result["policy"] = summary["policy"]
    if job:
        result.update(job_name=cfg["job_name"], attempt_id=job["attempt_id"], member_nodes=job["member_signal_nodes"],
                      history_incomplete=bool(job["gaps"] or job["incomplete_segments"]))
        result["other_marks"] = job["marks"].get("other_device", 0)
    if not remaining and (summary["coverage"] == "partial" or (log_checks and log_checks["coverage"] == "partial")):
        result["stop"] = "no_gain"
    if time.monotonic() >= deadline:
        result["stop"] = "deadline"
    while remaining:
        if time.monotonic() >= deadline:
            result["stop"] = "deadline"
            break
        if len(result["steps"]) >= cfg["max_steps"]:
            result["stop"] = "step_limit"
            break
        facts = dict(actions=list(remaining), coverage=summary["coverage"], device_nodes=summary["signal_nodes"],
                     shared_switches=summary["shared_switches"], matched=result.get("member_nodes"),
                     checked=[step["action"] for step in result["steps"]])
        # No context replay. Reserve UTF-8 bytes plus instructions/framing and output before each model call.
        reserve = len(batch.encode(facts)) + (512 if cfg.get("model_selector") else 0)
        if result["tokens"] + reserve > cfg["token_budget"]:
            result["stop"] = "token_budget"
            break
        action = next(iter(remaining))
        result["tokens"] += reserve
        if cfg.get("model_selector"):
            try:
                action, spent = (selector or select_model)(facts, 16, min(5, max(.001, deadline-time.monotonic())))
                if type(spent) is not int or spent <= 0:
                    raise ValueError("selector did not report usage")
                result["tokens"] += spent - reserve
                if result["tokens"] > cfg["token_budget"]:
                    result["stop"] = "token_budget"
                    break
                if action not in [*remaining, "stop"]:
                    raise ValueError("invalid action")
            except Exception:
                result["stop"] = "selector_error"
                break
            if action == "stop":
                result["stop"] = "model_stop"
                break
        if time.monotonic() >= deadline:
            result["stop"] = "deadline"
            break
        ref = remaining.pop(action)
        step = dict(action=action, ref=ref)
        result["steps"].append(step)
        if action == "pattern":
            evidence = log_scan.evidence(db, task, pick)["evidence"]
            step.update(position=pick, entity=evidence["target"]["uid"], rule=evidence["rule"],
                        decision=evidence["decision"])
            continue
        if action == "narrow":
            if used["es"] >= budget.es_requests:
                result["stop"] = "source_budget"
                break
            start = max(plan["start_ms"], result["time_ms"]-5000)
            end = min(plan["end_ms"], result["time_ms"]+5000)
            scope = dict(plan, start_ms=start, end_ms=end, namespace=namespace)
            if "site_mapping" in item:
                scope["_site"] = item["site_mapping"]
            logs = batch.read_logs(scope, "node_uid", [dict(node_uid=result["node"])], fetch, deadline)
            step.update(status=logs["query_status"], start_ms=start, end_ms=end)
            known = set()
            for (data,) in db.execute("SELECT data FROM inspection_details WHERE job=? AND ref LIKE 'es-%'", (task,)):
                known.update(e["id"] for e in json.loads(data)["logs"]["events"])
            ids = [e["id"] for e in logs["events"] if e["id"] not in known and len(e["id"].encode()) <= 128]
            if time.monotonic() >= deadline:
                result["stop"] = "deadline"
                break
            if ids:
                step["record"] = ids[0]
            else:
                result["stop"] = "no_gain"
                break
            continue
        stored = db.execute("SELECT data FROM inspection_details WHERE job=? AND ref=?", (task, ref)).fetchone()
        if not stored:
            result["stop"] = "no_gain"
            break
        detail = json.loads(stored["data"])
        if action == "device":
            mark = detail["evidence"][position]
            result.update(metric=mark["metric"], node=detail["node_uid"], time_ms=detail["timestamp_ms"],
                          verified=mark["query_status"] == "complete")
            if job:
                result["rank"] = mark["allocation"]["rank"]
            lookup = detail.get("log_lookup") or {}
            if lookup.get("ref") and "log" not in facts["checked"]:
                remaining["log"] = lookup["ref"]
            if (any(v for k, v in summary["queries"]["es"].items() if k != "complete")
                    and ("nightingale" not in item or "es" in item["nightingale"])
                    and item.get("site_mapping", {}).get("logs", True) is not None):
                remaining["narrow"] = ref
        elif action == "domain":
            result["shared"] = detail["status"] == "shared_evidence"
        elif action == "log":
            step["kind"] = detail["kind"]
            if detail["evidence"] and detail["kind"] == "log_context":
                step["event_ref"] = detail["evidence"][0]["ref"]
        elif action == "baseline":
            step["node"] = detail.get("node_uid")
        if time.monotonic() >= deadline:
            result["stop"] = "deadline"
            break
    result["impact"] = "unconfirmed"
    result["candidate"] = "unresolved"
    if result.get("verified"):
        result["candidate"] = {rules.NETWORK: "network_health", rules.CHIP: "chip_health"}.get(
            result["metric"], "device_error_increment")
    elif result.get("shared") and not job:
        result["candidate"] = "shared_domain"
    if result["candidate"] == "unresolved" and any(s["action"] == "pattern" for s in result["steps"]):
        result["candidate"] = "log_finding"
    return result


def narrative(d):
    lines = [f'症状或触发原因　{d["symptom"]}', f'巡检范围内有直接设备信号的主机 {d["signal_nodes"]} 台。']
    if "member_nodes" in d:
        lines.append(f'作业 {d["job_name"]} · 尝试 {d["attempt_id"]} · 分配设备有信号的节点 {d["member_nodes"]} 台。')
        if d["other_marks"]:
            lines.append(f'反证　{d["other_marks"]} 个信号点位于当时未分配给该尝试的设备，不能直接归给该作业。')
        if d["history_incomplete"]:
            lines.append("成员历史不完整，未匹配的信号不能排除影响。")
    if "log_scan" in d:
        counts = d["log_scan"]["decisions"]
        if counts.get("signal") or counts.get("candidate"):
            lines.append("有日志异常线索。按引用核对首次发生、恢复时刻及请求量，不能据此单独认定故障原因。")
    if "policy" in d:
        p = d["policy"]
        if p["counts"].get("candidate"):
            lines.append("存在现场阈值候选。请核对策略版本、采样连续性和设备规格。")
        if p["shared_storage_windows"]:
            lines.append("多台主机读延迟同时越过阈值并指向同一存储后端，请核对后端服务耗时与实际读取负载。")
    if "metric" in d:
        kind = {rules.NETWORK: "网络健康状态异常", rules.CHIP: "芯片健康状态异常"}.get(d["metric"], "设备错误计数增加")
        lines.append(f'候选线索　{d["node"]} 在 {d["time_ms"]} 毫秒时出现{kind}，指标 {d["metric"]}。')
        if not d["verified"]:
            lines.append("该查询完整性未核实，只保留线索。")
        lines.append("复核该时段的训练耗时、设备事件与恢复时间，确认异常是否先于变慢并持续重合。")
    elif d["candidate"] != "log_finding":
        lines.append("尚未核实可归入本次调查的单机线索。优先复核未查对象、分配历史和同期日志。")
    if any(step["action"] == "baseline" for step in d["steps"]):
        lines.append("存在基线偏移候选，请核对同角色负载和历史可比性。")
    if d.get("shared"):
        lines.append("存在共享网络域旁证，复核接入端口和其他作业影响，不能据此认定交换机故障。")
    if d["coverage"] == "partial":
        lines.append("部分数据未覆盖，不能排除遗漏的故障。")
    lines.append("影响未决。设备信号或资源重合本身无法证明训练性能受损。")
    for step in d["steps"]:
        if step["action"] == "pattern":
            lines.append(f'日志证据　{step["entity"]} · {step["rule"]} · {step["ref"]} #{step["position"]}')
            continue
        lines.append(f'{ACTIONS[step["action"]]} · {step["ref"]} ' +
                     (f'日志 {step.get("record", "无新增引用")} · {step["status"]}' if "status" in step else ""))
    lines.append(f'停止原因　{STOP[d["stop"]]} · 补证预算使用 {d["tokens"]} / {d["budget"]}，规则模式为保守估算。')
    return lines
