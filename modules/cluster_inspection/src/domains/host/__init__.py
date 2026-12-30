from ... import rules
from ..model import Domain, NODE

DOMAIN = Domain("host", "服务器", ("主机", "CPU 核", "网卡", "节点资源"),
                ("kernel", "bmc.sel", "bmc.current"))

CHECKS = (
    (NODE,rules.CPU_WAIT,"high",rules.CFS,"high","同机 CPU 等待和容器限流并存，核对配额及容器归属"),
    (NODE,"node_memory_MemAvailable_bytes","low","node_vmstat_oom_kill","event","同机可用内存偏低并发生 OOM，核对受害进程"),
    (NODE,"node_memory_MemAvailable_bytes","low","oom-kill","log","同机可用内存偏低与 OOM 日志并存，核实作业归属"),
)
