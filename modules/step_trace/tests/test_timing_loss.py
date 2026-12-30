from modules.step_trace.lab.timing_loss import fixture_bounds, scenario, stops, without
from modules.step_trace.lab.mixed_wait_review import compare


def test_same_observations_hide_different_collective_tails():
    cfg, normal_tail = scenario(105, 112)
    _, long_tail = scenario(112, 112)
    assert stops(cfg, normal_tail) == [("phase_candidate", [10, 138])] * 2
    assert stops(cfg, long_tail) == [("review_collective_or_clock", [10])] * 2
    for batch in (normal_tail, long_tail):
        assert stops(cfg, without(batch, "comm_ms")) == stops(cfg, batch)
    slim = without(normal_tail, "comm_ms", "end_ms")
    assert slim == without(long_tail, "comm_ms", "end_ms")
    assert stops(cfg, slim) == [("missing_timing", [10])] * 2
    assert fixture_bounds(cfg, slim) == [(14.6, 12.2)] * 2


def test_short_release_gap_bounds_tail_without_point_estimate():
    cfg, batch = scenario(103, 103)
    slim = without(batch, "comm_ms", "end_ms")
    assert fixture_bounds(cfg, slim) == [(14.6, 3.2)] * 2
    assert stops(cfg, slim) == [("missing_timing", [10])] * 2


def test_independent_local_evidence_survives_missing_collective_summary():
    for size in (1024, 8192):
        result = compare(size)
        assert len(result["expected"]) == 2
        assert result["without_summary"] == result["expected"]
