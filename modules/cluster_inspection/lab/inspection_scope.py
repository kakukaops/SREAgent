"""Update the offline brief's development inventory from an explicit file manifest."""
import ast
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
MOD = BASE.parent
BRIEF = MOD.parent / "docs/system/ascend-sre-brief.html"
START = "<!-- BEGIN INSPECTION SCOPE -->"
END = "<!-- END INSPECTION SCOPE -->"

CORE = [
    ("任务管理", "service workflow publication",
     "计划校验与发布、事故窗口解析、作业重名消歧、任务去重与并发控制、进度和历史回查"),
    ("资产与作业归属", "inventory history workload coverage_check",
     "库存对账、历史分配快照、按时段匹配作业成员、缺测对象核对"),
    ("数据源与现场适配", "nightingale query_contract site_mapping site_assist preflight",
     "夜莺代理查询、指标与标签映射、日志字段适配、现场采样核对、请求预算预检"),
    ("领域编排与降级", "domains", "领域能力配置、按身份分派、查询配额与超时控制、故障隔离、领域覆盖对账"),
    ("批量取证与告警", "batch fleet alerts",
     "分批扫描、查询限额与重试、活动及历史告警检索、告警去重与覆盖核验"),
    ("指标判定", "a3_scope inspection_catalog catalog_checks rules rule_library policy vendor_rules metric_audit baseline references",
     "指标适用性检查、内置判据、现场阈值覆盖、厂商条件判定、窗内变化检测、历史及同类基线比较、逐项判定台账"),
    ("日志判定", "log_evidence log_library log_scan",
     "模式与故障码匹配、投递完整性检查、事件去重与恢复识别、异常频率比较"),
    ("联合诊断与报告", "brief events investigation joint related_checks evidence_pages report",
     "事件与共享域关联、跨指标交叉复核、按预算补查、按对象汇总证据、证据分页回查、离线报告导出"),
    ("训练中断与专项工具", "diagnostics mindcluster clusterops",
     "Kubernetes 作业与事件查询、MindCluster 拓扑读取、失败 Pod 核实、专项诊断提交与回查"),
]
SUPPORT = [
    ("夜莺 AI 巡检交互", ["assistant/src/nightingale/sre_inspection_progress.go"],
     "原生巡检卡、可配置进度跟踪、完成后自动解读"),
    ("巡检配置与展示", ["admin/src/admin_ui/"+n for n in (
        "inspection.html", "inspection.js", "inspection.css", "inspection-results.html", "inspection-results.js")]
     + ["topology/src/n9e_inspection_dashboard.py", "topology/src/n9e_scale.py"],
     "巡检配置预览、模拟结果查看、巡检大盘生成与发布"),
    ("A3 巡检模拟", ["simulation/src/"+n+".py" for n in (
        "inspection_data", "inspection_fabric", "inspection_live", "inspection_results", "inspect_live", "assistant_registry")],
     "千卡模拟拓扑、指标与日志生成、手动故障注入、模拟计划登记与回放"),
]


def sources(folder):
    return sorted(p for p in (BASE / folder).rglob("*") if p.suffix in {".py", ".go"} and p.stat().st_size)


def measure(paths):
    lines = [line for p in paths for line in p.read_text().splitlines()]
    return len(paths), len(lines), sum(bool(line.strip()) for line in lines)


