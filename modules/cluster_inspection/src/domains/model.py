"""A domain owns applicability and admission, not a second copy of the query engine."""
from dataclasses import dataclass


NODE = ("node_uid",)
DIE = NODE + ("vdie_id",)
PORT = ("switch_uid", "port")
POD = NODE + ("pod_uid",)
DISK = NODE + ("device",)


@dataclass(frozen=True)
class Domain:
    key: str
    title: str
    scopes: tuple = ()
    log_sources: tuple = ()
    metrics: tuple = ()
    log_rules: tuple = ()

    def admit(self, config, channel, used, switch=False):
        if config.get("absent"):
            raise ValueError(f"{self.key}: absent component has registered targets")
        if not config.get(channel, True) or (switch and not config.get("switch_"+channel, True)):
            return "not_connected"
        cap = config.get("prom_requests" if channel == "metrics" else "log_requests")
        return "domain_limit" if cap is not None and used >= cap else None
