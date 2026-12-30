from modules.observability.src.npu_metric_catalog import BY_KEY
from ... import rule_library as lib
from ..model import Domain, DIE

DOMAIN = Domain("npu", "NPU 计算", ("芯片", "HBM"), ("device", "cann"),
                log_rules=tuple("bmc.sel-"+code for code in (
                    "80E01801", "80E18402", "80CB800A", "80CB8009", "56000003", "56000005", "56000009")))

CHECKS = (
    (DIE, lib.FREQUENCY,"low",BY_KEY["temperature"].official,"high","同卡低频与高温并存，核对活跃负载和温控记录"),
)
