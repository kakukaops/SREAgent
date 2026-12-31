"""Publish alert-ready evidence for the exact live A3 fault injection."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

from modules.simulation.src import live_rank_replay
from modules.common.step_timing import StepHistory, SUSTAINED

RUN = "a3-live"
INDEX = "sre-synthetic-live-training"
STEP_METRIC = "sre_sim_a3_live_diagnosis_step_duration_seconds"
ALERT_METRIC = "sre_sim_a3_live_diagnosis_active"
ALERT_DURATION_METRIC = "sre_sim_a3_live_diagnosis_current_duration_seconds"
TARGET = 8


def duration(elapsed, fault):
    return round((.100 + .003 * math.sin(elapsed / 9) + (.040 if fault != "healthy" else 0)) * 1000)


def event_second(event):
    return datetime.fromisoformat(event["@timestamp"]).timestamp()


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def build_episode(template, start, end, now, namespace):
    """Use one identity and one completion timestamp across metrics and evidence."""
    fired = math.floor(event_second(start))
    cleared = math.ceil(event_second(end)) if end else None
    elapsed = start["elapsed_seconds"]
    identity = {"cluster_id": "synthetic-a3", "namespace": namespace, "run_id": RUN,
                "attempt_id": f'live-{start["event_id"]}'}
    scope = dict(identity, source="synthetic")
    target = template["steps"][-1]
    ranks = sorted(int(rank) for rank in template["topology"])
    context = {key: target[key] for key in ("config", "tokens", "stage")}
    events, samples = [], []

    def event(step, stamp, kind, **data):
        events.append(dict(scope, step_id=str(step), kind=kind, **{"@timestamp": iso(stamp)}, **data))

    def add_step(step, stamp, measured, *, baseline=False):
        samples.append((stamp, measured))
        roster = {}
        if step == TARGET or "rank_layout" not in template:
            roster["expected_ranks"] = ranks
        if step == TARGET and "rank_layout" in template:
            roster["rank_layout"] = template["rank_layout"]
        event(step, stamp, "step", duration_ms=measured, completed=True, baseline=baseline, **roster, **context)

    for step in range(1, 6):
        stamp = fired + 2 * (step - 5)
        add_step(step, stamp, duration(elapsed + stamp - fired, "healthy"), baseline=True)
    detector = StepHistory([ms for _,ms in samples])
    confirmed = False
    for step in range(6, TARGET + 1):
        stamp = fired + 2 * (step - 5)
        if stamp > now or (cleared is not None and stamp >= cleared):
            break
        add_step(step, stamp, duration(elapsed + stamp - fired, start["fault"]))
        timing = detector.observe(step, samples[-1][1])
        if step == TARGET and timing["run"] >= SUSTAINED:
            confirmed = True
            for phase in target.get("rank_phases", []):
                event(step, stamp, "rank_phase", **phase)
            for collective in target.get("collectives", []):
                event(step, stamp, "collective", **collective)
    if confirmed and cleared is not None and cleared <= now:
        add_step(TARGET + 1, cleared, duration(elapsed + cleared - fired, "healthy"))
        event(TARGET + 1, cleared, "recovery_observation", incident_step_id=str(TARGET),
              same_workload_verified=True, source_ref=f'live-transition/{end["event_id"]}')
    ready = TARGET if confirmed and (cleared is None or cleared > now) else 0
    return identity, events, samples, ready


def publish_topology(root, identity, template, fired):
    path = root.joinpath(*(identity[key] for key in ("cluster_id", "namespace", "run_id", "attempt_id")))
    path.mkdir(parents=True, exist_ok=True)
    members = sorted(int(rank) for rank in template["topology"])
    for rank, item in template["topology"].items():
        destination = path / f"{rank}.json"
        if destination.exists():
            continue
        groups = item.get("communication_groups", [{"id": "dp-window-2-3", "members": members}])
        pod = item["node"] if "rank_layout" in template else rank
        binding = dict(item, source="synthetic", pod_uid=f'{identity["attempt_id"]}-{pod}',
                       valid_from=iso(fired - 8), valid_to=None, communication_groups=groups)
        with NamedTemporaryFile("w", dir=path, delete=False) as output:
            temporary = Path(output.name)
            try:
                json.dump({"identity": identity, "rank": int(rank), "bindings": [binding]}, output)
                output.flush()
                temporary.chmod(0o644)
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)


def bulk(endpoint, events):
    records = []
    for index, row in enumerate(events):
        identifier = f'{row["attempt_id"]}-{row["step_id"]}-{row["kind"]}-{index}'
        records.extend((json.dumps({"index": {"_index": INDEX, "_id": identifier}}), json.dumps(row)))
    body = ("\n".join(records) + "\n").encode()
    with urlopen(Request(endpoint.rstrip("/") + "/_bulk?refresh=wait_for", data=body,
                         headers={"Content-Type": "application/x-ndjson"}), timeout=4) as response:
        if json.load(response)["errors"]:
            raise ValueError("Elasticsearch rejected live diagnosis evidence")


def render(directory, registry, namespace, endpoint, transitions, published, now):
    metrics, ready_metrics, duration_metrics = [], [], []
    rank_series = {name: [] for name in live_rank_replay.TIMING_METRICS}
    for pos, start in enumerate(transitions):
        if start["fault"] == "healthy" or "elapsed_seconds" not in start:
            continue
        end = transitions[pos + 1] if pos + 1 < len(transitions) else None
        # Keep recovered series visible through several Nightingale evaluations.
        if end and now - event_second(end) > 90:
            continue
        rank_replay = start["fault"] in live_rank_replay.SCENARIOS
        if rank_replay:
            path = directory / "topology.json"
            template = live_rank_replay.placement(path, path.stat().st_mtime_ns)
        else:
            template = json.loads((directory / start["fault"] / "diagnosis-window.json").read_text())
        identity, events, samples, ready = build_episode(template, start, end, now, namespace)
        topology_key = identity["attempt_id"], "topology"
        if topology_key not in published:
            publish_topology(registry, identity, template, math.floor(event_second(start)))
            published.add(topology_key)
        key = identity["attempt_id"], len(events)
        if key not in published:
            bulk(endpoint, events)
            published.add(key)
        labels = ",".join(f"{key}={json.dumps(value)}" for key, value in dict(identity, source="synthetic").items())
        metrics.extend(f"{STEP_METRIC}{{{labels}}} {ms / 1000} {stamp * 1000}" for stamp, ms in samples)
        if rank_replay:
            timings = live_rank_replay.render_timing(template, start["fault"], start["event_id"], labels, samples)
            for name, rows in timings.items():
                rank_series[name].extend(rows)
        ready_metrics.append(f"{ALERT_METRIC}{{{labels}}} {ready}")
        duration_metrics.append(f"{ALERT_DURATION_METRIC}{{{labels}}} {samples[-1][1] / 1000}")
    rank_metrics = [line for name, rows in rank_series.items() for line in (f"# TYPE {name} gauge", *rows)]
    return "\n".join([f"# TYPE {STEP_METRIC} gauge", *metrics,
                       f"# TYPE {ALERT_METRIC} gauge", *ready_metrics,
                       f"# TYPE {ALERT_DURATION_METRIC} gauge", *duration_metrics,
                       *rank_metrics]) + "\n"
