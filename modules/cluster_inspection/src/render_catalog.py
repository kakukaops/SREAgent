"""Regenerate the offline inventory from shared metric names and inspection rules."""
from collections import Counter
from html import escape
from pathlib import Path

from .inspection_catalog import SCOPES, WINDOWS, catalog, selector
from .publication import library_rows

OUTPUT = Path(__file__).parents[1] / "docs" / "inspection-catalog.html"


def render():
    checks = list(catalog())
    totals = Counter(item.group for item in checks)
    cards = "".join(f'<span>{group} <b>{count}</b></span>' for group, count in totals.items())
    filters = "".join(f'<option>{escape(v)}</option>' for v in sorted(totals))
    sources = "".join(f'<option>{escape(v)}</option>' for v in sorted({c.status for c in checks}))
    programs = {r["metric"]:r for r in library_rows()}
    rows = []
    for item in checks:
        scope, keys = SCOPES[item.scope]
        program = programs[item.name]
        note = ""
        if item.name.endswith("_X"):
            note = "按实际编号替换 X，编号从名称解析。"
        if item.kind == "事件":
            note = "包含 npu_chip_info_error_code_X，空序列不计漏采。"
        if item.source == "A3 端口快照":
            note = "仅取采样计划内端口，快照不能认作连续实采。"
        if item.name.startswith("npu_chip_info_hccs_"):
            note += " −1 视为采集失败。"
        rows.append(f"""<tr data-group="{item.group}" data-status="{item.status}">
<td><b>{item.group} · {escape(item.title)}</b><br><small>{item.status} / {item.source}</small>
<code>{escape(selector(item))}</code>{note}</td>
<td><b>{item.scope}</b><br>{scope}<code>cluster_id,{keys}</code></td>
<td><b>{item.kind}</b> · {WINDOWS[item.kind]}<p>{escape(program["source"])} · {escape(program["definition"])}</p>{item.rule}</td>
<td>{item.follow}</td></tr>""")
    return HEAD.replace("ITEMS", str(len(checks))).replace("CARDS", cards).replace(
        "GROUPS", filters).replace("SOURCES", sources) + "\n".join(rows) + END


