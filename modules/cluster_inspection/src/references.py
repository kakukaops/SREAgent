"""Opt-in, bounded history reads for verified comparison groups."""
from . import baseline, batch, catalog_checks as checks, rules


def identity(labels):
    return tuple(sorted(labels.items()))


def owner(labels):
    # Only independent devices or explicitly identified application roles vote.
    return next((k, labels[k]) for k in ("node_uid", "switch_uid", "rank", "attempt_id", "run_id")
                if k in labels)


def method(name):
    if name in checks.REFERENCE_METHODS:
        return checks.REFERENCE_METHODS[name]
    spec = checks.CHECKS.get(name)
    if spec and spec.method in {"low","high","both","rate_high","rate_both","ratio_high","cpu"}:
        return spec.method


COMPANIONS = {checks.FREQUENCY: checks.UTIL, checks.STEP_DURATION: checks.LAST_STEP}


def inputs(name):
    if name in COMPANIONS:
        return [name, COMPANIONS[name]]
    if name in rules.RATIOS:
        return [name, rules.RATIOS[name][0]]
    if name in rules.OPTICAL:
        return [name, rules.PRESENT]
    return [name]


def prepare(plan, devices, size, slices):
    if "reference_groups" not in plan:
        return None
    groups = plan["reference_groups"]
    if not isinstance(groups,list) or not groups or not plan.get("max_gap_ms"):
        raise ValueError("reference groups require sample gap and inventory")
    return References(plan, groups, devices, size, slices)


