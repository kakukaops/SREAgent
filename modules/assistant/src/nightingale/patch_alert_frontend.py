"""Extend the Nightingale 9.4 welcome card list and the existing A3 analysis action."""
import argparse
import hashlib
import json
from pathlib import Path

ACTIONS = (
    ('content:is?e("detail.ai_analysis_content_ent",{id:s.id}):e("detail.ai_analysis_content"),'
     'prefillOnly:!1,key:"troubleshooting",param:{event_id:s.id}', "m", "s"),
    ('content:r(`detail.ai_analysis_content`),prefillOnly:!1,key:`troubleshooting`,param:{event_id:c.id}',
     "e", "c"),
)
TITLES = ("训练作业连续变慢（模拟）", "A3 训练 Step 耗时异常（模拟）", "SREAgent A3 实时故障诊断")
PROMPT = (
    "先调用 load_skill 加载 training-slow-step，然后使用 get_alert_event_detail 和 "
    "analyze_fault_window 调查当前告警。请先解释告警，再展示 Skill、实际工具调用和 execution.stages。"
    "按当前事件的 attempt、Step 和触发时间取证。告警事件 ID "
)


def add_inspection_cards(source):
    """Use the stock welcome renderer and prompt sender, without touching chat input."""
    last = '{key:`create_alert`,icon:CDe,colorClassName:`text-orange-600`}'
    marker = "welcome_cards:{overview:"
    if source.count(last + "]") != 1 or source.count(marker) != 10 or "sre_a3_10" in source:
        raise ValueError("unexpected Nightingale 9.4 welcome card list or translations")
    cards, translations = [], {}
    for minutes, icon, color in ((10, "jDe", "green"), (15, "WDe", "blue")):
        key = f"sre_a3_{minutes}"
        cards.append(f'{{key:`{key}`,icon:{icon},colorClassName:`text-{color}-600`}}')
        translations[key] = {
            "title": f"{minutes} 分钟巡检",
            "description": f"A3 模拟集群 · 1024 卡 · 最近 {minutes} 分钟",
            "prompt": (f"请手动巡检模拟集群 synthetic-a3-1024 最近 {minutes} 分钟的指标和日志。"
                       f"使用 training-inspection，调用一次 start_cluster_inspection"
                       f'({{"plan_id":"a3-inspection","last_minutes":{minutes}}})。'
                       "仅限该模拟计划，不可用时停止。工具会自动跟踪进度，请等待返回，不要轮询或重新提交。完成后按巡检摘要用中文报告范围、直接异常、候选、共享域、作业关系及未查项。优先用已返回的证据，仅在影响判断时补查，最多再查 3 次，若有省略请明确说明，保留任务 ID 和时间窗；若跟踪中断，说明最后状态和任务 ID。"),
        }
    text = json.dumps(translations, ensure_ascii=False, separators=(",", ":"))[1:-1]
    return source.replace(last + "]", last + "," + ",".join(cards) + "]").replace(
        marker, "welcome_cards:{" + text + ",overview:")


def patch(site):
    matches = []
    for asset in (site / "assets").glob("index-*.js"):
        source = asset.read_text(encoding="utf-8")
        for before, title, event in ACTIONS:
            if before in source:
                matches.append((asset, source, before, title, event))
    if len(matches) != 1 or matches[0][1].count(matches[0][2]) != 1:
        raise ValueError("unexpected Nightingale frontend alert action")
    asset, source, before, title, event = matches[0]
    titles = json.dumps(TITLES, ensure_ascii=False, separators=(",", ":"))
    prompt = json.dumps(PROMPT, ensure_ascii=False)
    after = (f'content:{titles}.includes({title})?{prompt}+{event}.id+'
             f'"，原始 trigger_time（Unix 秒）："+{event}.trigger_time:' + before.removeprefix("content:"))
    source = source.replace(before, after)
    asset.write_text(add_inspection_cards(source), encoding="utf-8")
    index = site / "index.html"
    revision = hashlib.sha256(asset.read_bytes()).hexdigest()[:12]
    index.write_text(index.read_text().replace(asset.name, asset.name + "?sre=" + revision))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    patch(parser.parse_args().site)
