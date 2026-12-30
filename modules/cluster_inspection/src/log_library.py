"""Version-qualified selectors for normalized events, sourced in lab/fault_knowledge.py."""
from .batch import ID

# Code, object, manually reviewed interpretation, required qualification.
SEL = [
    ("80E01801", "NPU / HBM", "HBM 多比特 ECC 事件", "需物理芯片、启动代次和同窗 ECC 变化。不要把同码的插件记录再计一次。"),
    ("80E18402", "NPU / HBM", "多比特 ECC，隔离行达到工具所述 64 行", "查设备代次与隔离资源。行与页不能直接换算，64 不作为通用页阈值。"),
    ("80CB800A", "NPU / AIV", "AIV 执行超时并涉及热复位", "对照复位前日志和实际执行对象。热复位不等于温度过高。"),
    ("80CB8009", "NPU / AIV", "AIV 总线访问异常", "查同 Die 事件与失败任务，不能直接定为板卡损坏。"),
    ("2800004B", "HCCS", "HCCS 断链", "核实链路编号、端口状态及计划维护。不能跳过物理映射指认对端。"),
    ("56000003", "NPU", "NPU 健康紧急告警", "综合状态，无法仅凭该码确定温度、地址或软件问题。"),
    ("56000005", "NPU", "与 NPU 连接丢失的告警", "查重启、枚举和实际设备在位状态。采集器单独掉线不能生成此码。"),
    ("56000009", "NPU", "NPU 过热关机事件", "区分历史关机与当前状态。该码不是温度预警阈值。"),
    ("2C000007", "供电", "异常下电，可能涉及系统、AI 模组或 NPU", "需事件对象和电压链路文本，如 V_1V2_DVDD_HBM02_FIX。缺字段止于供电事件。"),
    ("2C00002B", "主板供电", "上电超时，工具注明主板电压跌落场景", "复核 V_AVDD12_HVCC 和上电阶段，不能直接判外部电网故障。"),
    ("5D00001D", "供电", "54 V 上电超时或 NPU 异常掉电", "按 54V0_HAM 等标识和设备区域分支。未确认支路不定位器件。"),
    ("5D00001F", "供电", "NPU 供电异常中断", "结合 PG_54V0_HAM、V_DRMOS 等实际字段。多部件可出现同码。"),
    ("5D000005", "电源模块", "PSU 过温", "查 PSU 槽位、进风温度与冗余，不能等同于 NPU 过热。"),
    ("12000023", "液冷", "液冷装置漏液告警", "查实际冷却单元、告警状态与责任域，按现场安全流程升级给值班人员。"),
    ("120000C3", "液冷 LAAC", "液冷泵在位异常", "仅适用于配有此装置的系统，核对物料和在位传感器。"),
    ("120000C7", "液冷 LAAC", "泵转速异常", "查目标转速、实际转速与控制策略。转速异常不能直接替代泵故障码。"),
    ("120000C9", "液冷 LAAC", "泵故障", "按冷却回路定位影响范围，不将多个受影响主机计作多个泵故障。"),
    ("04000005", "风冷", "风扇冗余失效", "核对风扇组及冗余策略。冗余失效与全部风扇停转分开。"),
    ("04000007", "风冷", "风扇转速偏差", "核对槽位、风扇转速和散热策略。"),
    ("18000003", "风扇背板", "风扇背板供电异常", "先核实背板及供电域，多风扇同时告警可能同源。"),
    ("1800000D", "风扇背板", "风扇背板 MCU 自检异常", "查 MCU 版本与自检记录，不直接指认具体风扇。"),
]
OTHER = [
    ("BMC 当前事件", "28000049", "CPU 板 ↔ L1", "链路降级诊断入口", "需要 CPU、UBC、macro、板与 L1 对端描述。单端事件不能升级到整板。", 319),
    ("交换机活动告警", "081300BC", "交换端口", "CRC 错误快速增长", "需端口与对端标识。材料示例里的 1,000 不能当默认阈值。", 497),
    ("交换机活动告警", "F10509", "交换端口", "端口降 Lane", "核对附加码及端点类型。同值插件策略可能不同，见下方反例。", 502),
    ("交换机活动告警", "8130059", "光链路", "光链路 LOS 告警", "必须读取原因、收发方向与告警清除状态。原文保留七位十六进制。", 507),
]

# The family is part of the key. Keep leading zeroes and the seven-digit LOS code.
FAMILIES = {
    "bmc.sel": ("node","BMC",{code:text for code,_,text,_ in SEL}),
    "bmc.current": ("node","BMC",{OTHER[0][1]:OTHER[0][3]}),
    "switch.active": ("port","SWITCH",{row[1]:row[3] for row in OTHER[1:]}),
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
