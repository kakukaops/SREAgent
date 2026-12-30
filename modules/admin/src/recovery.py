"""Read-only recovery assessment against the original handoff and scheduler receipt."""
from dataclasses import dataclass
from math import isfinite

from modules.common.training_identity import IDENTIFIER
from modules.topology.src.training_topology import timestamp

MAX_UPDATES = 256


@dataclass(frozen=True)
class Policy:
    steps: int = 5
    step_ratio: float = 1.10
    throughput_ratio: float = .90
    max_age: int = 60
    sla_seconds: int = 0

    def __post_init__(self):
        if not (type(self.steps) is int and 2 <= self.steps <= MAX_UPDATES
                and 1 <= self.step_ratio <= 2 and 0 < self.throughput_ratio <= 1
                and type(self.max_age) is int and 1 <= self.max_age <= 3600
                and type(self.sla_seconds) is int and self.sla_seconds >= 0):
            raise ValueError("invalid recovery policy")


def instant(value):
    return timestamp(value).timestamp()


def count(value):
    return type(value) is int and 0 <= value < 10**18


def positive(value):
    return type(value) in (float, int) and isfinite(value) and value > 0


def assess(history, task_id, snapshot, now, policy):
    result = dict(required_steps=policy.steps, sla_target_s=policy.sla_seconds or None)
    try:
        status, reason = verify(history, task_id, snapshot, now, policy, result)
    except (ValueError, KeyError, TypeError, OSError, OverflowError):
        status, reason = "evidence_gap", "恢复字段缺失、类型错误或时间无效，请核对原始记录。"
    return dict(result, status=status, reason=reason, stable_verified=status == "stable")


