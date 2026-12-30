from ... import rules, rule_library as lib
from ..model import Domain, NODE, DISK

DOMAIN = Domain("storage", "存储", ("磁盘", "挂载", "PVC"), ("storage", "storage-read-retry"),
                ("node_nfs_rpc_retransmissions_total", "node_pressure_io_waiting_seconds_total"),
                ("io-retry", "block-io-error"))

CHECKS = (
    (DISK,rules.READ_TIME,"high",lib.IO_NOW,"high","同盘读时延和在途请求均高，核对请求量"),
    (NODE,rules.READ_TIME,"high","io-retry","log","同机读时延偏高与 I/O 重试并存，尚需确认挂载与设备"),
    (NODE,rules.READ_TIME,"high","storage-timeout","log","同机读时延偏高与存储超时并存，核实共享路径"),
)
