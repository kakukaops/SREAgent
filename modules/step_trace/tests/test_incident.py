"""Deterministic incident regression tests through the actual queue and observed reader."""
from unittest.mock import patch

import pytest

from modules.step_trace.src.isolation.fault_isolation import baseline
from modules.step_trace.lab import blind_worker as worker
from modules.step_trace.lab.inject import cluster, inject


@pytest.fixture(scope="module", params=[1024, 8192])
def mesh(request):
    return cluster(request.param)


def test_paging_and_unavailable_page(mesh):
    data, key = inject(mesh, "too_many", 17)
    result = worker.run(data, audit=True)
    assert result["pages"] == [8, 1]
    assert result["selected"] == key["truth"]
    assert not result["scope"]["coverage"]["detail_unqueried"]

    class Missing(worker.Store):
        def details(self, *args):
            rows = super().details(*args)
            return [] if len(self.pages) == 1 else rows

    with patch.object(worker, "Store", Missing):
        result = worker.run(data, audit=True)
    assert result["selected"] == key["truth"]
    assert result["pages"] == [8, 8, 1]


def test_exhausted_budget_keeps_unqueried_rank(mesh):
    data, _ = inject(mesh, "too_many", 17)
    with patch("modules.step_trace.src.investigation.investigations.ATTEMPTS", 1):
        result = worker.run(data, audit=True)
    assert result["status"] == "partial"
    assert result["pages"] == [8]
    assert len(result["selected"]) == 8
    assert len(result["scope"]["coverage"]["detail_unqueried"]) == 1


@pytest.mark.parametrize("extra", [0, 3])
def test_early_recovery_needs_prior_signal(mesh, extra):
    data, key = inject(mesh, "within", 17)
    first, second = key["ranks"]
    data["operations"] = []
    data["progress"][second][-1] = 120
    data["phases"][second][-1][0] = 50
    for _ in range(extra):
        data["order"].append(len(data["times"]))
        data["times"].append(data["times"][-1] + 250)
        data["durations"].append(250)
        for progress, phases in zip(data["progress"], data["phases"]):
            progress.append(progress[-1])
            phases.append(phases[-1].copy())
    # Only a target-step signal is present in the original fixture.
    assert worker.run(data, audit=True)["incident"] == [mesh["assets"][first][1]]

    class Historical(worker.Store):
        def native(self, *args):
            samples, status = super().native(*args)
            for sample in list(samples):
                if (sample["labels"].get("vdie_id") == str(second)
                        and sample["timestamp_ms"] == self.times[-1]):
                    samples.append(dict(sample, timestamp_ms=self.times[6]))
                    sample["value"] = 1500
            return samples, status

    with patch.object(worker, "Store", Historical):
        result = worker.run(data, audit=True)
        assert result["selected"] == [mesh["assets"][first][1]]
        assert result["incident"] == key["truth"]
        earlier, = result["scope"]["earlier_nodes"]
        assert earlier["support"][0]["supporting_steps"] == [6, 7]
        assert earlier["last_supported_step"] == "7"
        data["phases"][second][0][4] = None
        assert worker.run(data, audit=True)["incident"] == result["selected"]


@pytest.mark.parametrize("pattern", [[1, 0, 1], [1, 0, 1, 0, 1], [0, 1, 1]])
def test_non_sustained_slow_steps(mesh, pattern):
    data, key = inject(mesh, "compute", 17)
    data["operations"] = []
    data["order"] = list(range(5 + len(pattern)))
    data["times"] = data["times"][:5]
    data["durations"] = data["durations"][:5]
    for slow in pattern:
        duration = 250 if slow else 200
        data["times"].append(data["times"][-1] + duration)
        data["durations"].append(duration)
    for series, phases in zip(data["progress"], data["phases"]):
        series[5:] = [series[-1] if slow else series[0] for slow in pattern]
        # Even deliberately inflated normal-step details must not count.
        phases[:] = [phases[0].copy() for _ in pattern]
    result = worker.run(data, audit=True)
    hits = [6+i for i, flag in enumerate(pattern) if flag]
    assert result["baseline"] == "pending"
    assert result["detection"]["diagnostic_steps"] == hits
    assert result["selected"] == key["truth"]
    assert result["scope"]["nodes"][0]["support"][0]["supporting_steps"] == hits
    for i in range(len(pattern)-1):
        if pattern[i]:
            data["phases"][key["ranks"][0]][i] = None
    assert not worker.run(data, audit=True)["incident"]


def test_incomparable_gaps_reset_repeat():
    row = dict(stage="train", config="a", tokens=10, duration_ms=100)
    steps = [dict(row, step_id=str(i), duration_ms=150) for i in (6, 7, 8)]
    for gap in [dict(config="b"), dict(stage="eval"), dict(tokens=11), dict(duration_ms=None)]:
        frame = dict(healthy=[row]*5, steps=[steps[0], dict(steps[1], **gap), steps[2]])
        assert "diagnostic_steps" not in baseline(frame, 8)
    assert "diagnostic_steps" not in baseline(dict(healthy=[row]*5, steps=steps[::2]), 8)


def test_failed_followup_does_not_erase_first_page(mesh):
    data, _ = inject(mesh, "too_many", 17)

    class Offline(worker.Store):
        def details(self, *args):
            if self.pages:
                self.pages.append(len(args[-1]))
                raise OSError("unavailable")
            return super().details(*args)

    with patch.object(worker, "Store", Offline):
        result = worker.run(data, audit=True)
    assert result["status"] == "partial"
    assert result["pages"] == [8, 1, 1]
    assert len(result["selected"]) == 8
    assert len(result["scope"]["coverage"]["detail_unqueried"]) == 1


def test_attempt_change_invalidates_cached_details(mesh):
    data, _ = inject(mesh, "too_many", 17)
    store = worker.Store(data, rotate=True)
    request = dict(cluster_id="synthetic-a3", namespace="training", run_id="lab",
                   attempt_id="a1", step_id="8", event_time=worker.iso(store.times[-1]))
    for attempt in ("a1", "a2"):
        report = store.diagnose(dict(request, attempt_id=attempt))["report"]
        assert len(report["diagnosis"]["node_scope"]["review_node_uids"]) == 8
    assert store.pages == [8, 8]


def test_different_nodes_cannot_supply_each_others_hit(mesh):
    data, key = inject(mesh, "within", 17)
    data["operations"] = []
    data["durations"][6] = 200
    data["times"][6] = data["times"][5] + 200
    data["times"][7] = data["times"][6] + data["durations"][7]
    for rank, index in zip(key["ranks"], (0, 2)):
        data["phases"][rank][index][0] = 50
    result = worker.run(data, audit=True)
    assert result["detection"]["diagnostic_steps"] == [6, 8]
    assert result["incident"] == []
