"""Generate the offline ownership/inputs matrix from the production and lab registries."""
from collections import Counter
from html import escape
from pathlib import Path

from ..src import related_checks, rules, service, vendor_rules
from ..src.domains.registry import Router, SWITCH
from ..src.inspection_catalog import catalog

BASE = Path(__file__).resolve().parents[1]


def table(headers, rows):
    return ("<table><thead><tr>"+"".join(f"<th>{h}</th>" for h in headers)+"</tr></thead><tbody>\n"
            +"\n".join("<tr>"+"".join("<td>"+escape(str(v))+"</td>" for v in row)+"</tr>" for row in rows)
            +"\n</tbody></table>")


def matrix():
    router = Router({"plan":{}})
    metrics, sources, checks = [], {}, []
    for entry in catalog():
        name = entry.name
        owner = "按交换机身份" if entry.scope in SWITCH else router.metric(name, {}).title
        needs = "现场映射、有效样本与时间窗"
        if name in rules.RATIOS:
            needs = rules.RATIOS[name][0]+" 同步增量，缺失时比值未决"
        elif name in rules.OPTICAL:
            needs = rules.PRESENT+" 模块在位证据"
        elif name == vendor_rules.FREQ:
            needs = "活跃负载；厂商配置还需同卡温度、功耗和频率基准"
        elif name in rules.ERRORS:
            needs = "连续有效计数，复位或断档不能推断增量"
        elif name in rules.HEALTH:
            needs = "健康枚举及极性已核对"
        metrics.append((owner, entry.scope, name, needs, entry.rule))
    for filename in ("log-incident","joint-incident","a3-log-incident","extended-logs"):
        for item,*_ in service.registry(BASE/"examples"/(filename+".json"), "training").values():
            for src in item["log_scan"]["sources"]:
                for r in src["rules"]:
                    owner = ("按交换机身份" if src["scope"] in ("switch","port") else
                             router.log(src["name"],r["id"],src["scope"],"").title)
                    needs = {"recovery":"只记恢复", "signal":"匹配来源、动作及对象", "frequency":"请求分母、历史、同类对象"}[r["mode"]]
                    if "code" in r["match"]:
                        needs += "、码族及版本"
                    row = (owner, src["name"],r["id"],src["scope"],needs)
                    if sources.setdefault(r["id"],row) != row:
                        raise ValueError("inconsistent log ownership")
    for dims,a,da,b,db,text in related_checks.PAIRS:
        checks.append((" + ".join(dims),f"{a} ({da})",f"{b} ({db})",text))
    return sorted(metrics), sorted(sources.values()), checks


def render():
    metrics, logs, checks = matrix()
    counts = Counter(row[0] for row in metrics)
    by_log = Counter(row[0] for row in logs)
    rows = [(k,counts[k],by_log[k]) for k in sorted(counts.keys()|by_log.keys())]
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>八领域归属与依赖矩阵</title><style>body{{font:16px/1.65 system-ui;margin:auto;max-width:1220px;padding:4vw;color:#163449}}table{{border-collapse:collapse;width:100%;table-layout:fixed}}th,td{{border:1px solid #cfdee4;text-align:left;padding:10px;overflow-wrap:anywhere;vertical-align:top}}th{{background:#e8f2f1;position:sticky;top:0}}a{{color:#006858}}@media(max-width:720px){{div{{overflow:auto}}table{{min-width:850px}}}}</style>
<nav><a href="domain-refactor.html">重构方案</a> · <a href="#metrics">指标</a> · <a href="#logs">日志</a> · <a href="#pairs">交叉复核</a></nav>
<h1>领域归属与依赖矩阵</h1><p>夜莺 9.4.0 · {len(metrics)} 个指标目录项、{len(logs)} 条日志规则、{len(checks)} 组交叉检查。每个对象指标对只归属一处，通用交换字段按台账中的 RoCE 或灵衢身份分派。缺身份单列待核实，不凭名称猜测现场设备。表中为默认归属，现场日志源可显式指定。</p>
<div>{table(("归属","指标目录项","日志规则"),rows)}</div>
<h2 id="metrics">指标与必要条件</h2><p>缺失输入时相关判据未决，完整独立信号仍保留。站点策略、跨窗比较和厂商规则的完整配置见<a href="../../../docs/system/ascend-sre-brief.html#appendix">规则附录</a>。</p>
<div>{table(("领域","作用域","标准指标","输入条件","判定说明"),metrics)}</div>
<h2 id="logs">日志与事件</h2><p>未接入、未送达、截断与无命中分别处理。混合来源按规则分派。日志规则来自四份演示登记，合成代码不能直接套用客户版本。</p>
<div>{table(("领域","来源","规则 ID","作用域","输入条件"),logs)}</div>
<h2 id="pairs">交叉复核</h2><p>两侧证据方向均匹配且在同一对象的时间区间重叠时才给出复核提示。缺少一侧时不生成关联，已有单侧结果仍然保留，不增加新故障数。</p>
<div>{table(("关联键","输入一","输入二","复核提示"),checks)}</div></html>"""


if __name__=="__main__":
    (BASE/"docs/domain-matrix.html").write_text(render())
