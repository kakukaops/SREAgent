"""Resolve ownership from the catalogue and registered asset identity, never observed values."""
from functools import lru_cache
import re

from ..inspection_catalog import catalog
from . import collection, host, kubernetes, lingqu, npu, roce, storage, training
from .model import Domain

DOMAINS = {m.DOMAIN.key: m.DOMAIN for m in (npu, host, roce, lingqu, storage, kubernetes, training, collection)}
UNKNOWN = Domain("unclassified", "归属待核实")
SWITCH = {"交换机", "交换端口", "采样端口", "交换光道", "光端口"}


def owners(field):
    result = {}
    for domain in DOMAINS.values():
        for value in getattr(domain, field):
            if value in result:
                raise ValueError("duplicate inspection domain: "+value)
            result[value] = domain
    return result


BY_SCOPE, BY_METRIC = owners("scopes"), owners("metrics")
BY_SOURCE, BY_RULE = owners("log_sources"), owners("log_rules")


@lru_cache(maxsize=1)
def scopes():
    return {entry.name: entry.scope for entry in catalog()}


class Router:
    def __init__(self, item):
        self.config = item.get("domains", {})
        if not isinstance(self.config, dict) or set(self.config)-DOMAINS.keys():
            raise ValueError("unknown inspection domain")
        for key, spec in self.config.items():
            flags = {"metrics", "logs", "absent"}
            if key in ("roce", "lingqu"):
                flags.update(("switch_metrics", "switch_logs"))
            caps = {"prom_requests", "log_requests"}
            if (not isinstance(spec, dict) or set(spec)-flags-caps-{"timeout_seconds"}
                    or any(type(spec[k]) is not bool for k in flags.intersection(spec))
                    or any(type(spec[k]) is not int or not 0 <= spec[k] <= 10000 for k in caps.intersection(spec))
                    or type(spec.get("timeout_seconds", 5)) not in (int, float)
                    or not 0 < spec.get("timeout_seconds", 5) <= 5
                    or spec.get("absent") and len(spec) != 1):
                raise ValueError("invalid domain settings: "+key)
        self.sources = item.get("log_domains", {})
        if not isinstance(self.sources, dict) or any(
                not isinstance(name, str) or not isinstance(key, str) or key not in DOMAINS
                for name, key in self.sources.items()):
            raise ValueError("invalid log source domain")
        self.switches = item.get("switch_domains", {})
        if not isinstance(self.switches, dict) or any(
                not isinstance(uid, str) or not uid or key not in ("roce", "lingqu")
                for uid,key in self.switches.items()):
            raise ValueError("invalid switch domain mapping")
        self.switches = dict(self.switches)
        for link in item["plan"].get("network_inventory", {}).get("bindings", []):
            if self.switches.setdefault(link["switch_uid"], "roce") != "roce":
                raise ValueError("direct RoCE access conflicts with switch domain")
        # Only the two built-in simulation namespaces have a fixed wiring convention.
        self.synthetic = (item["plan"].get("source") == "synthetic" and
                          item["plan"].get("cluster_id") in ("synthetic-a3-1024", "synthetic-a3-inspection"))
        self.no_es = "nightingale" in item and not item["nightingale"].get("es")

    def switch(self, uid):
        if uid in self.switches:
            return DOMAINS[self.switches[uid]]
        if self.synthetic and uid:
            if re.fullmatch(r"A3-\d+-leaf-\d+|sim-roce-spine-[ab]", uid):
                return roce.DOMAIN
            if re.fullmatch(r"A3-[^/]+/l[12]-p[0-9]+(?:-cage[0-9]+)?", uid):
                return lingqu.DOMAIN
        return UNKNOWN

    def metric(self, name, labels):
        if name.startswith("npu_chip_info_error_code_"):
            return npu.DOMAIN
        scope = scopes().get(name)
        if scope in SWITCH:
            return self.switch(labels.get("switch_uid"))
        return BY_METRIC.get(name, BY_SCOPE.get(scope, UNKNOWN))

    def log(self, name, rule, scope, uid):
        if scope in ("switch", "port"):
            return self.switch(uid)
        if name in self.sources:
            return DOMAINS[self.sources[name]]
        return BY_RULE.get(rule, BY_SOURCE.get(name, UNKNOWN))

    def timeout(self, key):
        return self.config.get(key, {}).get("timeout_seconds", 5)

    def admit(self, domain, channel, used=0, switch=False):
        reason = domain.admit(self.config.get(domain.key, {}), channel, used, switch)
        if channel == "logs" and self.no_es:
            return "not_connected"
        if domain == UNKNOWN and switch and any(
                self.config.get(k) for k in ("roce", "lingqu")):
            return "unknown_switch_domain"
        return reason
