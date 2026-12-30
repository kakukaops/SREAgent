"""Build a network-free handoff walkthrough from the admin UI and its synthetic regression fixture."""
import json
from html import escape
from pathlib import Path

from modules.admin.tests.test_handoff import HandoffTests, NOW
from modules.admin.tests.test_recovery import example, record_execution, publish

HERE = Path(__file__).parents[1]
UI = HERE.parent / "admin/src/admin_ui"


def examples():
    fixture = HandoffTests()
    try:
        fixture.setUp()
        fixture.publish(spare_node_uids=["uid-n-51"])
        frames = {"ready": None, "capacity": fixture.view()}
        fixture.publish(identity=dict(fixture.snapshot["identity"], attempt_id="try-02"))
        frames["moved"] = fixture.view()
        fixture.publish()
        frames["ready"] = fixture.view()
        fixture.service.request("handoff-confirm", fixture.confirm)
        fixture.clock.return_value = NOW + 65
        fixture.service.request("handoff-receipt", dict(task_id=fixture.task, operation_id="OP-123",
                                operator="sre2", outcome="failed", actual_node_uids=["uid-n-17"],
                                receipt_ref="scheduler-321"))
        frames["receipt"] = fixture.view()
        snapshot = fixture.snapshot
    finally:
        fixture.doCleanups()

    fixture = HandoffTests()
    try:
        fixture.setUp()
        frames["gap"] = fixture.with_coverage_gap()
    finally:
        fixture.doCleanups()

    fixture = HandoffTests()
    try:
        fixture.setUp()
        record_execution(fixture)
        for key, n in (("replay", 0), ("single", 1), ("stable", 5), ("relapse", 6), ("throughput", 5)):
            data = example(fixture, n)
            if key in ("relapse", "throughput"):
                data["updates"][-1]["valid_tokens"] = 70
            publish(fixture, data)
            frames[key] = fixture.view()
        return frames, snapshot, example(fixture)
    finally:
        fixture.doCleanups()


def build():
    frames, snapshot, post = examples()
    template = (UI / "handoff.html").read_text()
    template = template.replace('<link rel="stylesheet" href="handoff.css">',
                                "<style>" + (UI / "handoff.css").read_text() + "</style>")
    template = template.replace('<script defer src="handoff.js"></script>', '')
    template = template.replace('<body>', '<body data-preview>').replace('href="./" id="home"', 'href="xing.html" id="home"')
    template = template.replace("返回管理后台", "诊断目录").replace("故障调查　/　SRE 交接", "P0.3 – P0.4　/　离线交互样例")
    template = template[:template.index('<section id="auth"')] + """
<section class="panel row"><label class="grow">选择回放情景
<select id="case"><option value="ready">01　双机计算退化 · 具备人工交接条件</option>
<option value="capacity">02　两台候选仅一台备机 · 暂缓交接</option>
<option value="moved">03　运行尝试已变更 · 旧审批失效</option>
<option value="receipt">04　实际只执行一台 · 记录部分失败</option>
<option value="replay">05　已追平旧进度 · 重算不计入稳定窗口</option>
<option value="single">06　仅一步好转 · 继续观察</option>
<option value="throughput">07　步耗时正常 · 有效吞吐下降</option>
<option value="stable">08　新增五步连续达标 · 核验恢复用时</option>
<option value="relapse">09　达标后再次退化 · 复发</option>
<option value="gap">10　其他四组缺证 · 保留两台复核节点，暂停交接</option></select></label>
<a href="#guide">交接接入 ↓</a><a href="#recovery-guide">恢复验收 ↓</a></section>
<p id="notice">本页采用合成样本，时钟固定在各帧的采样时刻。可切换情景核对节点、检查项和台账。页面不联网，不接受提交。</p>
""" + template[template.index('<div id="board"'):]
    guide = (HERE / "lab/handoff.tpl").read_text().replace("__SNAPSHOT__", escape(json.dumps(snapshot, indent=2)))
    guide += (HERE / "lab/recovery.tpl").read_text().replace("__RECOVERY__", escape(json.dumps(post, indent=2)))
    payload = json.dumps(frames, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    script = '<script type="application/json" id="examples">' + payload + '</script>'
    script += '<script>' + (UI / "handoff.js").read_text() + '</script>'
    return template.replace("<!-- offline-guide -->", guide).replace("</body>", script + "</body>")


if __name__ == "__main__":
    (HERE / "docs/handoff.html").write_text(build())
