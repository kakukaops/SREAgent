"""Compile domain permissions and first-pass quotas before issuing any read."""
from collections import Counter, defaultdict, deque
from .registry import Router


class Schedule:
    def __init__(self, item, jobs):
        self.router = Router(item)
        self.used = Counter()
        self.blocked = []
        site = item.get("site_mapping")
        # One physical switch query must not mix fabrics with different policies.
        parts = []
        for keys, targets, names in jobs["prom"]:
            if "switch_uid" not in keys or not self.router.config:
                parts.append((keys, targets, names))
                continue
            by_domain = defaultdict(list)
            for t in targets:
                by_domain[self.router.switch(t["switch_uid"]).key].append(t)
            parts.extend((keys, group, names) for group in by_domain.values())
        # A slow device class cannot occupy the whole front of the worker queue.
        # Never separate a requested rule from its denominator in a batch.
        if self.router.config:
            queues = defaultdict(deque)
            for part in parts:
                _, targets, names = part
                queues[self.router.metric(names[0], targets[0]).key].append(part)
            parts = []
            while any(queues.values()):
                for queue in queues.values():
                    if queue:
                        parts.append(queue.popleft())
        jobs["prom"] = parts
        for _, targets, names in parts:
            skip = {}
            for name in names:
                reason = self.reserve(name, targets[0], site)
                if reason:
                    skip[name] = reason
            self.blocked.append(skip)

    def reserve(self, name, target, site):
        domain = self.router.metric(name, target)
        reason = self.router.admit(domain, "metrics", self.used[domain.key], "switch_uid" in target)
        if reason:
            return reason
        if site is not None and name not in site["metrics"]:
            return "unmapped_metric"
        self.used[domain.key] += 1
        return None

    def reserve_history(self, names, targets, site):
        # Historical groups can have different slicing from the current scan.
        # Do not query a mixed group if one of its members is inaccessible.
        previous = self.used.copy()
        for name in names:
            representatives = {self.router.metric(name, target).key: target for target in targets}
            for target in representatives.values():
                if self.reserve(name, target, site):
                    self.used = previous
                    return False
        return True

    def capacity(self, index, names):
        return len(names)-len(self.blocked[index])


def log_parts(router, src, targets):
    """Keep original target positions. Split only when a policy needs isolation."""
    if not router.config or src["scope"] not in ("port", "switch"):
        return [targets]
    groups = defaultdict(list)
    for pair in targets:
        groups[router.switch(pair[1]["uid"]).key].append(pair)
    return list(groups.values())


def log_rules(router, src, uid, used):
    accepted, skipped, owners = [], {}, set()
    for rule in src["rules"]:
        domain = router.log(src["name"], rule["id"], src["scope"], uid)
        reason = router.admit(domain, "logs", used[domain.key], src["scope"] in ("switch","port"))
        if reason:
            skipped[rule["id"]] = reason
        else:
            accepted.append(rule)
            owners.add(domain.key)
    return accepted, skipped, owners
