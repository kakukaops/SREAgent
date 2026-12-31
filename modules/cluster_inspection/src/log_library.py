"""Version-qualified selectors for normalized events, sourced in lab/fault_knowledge.py."""
from .batch import ID

# Code, object, manually reviewed interpretation, required qualification.
SWITCH_CODES = [
    ("交换机活动告警", "081300BC", "交换端口", "CRC 错误快速增长", "需端口与对端标识。材料示例里的 1,000 不能当默认阈值。", 497),
    ("交换机活动告警", "F10509", "交换端口", "端口降 Lane", "核对附加码及端点类型。同值插件策略可能不同，见下方反例。", 502),
    ("交换机活动告警", "8130059", "光链路", "光链路 LOS 告警", "必须读取原因、收发方向与告警清除状态。原文保留七位十六进制。", 507),
]

# The family is part of the key. Keep leading zeroes and the seven-digit LOS code.
FAMILIES = {
    "switch.active": ("port","SWITCH",{row[1]:row[3] for row in SWITCH_CODES}),
}
RETRIES = {"network-retry":"node","storage-read-retry":"node","hccl-retry":"pod","data-read-retry":"pod"}


def expand(source):
    """Expand only explicitly selected sets before validation and fingerprinting."""
    if not isinstance(source,dict) or "library" not in source:
        return source
    spec = source["library"]
    if not isinstance(spec,dict) or not isinstance(spec.get("name"),str):
        raise ValueError("missing log rule library")
    name = spec["name"]
    if name in FAMILIES:
        scope,component,codes = FAMILIES[name]
        version = spec.get("product_version")
        if (set(spec)!={"name","product_version"} or not isinstance(version,str)
                or not ID.fullmatch(version) or source.get("scope")!=scope):
            raise ValueError("code family requires exact product version and object type")
        generated = [dict(id=name+"-"+code,mode="signal",
                          match=dict(component=component,code_family=name,product_version=version,
                                     action="raise",code="0x"+code)) for code in codes]
    elif name in RETRIES:
        if (set(spec)!={"name","rate"} or source.get("scope")!=RETRIES[name]
                or not isinstance(spec["rate"],dict) or not isinstance(source.get("history_offsets_ms"),list)
                or type(spec["rate"].get("min_history")) is not int
                or len(source["history_offsets_ms"])<spec["rate"]["min_history"]):
            raise ValueError("retry comparison requires registered rates, scope and history")
        generated = [dict(id=name,mode="frequency",match=dict(template=name,action="retry"),rate=spec["rate"])]
    else:
        raise ValueError("unknown log rule library")
    if not isinstance(source.get("rules",[]),list):
        raise ValueError("expected explicit rule list")
    return dict({k:v for k,v in source.items() if k!="library"}, rules=source.get("rules",[])+generated)