def table(headers, rows):
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = []
    for row in rows:
        cells = "".join(f'<td data-label="{h}">{v}</td>' for h, v in zip(headers, row, strict=True))
        body.append(f"<tr>{cells}</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>" + "\n".join(body) + "</tbody></table>"


def render():
    core, support, features, rows, details = [], [], set(), [], []
    extra = [MOD / path for path in (
        "assistant/tests/test_welcome_cards.py", "simulation/tests/test_inspection_coverage.py",
        "simulation/tests/test_inspection_live.py", "topology/tests/test_inspection_dashboard.py")]
    tests = sources("tests") + extra
    lab = sources("lab") + [BASE / "src/render_catalog.py"]
    for name, spec, text in CORE + SUPPORT:
        if isinstance(spec, str):
            paths = sources("src/domains") if spec == "domains" else [BASE / "src" / (stem + ".py") for stem in spec.split()]
            core.extend(paths)
        else:
            paths = [MOD / f for f in spec]
            support.extend(paths)
        items = text.split("、")
        if features.intersection(items) or len(set(items)) != len(items):
            raise ValueError("duplicate feature")
        features.update(items)
        rows.append((name, len(items), text, f"{measure(paths)[1]:,}"))
        names = "，".join(str(p.relative_to(MOD)) for p in paths)
        details.append(f"<p><b>{name}</b>　<code>{names}</code></p>")
    if set(sources("src")) != set(core + [lab[-1]]):
        raise ValueError("classify new inspection sources before refreshing")
    files = core + support + tests + lab
    if len(set(files)) != len(files):
        raise ValueError("file assigned twice")
    cases = sum(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
                for p in tests for node in ast.walk(ast.parse(p.read_text())))
    counts = []
    for label, paths in (("巡检核心", core), ("专用配套", support), ("实现小计", core + support),
                         ("自动化测试", tests), ("实验、验收及文档生成工具", lab), ("全部统计文件", files)):
        counts.append((label, *(f"{n:,}" for n in measure(paths))))
    core_count = sum(len(t.split("、")) for _, _, t in CORE)
    return f"""{START}
<section id="inspection-scope">
<p class="kicker">附录　/　模块一 · 开发工作量　2026-12-29</p>
<h2>集群智能巡检开发规模</h2>
<p>按可独立验证的功能归类，巡检包含 <b>{len(rows)} 个功能模块、{len(features)} 项特性</b>。其中 {len(CORE)} 个核心模块提供 {core_count} 项特性，另有 {len(SUPPORT)} 个配套模块负责夜莺交互、管理展示和模拟验证。</p>
<aside><b>实现代码 {measure(core + support)[1]:,} 行</b>，其中巡检核心 {measure(core)[1]:,} 行，专用配套 {measure(support)[1]:,} 行。另有 {measure(tests)[1]:,} 行自动化测试，包含 {cases} 个 Python 测试函数或方法。代码量反映当前源码规模，无法据此推算投入人天。</aside>
<h3>功能分解</h3>
{table(("功能模块","特性数","已实现的功能","物理行数"),rows)}
<p>前 {len(CORE)} 项为核心模块，最后三项为配套。每项特性按表内一个可验证行为计数，使用顿号分隔。162 个指标目录项、55 条日志规则和两张预设卡均不逐项叠加。源码实现、合成回放和现场验收的边界见<a href="#p5">本地验证说明</a>。</p>
<h3>代码量与统计边界</h3>
{table(("类别","文件数","物理行数","非空行数"),counts)}
<p>按工作区快照统计。物理行含注释和空行，非空行仍含注释。实现小计为前两行之和，合计时每个文件只计一次。实验、验收和生成工具单列。排除灰障定界、上游夜莺、通用工具桥等共享文件、依赖、配置、数据、Skill 文本、生成报告和归档。专用前端源码计入配套。共享文件中的巡检改动未拆分计行，统计范围偏保守。</p>
<details><summary>展开文件清单与复算方式</summary>
<p>以下路径相对 modules。测试统计 cluster_inspection/tests 及下列四个专用测试文件。实验工具包含 cluster_inspection/lab 和 src/render_catalog.py。目录扫描只计非空 Python 和 Go 文件。</p>
{"".join(details)}
<p>专用测试　<code>{"，".join(str(p.relative_to(MOD)) for p in extra)}</code></p>
<p>从仓库根目录执行下列命令刷新本附录。</p><pre>python3 -B -m modules.cluster_inspection.lab.inspection_scope</pre>
</details></section>
{END}"""


if __name__ == "__main__":
    text = BRIEF.read_text()
    result = render()
    if START in text:
        text = text[:text.index(START)] + result + text[text.index(END) + len(END):]
    else:
        text = text.replace("</main>", result + "\n</main>")
    BRIEF.write_text(text)
