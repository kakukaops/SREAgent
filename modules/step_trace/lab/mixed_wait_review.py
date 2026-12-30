"""Reproduce a locally slow producer that also waits for a slower peer."""
from unittest.mock import patch

from . import blind_worker
from .wait_check import audit_wait
from .blind_worker import Store, run
from .inject import cluster, inject


class LocalComputeStore(Store):
    def details(self, *args):
        rows = super().details(*args)
        for row in rows:
            if row["phase"] == "compute":
                # Synthetic local timeline. Neither interval is inferred from arrival skew.
                scope = dict(run="lab", attempt="1", node_uid=row["node_uid"], phase="compute",
                             rank=row["rank"], step_id=int(row["step_id"]), clock="device")
                phase = dict(scope, begin_ns=30_000_000, error_ns=1_000_000,
                             end_ns=30_000_000 + int(row["duration_ms"] * 1_000_000),
                             duration_ms=row["duration_ms"])
                contract = dict(scope, coverage_verified=True, source_ref="lab-schedule",
                                dependencies=["upstream", "collective"])
                ready = self.data["progress"][row["rank"]][int(row["step_id"]) - 1]
                waits = [dict(scope, dependency=name, need_ns=int(start * 1_000_000),
                              release_ns=stop * 1_000_000, error_ns=1_000_000)
                         for name, start, stop in (("upstream", 5, 15), ("collective", ready, 200))]
                row["wait_excluded"] = audit_wait(phase, contract, waits) == "separated"
        return rows


def compare(size):
    mesh = cluster(size)
    frame, key = inject(mesh, "within", 17)
    first, last = key["ranks"]
    for rank, ready in ((first, 160), (last, 180)):
        frame["progress"][rank][5:] = [ready] * 3
        for row in frame["phases"][rank]:
            row[0] = ready - 70  # local work before the collective, excluding wait
    frame["durations"][5:] = [260] * 3
    members = next(group for group in mesh["cp"] if first in group)
    op = dict(group_id="cp-"+str(members[0]), sequence_id="8:0", members=members,
              ready_ms={str(r): frame["progress"][r][-1] for r in members},
              clock_error_ms=1, clock_alignment_ref="lab-clock", healthy_arrival_skew_ms=12,
              same_operation_and_bytes=True, transfer_ms=20, healthy_transfer_ms=20)
    # A downstream TP operation is slow even though all its inputs arrived together.
    tp = next(group for group in mesh["tp"] if first in group)
    downstream = dict(op, group_id="tp-"+str(tp[0]), sequence_id="8:1", members=tp,
                      ready_ms={str(r): 205 for r in tp}, transfer_ms=45)
    for rank in (first, last):
        for row in frame["phases"][rank]:
            row[4] = None
    unverified = run(dict(frame, operations=[op]))
    with patch.object(blind_worker, "Store", LocalComputeStore):
        before = run(dict(frame, operations=[]))
        after = run(dict(frame, operations=[op]))
        combined = run(dict(frame, operations=[op, downstream]), audit=True)
    return dict(size=size, ranks=[first, last], expected=key["truth"],
                unverified=unverified["selected"], without_summary=before["selected"], with_summary=after["selected"],
                combined=combined["selected"], shared=combined["shared"], status=combined["status"],
                also_waiting=sorted(set(after["waiting"]).intersection(key["ranks"])),
                missing=sorted(set(key["truth"])-set(after["selected"])))


if __name__ == "__main__":
    for scale in (1024, 8192):
        print(compare(scale))