class References:
    def __init__(self, plan, groups, devices, size, slices):
        self.groups = []
        self.selected = {}
        self.current = {}
        self.cost = 0
        self.requests = 0
        self.end = plan["end_ms"]
        self.gap = plan["max_gap_ms"]
        self.first_completion = {}
        fields = {"revision","cohort","verified","metric","direction","minimum_change","period_ms",
                  "from_ms","until_ms","exclude","objects","valid_from_ms","valid_to_ms"}
        for spec in groups:
            if (not isinstance(spec,dict) or set(spec)-{"tolerance_ms"}!=fields or spec["verified"] is not True
                    or not all(baseline.identifier(spec[k]) for k in ("revision","cohort","metric"))
                    or not baseline.positive(spec["minimum_change"])):
                raise ValueError("invalid or unverified reference group")
            name = spec["metric"]
            mode = method(name)
            if not mode or name in plan.get("baseline",{}).get("minimum_change",{}):
                raise ValueError("unsupported or duplicate comparison")
            period, lo, hi = (spec[k] for k in ("period_ms","from_ms","until_ms"))
            width = 4 if mode.startswith(("rate_", "ratio_")) or mode=="cpu" else 3
            if (not all(type(v) is int for v in (period,lo,hi,spec["valid_from_ms"],spec["valid_to_ms"]))
                    or not 0<=spec["valid_from_ms"]<=lo or not plan["end_ms"]<spec["valid_to_ms"]<=10**14
                    or not 0<period<=plan["max_gap_ms"]
                    or not 0<lo<hi<plan["start_ms"] or hi-lo>3600000
                    or not width <= (hi-lo)//period+1 <= 128*width):
                raise ValueError("invalid approved history interval")
            tolerance = spec.get("tolerance_ms",0)
            if type(tolerance) is not int or not 0<=tolerance<period/2:
                raise ValueError("ambiguous tick tolerance")
            if not isinstance(spec["exclude"],list) or len(spec["exclude"])>128:
                raise ValueError("invalid excluded intervals")
            for interval in spec["exclude"]:
                if (not isinstance(interval,list) or len(interval)!=2 or not all(type(t) is int for t in interval)
                        or interval[0]>interval[1]):
                    raise ValueError("invalid excluded interval")
            objects = spec["objects"]
            if not isinstance(objects,list) or not objects:
                raise ValueError("missing reference objects")
            hosts = set()
            targets = []
            for obj in objects:
                if not isinstance(obj,dict) or "cluster_id" in obj or not all(map(baseline.identifier,obj.values())):
                    raise ValueError("invalid comparison labels")
                labels = dict(obj,cluster_id=plan["cluster_id"])
                key = identity(labels)
                # Old plans may lack a new companion. Keep their other checks
                # available and never read an unregistered supporting series.
                required = [name] if name in COMPANIONS else inputs(name)
                if not set(required)<=devices.get(key,set()) or (name,key) in self.selected:
                    raise ValueError("unplanned or duplicate comparison identity")
                unit = owner(labels)
                if unit in hosts:
                    raise ValueError("only one representative per peer and group")
                hosts.add(unit)
                if mode=="cpu" and obj.get("mode") not in ("idle","iowait","steal"):
                    raise ValueError("unsupported CPU mode")
                direction = ("low" if obj.get("mode")=="idle" else "high") if mode=="cpu" else mode.split("_")[-1]
                if spec["direction"] not in ("high","low") or direction not in ("both",spec["direction"]):
                    raise ValueError("invalid comparison direction")
                self.selected[name,key] = (period,width,tolerance)
                targets.append(labels)
            for dim in ("mode","phase","namespace",checks.INDEXED.get(name)):
                if dim and len({t.get(dim) for t in targets})!=1:
                    raise ValueError("incompatible comparison dimensions")
            keys = ["cluster_id",*sorted(objects[0])]
            parts = list(slices(keys,targets,size))
            self.cost += len(parts)*len(inputs(name))
            self.groups.append((spec,keys,parts,width))

    def extract(self, reports, samples, historical=False):
        # Run alongside the existing per-batch decisions, before raw points are discarded.
        for name,report in reports.items():
            if not method(name):
                continue
            for row in report["resources"]:
                key = identity(row["labels"])
                if (name,key) not in self.selected:
                    continue
                period,width,tolerance = self.selected[name,key]
                if not historical:
                    row["reference_samples"] = None
                if any(reports.get(n,{}).get("query_status")!="complete" for n in inputs(name)):
                    continue
                series = [samples.get(n,{}).get(key,[]) for n in inputs(name)]
                if historical:
                    row["_series"] = series
                else:
                    row["reference_samples"] = values(name,series,self.end,period,width,tolerance,self.gap)
                    if row["reference_samples"]:
                        if name == checks.STEP_DURATION:
                            self.first_completion[key] = series[1][-width]["value"]
                        row["reference_ticks"] = [p["timestamp_ms"] for p in series[0][-width:]]

    def collect(self, ref, entry):
        for row in entry["resources"]:
            k = entry["metric"],identity(row["labels"])
            if k in self.selected:
                self.current[k] = row.get("reference_samples"),ref,row.get("reference_ticks")

    def records(self, base, fetch, trusted, deadline, allowance):
        def read(*args):
            self.requests += 1
            return fetch(*args)

        for spec,keys,parts,width in self.groups:
            name, period = spec["metric"], spec["period_ms"]
            pool = baseline.PeerPool()
            for part in parts:
                for labels in part:
                    vals,_,_ = self.current[name,identity(labels)]
                    if vals:
                        pool.hosts[owner(labels)] = vals
            for part in parts:
                series = {}
                error = None
                names = inputs(name)
                schedule = base.get("_schedule")
                eligible = [labels for labels in part if self.current[name,identity(labels)][0]]
                if not eligible or len(pool.hosts)<=baseline.MIN_PEERS:
                    error = "insufficient_peers"
                elif allowance<len(names):
                    error = "history_request_limit"
                elif schedule and not schedule.reserve_history(names, eligible, base.get("_site")):
                    error = "history_domain_unavailable"
                else:
                    allowance -= len(names)
                    plan = dict(source=base["source"], metrics=names, start_ms=spec["from_ms"],
                                end_ms=spec["until_ms"], max_gap_ms=base["max_gap_ms"],
                                _site=base.get("_site"), _references=self, _historical=True, _schedule=schedule)
                    reports = batch.read_metrics(plan,keys,eligible,read,trusted,deadline)
                    for entry in reports:
                        if entry["query_status"]!="complete":
                            error = "history_"+(entry["reason"] or entry["query_status"])
                            break
                    series = {identity(r["labels"]):r.get("_series") for r in reports[0]["resources"]}
                for labels in part:
                    k = identity(labels)
                    vals,ref,ticks = self.current[name,k]
                    windows = [] if error else history(name,series.get(k),spec,width,self.gap,self.first_completion.get(k))
                    issue = "missing_or_invalid_ticks" if not vals else error
                    unit = owner(labels)
                    data = dict(labels=labels,metric=name,values=vals,batch_ref=ref,revision=spec["revision"],
                                cohort=spec["cohort"],direction=spec["direction"],delta=spec["minimum_change"],
                                end_ms=self.end,period_ms=period,history_count=len(windows),
                                peer_hosts=len(pool.hosts)-int(unit in pool.hosts),
                                ticks=ticks,history_range=[spec["from_ms"],spec["until_ms"]],basis=method(name))
                    yield baseline.compare(data,windows,pool,unit,issue),data


def values(name, series, end, period, width, tolerance, gap):
    ticks = [end-i*period for i in reversed(range(width))]
    if not series or any(len(s)<width for s in series):
        return None
    current = series[0][-width:]
    if any(abs(p["timestamp_ms"]-t)>tolerance for p,t in zip(current,ticks)):
        return None
    support = series[1][-width:] if len(series)>1 else ()
    active = False
    if name in COMPANIONS:
        if [p["timestamp_ms"] for p in support] != [p["timestamp_ms"] for p in current]:
            return None
        if name == checks.FREQUENCY:
            active = all(1 <= p["value"] <= 100 for p in support)
            if not active:
                return None
        else:
            # Fixed comparison slots must represent distinct completions.
            # Do not silently substitute an earlier or later observation.
            clocks = [p["value"] for p in support]
            if (any(not 0 < p["value"] <= p["timestamp_ms"]/1000 for p in support)
                    or any(a>=b for a,b in zip(clocks,clocks[1:]))
                    or any(p["value"] <= 0 for p in current)):
                return None
    result = checks.evaluate(name,current,current[-1]["timestamp_ms"],gap,support=support,
                             active=active,normalize=True)
    return result.get("normalized")


def history(name, series, spec, width, gap, next_completion=None):
    if not series or any(len(points)>512 for points in series):
        return []
    step = spec["period_ms"]
    tolerance = spec.get("tolerance_ms",0)
    until = spec["until_ms"]
    indexed = []
    for points in series:
        slots = {}
        for point in points:
            stamp = point["timestamp_ms"]
            slot = until - ((until-stamp+step//2)//step)*step
            # A second point in one slot is ambiguous. Never hide a reset by downsampling.
            slots[slot] = point if slot not in slots and abs(slot-stamp)<=tolerance else None
        indexed.append(slots)
    windows = []
    for end in range(until,spec["from_ms"]+(width-1)*step-1,-width*step):
        start = end-(width-1)*step
        if any(lo<=end+tolerance and hi>=start-tolerance for lo,hi in spec["exclude"]):
            continue
        rows = [[idx[t] for t in range(start,end+1,step) if idx.get(t)] for idx in indexed]
        sample = values(name,rows,end,step,width,tolerance,gap)
        if sample:
            if name == checks.STEP_DURATION:
                # The loop goes backwards. Do not count a completion twice
                # across adjacent historical windows.
                if next_completion is not None and rows[1][-1]["value"] >= next_completion:
                    continue
                next_completion = rows[1][0]["value"]
            windows.append(sample)
    return windows