def verify(history, task_id, data, now, policy, result):
    if len(history) != 2:
        return "pending", "待登记交接和完整执行回执。"
    original, receipt = history
    if receipt["outcome"] != "executed" or original["node_uids"] != receipt["actual_node_uids"]:
        return "incomplete", "未全部执行，请按台账核对剩余影响。"
    baseline = original.get("recovery_baseline", {})
    if not baseline.get("valid_tokens_per_s"):
        return "evidence_gap", "原交接缺少健康步有效 tokens 基线，无法比较吞吐。"
    if not data:
        return "evidence_gap", "等待可信平台发布恢复快照。"
    old = original["identity"]
    new = data["new_attempt_id"]
    if (data["source"] != "customer_observed" or data["task_id"] != task_id
            or data["operation_id"] != original["operation_id"] or data["receipt_ref"] != receipt["receipt_ref"]
            or data["old_identity"] != old or not IDENTIFIER.fullmatch(new) or new == old["attempt_id"]
            or data["checkpoint_id"] != original["proof"]["checkpoint_id"]):
        return "evidence_gap", "原单、回执、作业、运行尝试或实际加载的检查点不匹配。"
    observed = instant(data["observed_at"])
    started = instant(data["execution_started_at"])
    if not (original["recorded_at"] <= started <= receipt["recorded_at"] <= now
            and started <= observed <= now < observed + policy.max_age):
        return "evidence_gap", "快照过期或处置、回执、观测时间顺序异常。"
    result.update(new_attempt_id=new, observed_at=observed, valid_until=observed + policy.max_age)
    active = data["active_node_uids"]
    if (data["placement_complete"] is not True or not count(data["expected_node_count"])
            or not isinstance(active, list) or not active or len(active) != data["expected_node_count"]
            or not all(IDENTIFIER.fullmatch(uid) for uid in active) or len(set(active)) != len(active)):
        return "evidence_gap", "新运行的节点清单不完整或有重复。"
    remaining = sorted(set(active).intersection(original["node_uids"]))
    result.update(remaining_node_uids=remaining, active_node_count=len(active))
    if remaining:
        return "target_present", "处置目标仍参与本作业，请核对调度结果。"
    if data["refired"] is True:
        return "relapsed", "新运行期间再次触发慢步告警，请复核新运行。"
    if data["refired"] is not False or data["same_workload_verified"] is not True:
        return "evidence_gap", "负载可比性或复发情况尚未核实。"

    checkpoint, high, through = data["checkpoint_step"], data["previous_high_water"], data["through_step"]
    rows = data["updates"]
    if (not all(map(count, (checkpoint, high, through, data["replayed_updates"])))
            or high < int(old["step_id"]) or checkpoint > high or through < checkpoint
            or data["contiguous_from_checkpoint"] is not True or not isinstance(rows, list)
            or len(rows) > MAX_UPDATES or len(rows) != max(0, through - high)
            or data["replayed_updates"] != min(through, high) - checkpoint):
        return "evidence_gap", "检查点、旧进度和连续成功更新范围不一致或超出窗口。"
    result.update(checkpoint_step=checkpoint, previous_high_water=high, through_step=through,
                  rollback_steps=high - checkpoint, replayed_updates=data["replayed_updates"],
                  healthy_tokens_per_s=baseline["valid_tokens_per_s"],
                  min_tokens_per_s=baseline["valid_tokens_per_s"] * policy.throughput_ratio,
                  max_step_ms=baseline["expected_ms"] * policy.step_ratio, consecutive=0)
    if through == checkpoint:
        return "observing", "等待重启后的首次成功更新。"
    first = instant(data["first_success_at"])
    previous = instant(data["progress_start_at"])
    if not started <= previous < first <= observed:
        return "evidence_gap", "首次成功更新时间与处置记录不符。"
    if data["replayed_updates"]:
        previous = instant(data["last_replay_at"])
        if not first <= previous <= observed or (first == previous) != (data["replayed_updates"] == 1):
            return "evidence_gap", "重算时间与重算数量不一致。"
    streak = 0
    stable_at = None
    strip = []
    relapse_step = None
    for index, row in enumerate(rows, high + 1):
        completed = instant(row["completed_at"])
        if (not count(row["step"]) or row["step"] != index or row["success"] is not True
                or row["stage"] != "train" or row["config"] != baseline["config"]
                or not count(row["tokens"]) or row["tokens"] != baseline["tokens"]
                or not count(row["valid_tokens"]) or row["valid_tokens"] > row["tokens"]
                or not positive(row["duration_ms"]) or not previous < completed <= observed
                or (index == checkpoint + 1 and completed != first)):
            return "evidence_gap", "成功更新有缺口、顺序错误、负载变化或混入非训练阶段。"
        # Include stalls between updates even if the framework duration omits them.
        span_ms = max(row["duration_ms"], round((completed - previous) * 1000, 3))
        previous = completed
        rate = 1000 * row["valid_tokens"] / span_ms
        good = span_ms <= result["max_step_ms"] and rate >= result["min_tokens_per_s"]
        streak = streak + 1 if good else 0
        strip.append(dict(step=index, passed=good))
        if streak == policy.steps and stable_at is None:
            stable_at = completed
        if not good and stable_at is not None and relapse_step is None:
            relapse_step = index
    result.update(consecutive=streak, recent=strip[-24:], valid_until=previous + policy.max_age)
    if rows:
        result.update(last_tokens_per_s=rate, last_step_ms=span_ms)
    if now >= result["valid_until"]:
        return "evidence_gap", "最近一次成功更新已过期，刷新快照不能延长进度有效期。"

    t0 = instant(baseline["first_slow_at"])
    times = [t0, baseline["alert_at"], original["recorded_at"], started, first]
    if times != sorted(times) or data["first_slow_step"] != baseline["first_slow_step"]:
        return "evidence_gap", "事故首慢步或跨系统时钟无法对齐。"
    if relapse_step is not None:
        result["relapse_step"] = relapse_step
        return "relapsed", f"达到稳定窗口后第 {relapse_step} 步耗时或有效吞吐再次退化。"
    if stable_at is not None:
        times.append(stable_at)
    result["timeline"] = times
    if stable_at is not None:
        elapsed = round(stable_at - t0, 6)
        result.update(elapsed_s=elapsed, sla_met=elapsed <= policy.sla_seconds if policy.sla_seconds else None)
        return "stable", "目标已退出本作业，新增训练进度连续达标。"
    if not rows:
        return "replaying", "正在重算或刚追平旧进度，尚无新增有效更新。"
    if not streak:
        return "degraded", "本步耗时或有效吞吐未达标，连续计数清零。"
    return "observing", "继续观察新进度，连续达标步数尚不足。"
