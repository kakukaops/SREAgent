"""Offline granularity comparison. Reuse the existing node decision unchanged."""
from unittest.mock import patch

from . import blind_worker
from .inject import cluster, inject
from .wait_check import audit_wait


# Synthetic consumer-stream intervals in ms. A/B precede a scheduled local
# region, C follows it in the split plan. Actual intervals may overlap a
# coarse phase observation. No inference from the summed wait duration.
TIMELINES = {
    "outside": ((145, 150), (152, 155), (160, 200)),
    "gap": ((5, 15), (18, 25), (160, 200)),
    "other_gap": ((5, 15), (145, 152), (160, 200)),
    "overlap": ((5, 15), (18, 45), (180, 200)),
    "uncertain": ((5, 15), (18, 29), (164, 200)),
}


def project(waits, mode):
    """Synthetic fixed schedule only. Coarse paths receive only their endpoints."""
    (a, b), (c, d), (e, f) = waits
    if mode == "module":
        return (("ABC", a, f),)
    if mode == "split":
        return (("AB", a, d), ("C", e, f))
    if mode == "split_after_a":
        return (("A", a, b), ("BC", c, f))
    if mode == "parameter":
        return (("A", a, b), ("B", c, d), ("C", e, f))
    raise ValueError("unknown projection")


def evidence(scope, duration_ms, intervals, *, complete):
    phase = dict(scope, begin_ns=30_000_000, error_ns=1_000_000,
                 end_ns=30_000_000 + int(duration_ms*1_000_000), duration_ms=duration_ms)
    contract = dict(scope, coverage_verified=complete, source_ref="synthetic-ordered-v1",
                    dependencies=[name for name, _, _ in intervals])
    waits = [dict(scope, dependency=name, need_ns=start*1_000_000,
                  release_ns=end*1_000_000, error_ns=1_000_000)
             for name, start, end in intervals]
    return audit_wait(phase, contract, waits)


def replay(size, case, *, complete=True, pure_wait=False):
    """Three identical incident steps. Only the first rank's wait envelope varies."""
    mesh = cluster(size)
    frame, key = inject(mesh, "within", 17)
    first, last = key["ranks"]
    for rank, ready in ((first, 160), (last, 180)):
        frame["progress"][rank][5:] = [ready]*3
        for row in frame["phases"][rank]:
            row[0] = ready-70
    if pure_wait:
        for row in frame["phases"][first]:
            row[0] = frame["healthy"]["phases"][0]
        frame["frequency"][first] = frame["healthy"]["frequency"]
    frame["durations"][5:] = [260]*3
    frame["times"][5:] = [frame["times"][4]+260*i for i in (1, 2, 3)]
    members = next(group for group in mesh["cp"] if first in group)
    frame["operations"] = [dict(
        group_id="cp-"+str(members[0]), sequence_id="8:0", members=members,
        ready_ms={str(r): frame["progress"][r][-1] for r in members},
        clock_error_ms=1, clock_alignment_ref="lab-clock", healthy_arrival_skew_ms=12,
        same_operation_and_bytes=True, transfer_ms=20, healthy_transfer_ms=20)]
    # The CP summary is an independent propagation-risk flag in the lab
    # topology. It is not an AllGather measurement. Never pass truth to Store.
    windows = {first: TIMELINES[case]}
    results = {}
    for mode in ("module", "split_after_a", "split", "parameter"):
        projected = {r: project(w, mode) for r, w in windows.items()}
        default = project(TIMELINES["outside"], mode)

        class ProjectedStore(blind_worker.Store):
            def details(self, *args):
                rows = super().details(*args)
                for row in rows:
                    if row["phase"] != "compute":
                        continue
                    rank = row["rank"]
                    scope = dict(run="lab", attempt="1", node_uid=row["node_uid"],
                                 phase="compute", rank=rank, step_id=int(row["step_id"]),
                                 clock="device")
                    verdict = evidence(scope, row["duration_ms"], projected.get(rank, default),
                                       complete=complete if rank in projected else True)
                    row["wait_excluded"] = verdict == "separated"
                return rows

        with patch.object(blind_worker, "Store", ProjectedStore):
            result = blind_worker.run(frame)
        results[mode] = result["selected"]
    return dict(size=size, case=case, first=mesh["assets"][first][1],
                last=mesh["assets"][last][1], selected=results)


if __name__ == "__main__":
    for scale in (1024, 8192):
        for name in TIMELINES:
            print(replay(scale, name))
