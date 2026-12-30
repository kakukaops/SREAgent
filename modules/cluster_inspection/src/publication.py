"""Local operator UI backing store. One server-selected registry per installation."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
import time

from . import service, references, policy, rules, batch, baseline, rule_library as lib, catalog_checks as checks
from .inspection_catalog import catalog


def version(text):
    return hashlib.sha256(text.encode()).hexdigest()


OPS = {"gt": ">", "ge": "≥", "lt": "<", "le": "≤", "ne": "≠"}


def describe(name, threshold):
    n = threshold["consecutive"]
    basis = "末尾读数" if n == 1 else f"末尾连续 {n} 点均"
    if name in policy.DELTAS | policy.HOST_DELTAS | policy.COUNTS:
        basis = "窗口增量"
    elif name in rules.PRESSURE:
        basis = "等待占比"
    elif name in rules.THROUGHPUT:
        basis = "字节速率 (B/s)"
    elif name == rules.HBM_USED:
        basis += " · 已用占比 (%)"
    elif name in rules.RATIOS:
        basis = {rules.CFS: "限流比例", rules.READ_TIME:"平均读时延 (秒)",
                 lib.WRITE_TIME:"平均写时延 (秒)", rules.RETRIES:"每发送包重传次数"}[name]
    return f'{basis} {OPS[threshold["op"]]} {threshold["limit"]:g}'


def library_rows():
    """Operator view of the same predicates used for execution, not demo thresholds."""
    for field in catalog():
        name = field.name
        default = policy.BUILTIN.get(name)
        if name in rules.HEALTH:
            source, detail = "内置信号", "健康码标准化后，窗口内出现 0"
        elif name in rules.ERRORS:
            source, detail = "内置信号", "有效计数增量 > 0，排除回退与断采"
        elif default:
            source, detail = "内置候选", describe(name, default)
        elif name in checks.CHECKS:
            source, detail = checks.describe(name)
            if source == "窗内变化":
                points = 24 if checks.CHECKS[name].method.startswith(("rate_", "ratio_", "cpu")) else 23
                detail += f" · 至少 {points} 个有效点，前 20 点作参考，后续连续 3 点同向越界"
            if name in baseline.DIRECTION:
                detail += " · 有登记基线时采用双侧判据"
        elif name in rules.DENOMINATORS or name == batch.ERROR_CODE:
            source, detail = "辅助证据", "作为分母或事件引用"
        else:
            raise ValueError("missing inspection rule: "+name)
        if references.method(name):
            detail += " · 支持按登记范围自动查询历史与同组比较"
        if name == lib.FREQUENCY:
            detail += " · 可选 FaultDiag v26.2.0 活跃低频四点检查"
        yield dict(access=field.status,metric=name, title=lib.NPU_TITLES.get(field.title.split(" · ")[0], field.title.split(" · ")[-1]), group=field.group, scope=field.scope,
                   source=source, definition=detail, note=field.rule, origin=field.source,
                   threshold=name in policy.SUPPORTED, default=default)


def effective_rules(raw, item, site):
    plan = item["plan"]
    params = plan.get("policy", {}).get("thresholds", {})
    overrides = raw.get("policy", {}).get("thresholds", {})
    comparison = plan.get("baseline", {}).get("minimum_change", {})
    names = sorted({name for group in plan["groups"] for name in group["metrics"]})
    mapping = item.get("site_mapping")
    result = {}
    for name in names:
        if plan["source"] == "customer_observed" and batch.METRICS[name].status in {"仅模拟", "需现场映射"} and (
                name in checks.DERIVED or not mapping or name not in mapping["metrics"] or
                mapping["metrics"][name]["name"].startswith("sre_sim_")):
            source, detail = "待映射", "仅用于回放" if name in checks.DERIVED else "需要核实并映射到客户实际字段"
        elif mapping and name not in mapping["metrics"]:
            source, detail = "待映射", "缺少现场指标名，跳过查询"
        elif name in params:
            source = "计划例外" if name in overrides else "现场通用" if name in site else "内置候选"
            detail = describe(name, params[name])
            if name == lib.FREQUENCY and not plan.get("baseline"):
                source, detail = "待补证", "频率阈值需要已核验活跃负载和有效绑定"
            if name in comparison:
                detail += " · 同时检查双基线"
        elif name in comparison:
            source, detail = "双基线", "历史和同伴持续偏离，最小变化量 " + str(comparison[name])
        elif name in policy.BUILTIN or name in site:
            source, detail = "待补证", "计划缺少允许的最大采样间隔 max_gap_ms"
        elif name in rules.HEALTH | rules.ERRORS:
            source, detail = "内置信号", "健康码异常" if name in rules.HEALTH else "错误计数新增"
        elif (name == rules.TX_PACKETS and rules.RETRIES in names) or name in checks.SUPPORT or name in batch.CODE_FIELDS or (
                name == rules.HBM_TOTAL and rules.HBM_USED in params):
            source, detail = "辅助证据", "仅用于计算或事件核对"
        else:
            source, detail = checks.describe(name)
            if not plan.get("max_gap_ms"):
                source, detail = "待补证", "缺少最大采样间隔 max_gap_ms"
            elif name == checks.LAST_STEP and not plan.get("progress_limit_ms"):
                source, detail = "待补证", "需要作业进度时限 progress_limit_ms"
            elif name == lib.FREQUENCY and checks.UTIL not in names:
                source, detail = "待补证", "需活跃负载或已登记的设备复核条件"
        if name == lib.FREQUENCY and "faultdiag" in plan and source != "待映射":
            if source == "待补证":
                source, detail = "厂商适配", "FD-NPU-01 · 活跃低频连续 4 点，核对同段温度"
            else:
                detail += " · 另查 FD-NPU-01"
        if any(g["metric"]==name for g in plan.get("reference_groups", [])):
            detail += " · 已登记对象另查历史和同组偏离"
        result[name] = dict(source=source, definition=detail)
    return result


class Publication:
    def __init__(self, directory, namespace):
        self.root = Path(directory).resolve(strict=True)
        self.path = self.root / "registry.json"
        self.namespace = namespace
        self.database = self.root / ".releases.sqlite"
        os.close(os.open(self.database, os.O_CREAT | os.O_RDWR, 0o600))
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS versions (revision TEXT PRIMARY KEY, content TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS changes (at INTEGER, previous TEXT, revision TEXT, reason TEXT);
            """)

    def validate(self, content):
        try:
            config = json.loads(content, object_pairs_hook=service._unique_fields)
            if not isinstance(config["plans"], list):
                raise ValueError("invalid plans")
            plans = service.validate_registry(config, self.namespace)
        except (TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
            raise ValueError("登记结构或字段类型错误") from exc
        preview = []
        raw = {x["plan"]["inspection_id"]: x["plan"] for x in config["plans"]}
        site = config.get("site_policy", {}).get("thresholds", {})
        for pid, (item, _, _, requests, coverage) in plans.items():
            limits = service.fleet.Budget(**item["budget"])
            spec = item["plan"].get("policy", {})
            preview.append(dict(plan=pid, users=item["users"], source=item["plan"]["source"],
                                datasource=item.get("nightingale",item.get("workflow", {}).get("datasource", "default")),
                                effective=effective_rules(raw[pid], item, site),
                                metrics=requests["prom"], logs=requests["es"], caps=[limits.prom_requests, limits.es_requests],
                                policy=spec.get("revision"), thresholds=len(spec.get("thresholds", {})),
                                knowledge=len(spec.get("knowledge", [])), coverage=coverage))
        return preview

    def request(self, action, data):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self.path.is_symlink():
                raise PermissionError("invalid registry path")
            current = self.path.read_text() if self.path.exists() else json.dumps(dict(namespace=self.namespace, plans=[]))
            base = version(current)
            if action == "inspection-read":
                revision = data.get("revision", base)
                if revision == base:
                    content = current
                else:
                    row = db.execute("SELECT content FROM versions WHERE revision=?", (revision,)).fetchone()
                    if not row:
                        raise ValueError("此版本不存在")
                    content = row[0]
                changes = db.execute("SELECT at,previous,revision,reason FROM changes ORDER BY rowid DESC LIMIT 50")
                return dict(base=base, content=content, changes=list(changes), library=list(library_rows()), library_version=policy.LIBRARY_VERSION)
            if data.get("base") != base:
                raise FileExistsError("当前登记已变化，请重新读取并核对差异")
            content = data.get("content")
            if not isinstance(content, str) or len(content.encode()) > 12 * 1024**2:
                raise ValueError("需提供不超过 12 MiB 的登记内容")
            preview = self.validate(content)
            old, new = json.loads(current), json.loads(content)
            prior, site = old.get("site_policy"), new.get("site_policy")
            if prior and site and prior != site and prior["revision"] == site["revision"]:
                raise ValueError("现场通用阈值已修改，请更新通用策略版本")
            old_plans = {entry["plan"]["inspection_id"]: entry for entry in old["plans"]}
            for entry in new["plans"]:
                spec = entry["plan"].get("policy")
                previous = old_plans.get(entry["plan"]["inspection_id"], {})
                prior_scan, scan = previous.get("log_scan"), entry.get("log_scan")
                if scan and prior_scan and scan != prior_scan and scan["revision"] == prior_scan["revision"]:
                    raise ValueError("日志规则或来源已修改，请更新 log_scan.revision")
                old = previous.get("plan", {}).get("policy")
                if old and spec and old != spec and old["revision"] == spec["revision"]:
                    raise ValueError("策略内容已修改，请更新策略版本")
            revision = version(content)
            if action == "inspection-preview":
                return dict(revision=revision, preview=preview)
            reason = data.get("reason")
            if (action != "inspection-publish" or data.get("revision") != revision or revision == base
                    or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 160):
                raise ValueError("请预检变更并填写发布说明")
            db.executemany("INSERT OR IGNORE INTO versions VALUES (?,?)", [(base, current), (revision, content)])
            db.execute("INSERT INTO changes VALUES (?,?,?,?)", (int(time.time()), base, revision, reason))
            with NamedTemporaryFile(dir=self.root, mode="w", delete=False) as tmp:
                try:
                    tmp.write(content)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, self.path)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
            return dict(base=revision)
