"""Replay sparse local phase summaries without progress or communication telemetry."""
from .blind_worker import Store, iso
from .inject import cluster, inject


class PhaseStore(Store):
    def __init__(self, data, *, verified_phases, mixed_spans):
        super().__init__(dict(data, progress=[], operations=[]))
        self.verified_phases = verified_phases
        self.mixed_spans = mixed_spans
        self.emitted = 0

    def events(self, endpoint, index, scope, start, end):
        events = super().events(endpoint, index, scope, start, end)
        # Synthetic source-side filtering, not a request for cluster-wide details.
        base = self.data["healthy"]
        for step in list(events):
            i = int(step["step_id"]) - 6
            if i < 0:
                continue
            for rank, history in enumerate(self.data["phases"]):
                row = history[i]
                if not row or row[3] != base["work"]:
                    continue
                for j, phase in enumerate(("compute", "host", "data")):
                    healthy = base["phases"][j]
                    if (phase not in self.verified_phases or (rank, phase) in self.mixed_spans
                            or row[j] is None
                            or row[j] <= 1.10 * healthy):
                        continue
                    asset = self.asset(rank)
                    if not asset:
                        continue
                    events.append(dict(scope, **asset, kind="rank_phase", rank=rank,
                                       step_id=step["step_id"], phase=phase, comparable=True, wait_excluded=True,
                                       duration_ms=row[j], healthy_ms=healthy,
                                       **{"@timestamp": step["@timestamp"]}))
                    self.emitted += 1
        return events

    def details(self, *args):
        raise AssertionError("no targeted phase queries in this experiment")


def replay(data, *, verified_phases=(), mixed_spans=()):
    store = PhaseStore(data, verified_phases=verified_phases, mixed_spans=mixed_spans)
    result = store.diagnose(dict(cluster_id="synthetic-a3", namespace="training", run_id="lab",
                                 attempt_id="a1", step_id="8", event_time=iso(store.times[-1])))
    scope = result["report"]["diagnosis"]["node_scope"]
    return dict(status=scope["status"], selected=scope["review_node_uids"],
                emitted=store.emitted, nodes=scope["nodes"])


if __name__ == "__main__":
    mesh = cluster(1024)
    for case in ("compute", "host", "data", "same_node", "within", "across", "wait", "cp_wait",
                 "shared", "common", "work", "confounded", "no_signal", "one_step", "unbound"):
        data, _ = inject(mesh, case, 17)
        result = replay(data, verified_phases=("compute", "host", "data"))
        print(case, result["status"], result["emitted"], len(result["selected"]))