HEAD = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>集群巡检 · 逐项指标矩阵</title>
<style>
body{margin:auto;max-width:1480px;padding:2vw 4vw;font:16px/1.65 system-ui;color:#17344b;background:#f5f8fb}
h1,h2{line-height:1.25}h1{font-size:clamp(25px,4vw,40px)}h2{margin-top:1.6em}
a{color:#086482}nav a{margin-right:1em}header{background:#123650;color:white;padding:1.5em;border-radius:14px;margin:18px 0}
span{display:inline-block;padding:5px 10px;background:#234f68;margin:4px;border-radius:6px}span b{color:#9be7d2}
section{overflow:auto;background:white;border-radius:10px}table{width:100%;border-collapse:collapse;min-width:860px;table-layout:fixed}
th,td{text-align:left;vertical-align:top;padding:12px;border-bottom:1px solid #d8e3eb;overflow-wrap:anywhere}
th{background:#d9edf2}tr:nth-child(even){background:#f7fafb}td p{margin:.4em 0;color:#065952}
code{display:block;white-space:pre-wrap;font:14px/1.45 monospace;background:#eaf2f6;padding:6px;margin:6px 0}
small{color:#4d6378}form{position:sticky;top:0;background:#f5f8fb;padding:8px 0}select,input,button{padding:9px;max-width:100%;margin:3px;border-radius:5px;border:1px solid #96b1c2}
@media print{form{display:none}tr[hidden]{display:table-row}tr{break-inside:avoid}table{min-width:0}body,code{font-size:10px}section{overflow:visible}}
</style>
<nav><a href="index.html">模块首页</a><a href="research-status.html">进展表</a><a href="existing-capabilities.html">复用清单</a><a href="#logs">日志对照</a><a href="#matrix">逐项查询</a></nav>
<header>集群智能巡检　/　2026-12-28　/　离线设计与回放<h1>按设备核对 ITEMS 项巡检规则</h1>
<p>先确认该对象应不应该有这项指标，再判断是否采到，最后评估异常。每项展示实际规则和适用条件。原始选择器仅帮助核对，程序使用现场映射查询。条数包含模拟字段与候选项，不能当作客户已接通的指标数。<a style="color:white" href="../../../docs/system/ascend-sre-brief.html#appendix">逐项执行条件</a></p>CARDS</header>
<h2>覆盖范围如何确定</h2>
<section><table><tr><th>交换端口库存</th><th>独立采样计划</th><th>动态 CRC 结果</th><th>移除一条样本再验证</th></tr>
<tr><td>55,424 个交换侧端口</td><td>16 个计划内端口。其余 55,408 个在本例中不要求上报趋势。</td><td>16 个匹配，另 4 条对端样本在交换侧清单外。</td><td>完整返回时为 15 个有值、1 个缺测。若已截断则为 15 个有值、1 个未决。</td></tr></table></section>
<p>上例来自本地 A3 合成导出。用 selected-links.json 两端与 a3-live-ports.json 求交，不能从返回样本反推采样计划。生产须以有效期内库存、型号能力、启用配置及采样计划共同决定预期集合。设备状态和采样计划分别统计。没有库存、计划或身份映射时标记范围未知。</p>
<h2>查询与判定约定</h2>
<ol><li>从夜莺 list_datasources 确认授权数据源。用 query_prometheus 按对象标签和时间窗查原始序列，保留样本时间。下表是单对象选择器模板。替换占位符前核对标签映射。不得删除作用域标签后做无界查询。重复返回不增加覆盖数。</li>
<li>接口映射来自仓库保存的 NPU Exporter v26.2.0 对照。已有字段指交换机适配器输出，需核对型号、固件与实际入库名称。已有回放只证明样例中有该字段。仅模拟和候选接入均不可直接用于生产。所有字段默认不开启新采集。</li>
<li>身份列是归一化后的最小关联键，必要时追加端口、Die、容器或轮次。回放的 superpod、device 需用库存转换，不能直接当生产 UID。HCCS 编号依机型可为 1–7 或 2–7，光功率 Lane 按实装和接口范围展开。卡侧 mW 与交换侧 dBm 分开。不得将错误码后缀当成物理链路。</li>
<li>事故窗以告警事件时间为准。表内 5 分钟和点数是建议初值，现场按抓取间隔调整。健康窗应排除重启、保存、评估、配置和负载改变。规格线由机型与现场策略提供。缺基线仅报观测变化。累计项先确认计数口径与复位，不能把回落当作改善。比值分母无增量时标记不可计算。固定快照只比较同场景同实体的 baseline 与 incident。</li>
<li>缺测规则适用于每一行。仅对计划内、查询完整却无有效样本的常规指标标记 missing。失败为 failed、未查询为 not_queried、截断为 truncated、完整性未知为 unknown。未验证夜莺返回的截断标识时不能默认 complete。只有一个有效点只能证明样本存在。未知状态、哨兵值和错误码稀疏上报须在业务层解释，coverage_check 的有限值检查本身无法识别这些语义。</li></ol>
<h2 id="logs">联查日志与专项工具</h2>
<p>用 query_log 在同一集群、来源、作用域和事件前后各 5 分钟检索，保留原始时间、入库时间与引用。先检查时区、延迟与日志源覆盖。无命中不能单独证明无故障。</p>
<section><table><tr><th>对象与入口</th><th>检索条件</th><th>正常与异常、缺口处理</th></tr>
<tr><td>训练进程 / 训练日志</td><td>namespace、run_id、attempt_id、rank、step_id；按 phase 对齐</td><td>核实更新完成与吞吐。过滤保存、编译和评估。仅有聚合日志时只报窗口。</td></tr>
<tr><td>作业与 Pod / MindCluster、Kubernetes</td><td>get_training_context、query_k8s，按 Job UID 与 Pod UID 核实重试</td><td>核对退出、重启和调度事件。当前 RankTable 不能替代历史绑定。仅已验证的失败 Pod 可交 start_faultdiag，再用 get_faultdiag_result 核对覆盖。</td></tr>
<tr><td>设备 / CANN</td><td>sre-a3-device-evidence-v1，source_family=cann，node_uid、physical_npu、code</td><td>核实同卡错误、复位与严重度。缺卡号只报主机范围。</td></tr>
<tr><td>通信 / HCCL</td><td>同索引，source_family=hccl，component、node_uid、local_rank_info</td><td>对齐链路、通信和超时记录。单侧超时不指认对端。</td></tr>
<tr><td>交换 / VRP</td><td>同索引，source_family=vrp，switch_uid、port、code</td><td>查掉线、误码与光告警。无端口标识仅报设备。无路径证据不推断节点。</td></tr>
<tr><td>主机与存储 / 现场日志源</td><td>按 node_uid、容器、挂载、块设备与服务实例检索内核、驱动、文件系统和服务日志</td><td>核实 OOM、I/O 超时、重连、只读及后端错误。未接入则标记待核实，区分客户端与共享服务。</td></tr></table></section>
<h2 id="matrix">逐项巡检矩阵</h2>
<form onsubmit="return false"><input id="q" type="search" aria-label="搜索" placeholder="搜索名称、标签、异常或工具"><select id="g" aria-label="领域"><option value="">全部领域</option>GROUPS</select><select id="s" aria-label="来源状态"><option value="">全部来源状态</option>SOURCES</select><button type="button" id="clear">清空筛选</button> <strong id="count">ITEMS 项</strong></form>
<section><table id="checks"><thead><tr><th style="width:30%">采集工具与查询模板</th><th>适用范围与库存身份</th><th>窗口与正常、异常判据</th><th style="width:17%">异常联查</th></tr></thead><tbody>
"""

END = """</tbody></table></section>
<p>依据为仓库内 <a href="../../../docs/references/ascend/计算与设备/npu-exporter-Prometheus-接口-v26.2.0.md">NPU 接口快照</a>、<a href="../src/inspection_catalog.py">规则源</a>及<a href="existing-capabilities.html">既有实现</a>。从仓库根目录运行 python3 -m modules.cluster_inspection.src.render_catalog 重新生成。</p>
<script>
const get=id=>document.getElementById(id), rows=Array.from(document.querySelectorAll('#checks tbody tr'));
function refresh(){
  let n=0;
  for(const row of rows){
    row.hidden=!!((get('g').value && get('g').value!==row.dataset.group) ||
      (get('s').value && get('s').value!==row.dataset.status) ||
      !row.textContent.toLowerCase().includes(get('q').value.toLowerCase().trim()));
    if(!row.hidden)n++;
  }
  get('count').textContent=n+' 项';
}
for(const id of ['g','s','q'])get(id).addEventListener('input',refresh);
get('clear').onclick=()=>{for(const id of ['g','s','q'])get(id).value='';refresh()};
</script></html>
"""

if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
