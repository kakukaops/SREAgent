"""Pass the A3 workflow to the existing Nightingale AI analysis action."""
import argparse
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
    asset.write_text(source.replace(before, after), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    patch(parser.parse_args().site)
