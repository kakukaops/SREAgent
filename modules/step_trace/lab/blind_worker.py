"""Isolated replay reader. Its only input is synthetic measurements on stdin."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from modules.step_trace.src.evidence import observed_window as observed
from modules.step_trace.src.investigation.investigations import Investigations

FIELDS = {"times", "durations", "order", "layout", "inventory", "progress", "phases", "operations",
          "healthy", "frequency", "pressure", "storage", "detail_delay_ms"}


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


class Store:
    """Replace only backend I/O. Selection, comparison and node decisions live in fault_isolation."""

    def __init__(self, data, rotate=None):
        self.replay_cache = {} if rotate else rotate
        self.pages = []
        if set(data) != FIELDS:
            raise ValueError("unexpected replay input")
        self.data = data
        self.times = data["times"]
        self.now = self.times[-1] / 1000 + .5
        self.stats = dict(topology=0, details=0, resources=0, detail_total=0)
        self.layout = [dict(group_id=f"cp-{i}", role="train", members=members)
                       for i, members in enumerate(data["layout"])]

    def events(self, endpoint, index, scope, start, end):
        events = []
        for i in self.data["order"]:
            head = dict(scope, step_id=str(i+1), **{"@timestamp": iso(self.times[i])})
            row = dict(head, kind="step", completed=True, baseline=i < 5, config="lab", tokens=100,
                       valid_tokens=100, stage="train", duration_ms=self.data["durations"][i])
            if i == len(self.times) - 1:
                row.update(rank_layout=self.layout, expected_ranks=list(range(len(self.data["inventory"]))))
                events.extend(dict(head, kind="collective", **op) for op in self.data["operations"])
            events.append(row)
        return events

    def progress(self, *args, **kwargs):
        series = self.data["progress"]
        if not series:
            return []
        return [dict(metric=dict(rank=str(r), role=g["role"], group_id=g["group_id"]),
                     values=[(self.times[i]/1000, series[r][i]/1000) for i in self.data["order"]
                             if series[r][i] is not None]) for g in self.layout for r in g["members"]]

    def asset(self, rank):
        item = self.data["inventory"][rank]
        if item:
            node, uid, device, pod = item
            return dict(node=node, node_uid=uid, physical_npu=device, pod_uid=pod, source="synthetic",
                        exporter_vdie_id=str(rank), storage_device="disk0", valid_from=iso(self.times[0]-1000),
                        valid_to=None)

    def lookup(self, args):
        self.stats["topology"] += 1
        binding = self.asset(int(args["rank"]))
        return dict(status="available", binding=binding) if binding else dict(status="not_found")

    def details(self, endpoint, index, scope, target, times, ranks):
        self.pages.append(len(ranks))
        if self.now * 1000 < self.times[-1] + self.data["detail_delay_ms"]:
            return []
        rows = []
        healthy = self.data["healthy"]
        for rank in ranks:
            asset = self.asset(rank)
            if not asset or not self.data["phases"]:
                continue
            for key, time in times.items():
                values = self.data["phases"][rank][int(key)-6]
                if values is None:
                    continue
                for i, phase in enumerate(("compute", "host", "data")):
                    if values[i] is None:
                        continue
                    comparable = values[3] is not None and values[3] == healthy["work"]
                    rows.append(dict(asset, rank=rank, phase=phase, comparable=comparable,
                                     wait_excluded=values[4] if len(values) > 4 else None,
                                     duration_ms=values[i], healthy_ms=healthy["phases"][i],
                                     step_id=key, **{"@timestamp": time.isoformat()}))
        self.stats["details"] = len(rows)
        self.stats["detail_total"] += len(rows)
        return rows

    def native(self, endpoint, cluster, end, bindings):
        self.stats["resources"] = len(bindings)
        base = self.data["healthy"]
        samples = []
        hosts = set()
        for asset in bindings:
            uid, rank = asset["node_uid"], asset["exporter_vdie_id"]
            pressure = elapsed = 0
            previous = self.times[0]
            for i, stamp in enumerate(self.times):
                if i in (5, 6):
                    continue
                if self.data["frequency"] is not None:
                    freq = base["frequency"] if i < 5 else self.data["frequency"][int(rank)]
                    samples.append(dict(metric="npu_chip_info_aicore_current_freq", timestamp_ms=stamp,
                                        labels=dict(node_uid=uid, vdie_id=rank), value=freq))
                if uid in hosts:
                    continue
                counters = {}
                if self.data["pressure"] is not None:
                    psi = base["pressure"] if i < 5 else self.data["pressure"][uid]
                    pressure += (stamp-previous) * psi / 1e6
                    counters["node_pressure_cpu_waiting_seconds_total"] = pressure
                previous = stamp
                if self.data["storage"] is not None:
                    elapsed += (base["storage"] if i < 5 else self.data["storage"][uid]) / 1000
                    counters.update(node_disk_read_time_seconds_total=elapsed,
                                    node_disk_reads_completed_total=i if i < 5 else 5)
                for name, value in counters.items():
                    samples.append(dict(metric=name, timestamp_ms=stamp, labels=dict(node_uid=uid, device="disk0"),
                                        value=value))
            hosts.add(uid)
        return samples, "available" if samples else "no_matches"

    def diagnose(self, request):
        with patch.multiple(observed, fetch_events=self.events, fetch_series=self.progress,
                            fetch_durations=lambda *a: dict(zip(self.times, self.data["durations"])),
                            fetch_resource_samples=lambda *a: [], fetch_rank_details=self.details,
                            fetch_native_resources=self.native, fetch_device_events=lambda *a: ([], "no_matches"),
                            api=blocked):
            return observed.read_observed_window("offline", "offline", "steps", "step_ms", "training",
                                                 request, self.lookup, replay_cache=self.replay_cache)


def blocked(*args, **kwargs):
    raise AssertionError("no external service allowed in replay")


def run(data, *, rotate=None, audit=False):
    store = Store(data, rotate)
    alert = dict(cluster_id="synthetic-a3", namespace="training", run_id="lab", attempt_id="a1",
                 step_id=str(len(store.times)), fingerprint="slow", status="firing", starts_at=iso(store.times[-1]),
                 event_time=iso(store.times[-1]))
    attempts = []
    with TemporaryDirectory() as tmp, patch("time.time", lambda: store.now):
        queue = Investigations(Path(tmp)/"queue.sqlite", "training", store.diagnose)
        start = perf_counter()
        task = queue.submit_alert(alert)["task_id"]
        while True:
            if not queue.run_one():
                raise RuntimeError("replay queue did not dispatch")
            view = queue.get(task)
            result = view["result"]["diagnosis"]
            if result["status"] != "available":
                raise ValueError(result["status"])
            report = result["report"]
            nodes = report["diagnosis"].get("node_scope", {})
            rolling = view["rolling"]
            attempts.append(nodes.get("status", report["baseline"]["status"]))
            if view["status"] != "queued":
                break
            store.now = rolling["next_check_at"]
        cost = (perf_counter()-start)*1000
    review = rolling["current_review_node_uids"]
    status = attempts[-1]
    # Detection and delivery delays are modeled separately from measured service CPU + SQLite wall time.
    delay = store.now*1000 - store.times[5]
    result = dict(status=status, attempts=attempts, selected=review, baseline=report["baseline"]["status"],
                comparable=nodes.get("coverage", {}).get("comparable_ranks"),
                waiting=nodes.get("waiting_ranks", []), shared=nodes.get("shared_groups", []),
                common=len(nodes.get("common_shifts", [])), elapsed_ms=round(cost, 3),
                list_ms=round(delay+cost, 3) if status == "review" and review else None,
                stop=rolling["stop_reason"], pages=store.pages, **store.stats)
    if audit:
        result["scope"] = nodes
        result["detection"] = report["baseline"]
        result["incident"] = rolling["incident_review_node_uids"]
        result["operations"] = report["diagnosis"].get("collectives", [])
    return result


if __name__ == "__main__":
    for line in sys.stdin:
        print(json.dumps(run(json.loads(line), rotate=False if "--fixed" in sys.argv else None)), flush=True)
