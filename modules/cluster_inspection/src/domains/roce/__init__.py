from ... import rules
from ..model import Domain, DIE
from modules.observability.src.npu_metric_catalog import BY_KEY

DOMAIN = Domain("roce", "RoCE 网络", ("RoCE", "RoCE端口", "卡侧光口", "卡侧光道"),
                ("network", "switch.active", "network-retry"), (BY_KEY["network_health"].official,))

CHECKS = (
    (DIE, rules.RETRIES,"high",BY_KEY["roce_cnp_rx_total"].official,"high","同端点重传比例和接收 CNP 上升，复核流量与对端"),
    (DIE, rules.RETRIES,"high",BY_KEY["roce_ecn_total"].official,"high","同端点重传比例和 ECN 上升，复核流量与方向"),
)
