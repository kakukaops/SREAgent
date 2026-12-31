from modules.observability.src.npu_metric_catalog import BY_KEY
from ... import rule_library as lib
from ..model import Domain, DIE

DOMAIN = Domain("npu", "NPU 计算", ("芯片", "HBM"), ("device", "cann"))

CHECKS = (
    (DIE, lib.FREQUENCY,"low",BY_KEY["temperature"].official,"high","同卡低频与高温并存，核对活跃负载和温控记录"),
)
