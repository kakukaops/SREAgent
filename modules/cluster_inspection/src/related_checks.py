"""Attach bounded cross-checks to existing facts. Never manufacture another fault."""
from collections import defaultdict
from .domains import host, kubernetes, npu, roce, storage, training
from .domains.model import PORT

# This physical port check is shared by the RoCE and Lingqu fabrics.
PORT_CHECKS = (
    (PORT,"sre_sim_a3_trend_crc_errors_total","event","sre_sim_a3_trend_fec_uncorrectable_total","event","同端口 CRC 与不可纠正 FEC 同窗，核对介质和对端"),
)
# Stable order preserves the first overlap displayed in previously saved reports.
PAIRS = (training.CHECKS + npu.CHECKS + roce.CHECKS + PORT_CHECKS + storage.CHECKS
         + host.CHECKS + kubernetes.CHECKS)


def direction(row):
    if row["metric"]=="node_vmstat_oom_kill" and row.get("op") in ("gt","ge") and row["value"]>0:
        return "event"
    if row["decision"]=="signal" or row.get("reason") in ("counter_increase","errors_increased"):
        return "event"
    if row.get("reason")=="dual":
        return row.get("baseline_direction")
    if row.get("reason","").startswith("fd_low_frequency"):
        return "low"
    if row.get("op"):
        return {"gt":"high","ge":"high","lt":"low","le":"low"}.get(row["op"])
    return {"window_shift_high":"high","window_shift_low":"low"}.get(row.get("reason"))


class Related:
    def __init__(self):
        self.index = defaultdict(list)

    def add(self, fact, labels, name, side):
        if fact["relation"] in ("unknown","other") or not side:
            return
        # Aggregated logs cover first..last. Only the two observed endpoints prove occurrence.
        ev = fact["evidence"][0]
        for i,(dims,a,da,b,db,_) in enumerate(PAIRS):
            if (name,side) not in ((a,da),(b,db)) or not all(k in labels for k in dims):
                continue
            key = (i,tuple(labels[k] for k in dims))
            self.index[key].append((name,ev["start_ms"],ev["end_ms"],ev["ref"],ev["position"]))

    def annotate(self, groups):
        # One best overlap per pair and identity. Sweep interval endpoints rather than a cross product.
        hints = {}
        for (i,_),events in self.index.items():
            _,a,_,b,_,text = PAIRS[i]
            seen = {}
            intervals = []
            for name,start,end,ref,pos in events:
                if ref=="log-checks":
                    intervals.extend((t,t,name,ref,pos) for t in {start,end})
                else:
                    intervals.append((start,end,name,ref,pos))
            for start,end,name,ref,pos in sorted(intervals):
                other = seen.get(b if name==a else a)
                if other and other[0]>=start:
                    _,r,p = other
                    hints.setdefault((ref,pos),f"{text}（{r} #{p}）")
                    hints.setdefault((r,p),f"{text}（{ref} #{pos}）")
                    break
                if name not in seen or seen[name][0]<end:
                    seen[name]=(end,ref,pos)
        count = 0
        for group in groups:
            for e in group["evidence"]:
                hint = hints.get((e["ref"],e["position"]))
                if hint:
                    group["cross_check"] = hint
                    count += 1
                    break
        return count
