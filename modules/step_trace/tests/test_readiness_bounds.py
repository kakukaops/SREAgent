from dataclasses import replace
from itertools import combinations_with_replacement

import pytest

from modules.step_trace.lab.readiness_bounds import Evidence, LocalSpan, screen, tail_upper_ns, host_tail_upper_ns


def span(**overrides):
    return replace(LocalSpan("pack", True, True, True, True, 200_000,
                             True, 3_000_000), **overrides)


def test_local_span_is_only_a_one_sided_screen():
    assert tail_upper_ns(span()) == 3_200_000
    assert screen(span(input_path="cast_copy"), 5_000_000) == "tail_growth_below_limit"
    assert screen(span(), 3_200_000) == "unresolved"
    assert screen(span(span_ns=34_000_000), 5_000_000) == "unresolved"


@pytest.mark.parametrize("change", [
    {"input_path": "flat_no_copy"}, {"before_required_write": False},
    {"wait_link_verified": False}, {"same_stream_generation": False},
    {"direct_sync_verified": False}, {"full_gather_verified": False},
    {"error_ns": -1}, {"span_ns": 0}, {"span_ns": True}, {"error_ns": None},
])
def test_missing_proof_stays_unknown(change):
    assert screen(span(**change), 5_000_000) == "missing_evidence"


def test_exhaustive_integer_order_and_bounded_measurement_error():
    for t, local, last, end, d in combinations_with_replacement(range(9), 5):
        for err in (-1, 0, 1):
            s = span(span_ns=d-t+err, error_ns=1)
            upper = tail_upper_ns(s)
            if upper is not None:
                assert 0 <= end-last <= upper
                if screen(s, 5) == "tail_growth_below_limit":
                    assert end-last < 5


def test_same_local_observation_different_last_rank_and_tail():
    # T=0, local readiness=2, C=4, D=14 on rank 0. Rank 1 also sees
    # readiness 2 relative to its own anchor. Its unknown offset changes R.
    def world(offset):
        ready = [2, 2+offset]
        end = 13
        return (ready[0], ready[1]-offset, 14-4, 14-0), ready.index(max(ready)), end-max(ready)
    assert world(-1) == ((2, 2, 10, 14), 0, 11)
    assert world(9) == ((2, 2, 10, 14), 1, 2)


def test_host_envelope_requires_the_actual_wait_and_local_clock():
    proof = Evidence("pack", True, True, True, True, 200)
    args = dict(before_ns=500, after_ns=4800, same_monotonic_clock=True,
                covered_wait_before_sync=True)
    assert host_tail_upper_ns(proof, **args) == 4500
    assert host_tail_upper_ns(replace(proof, input_path="flat_no_copy"), **args) is None
    for key, value in [("same_monotonic_clock", False), ("covered_wait_before_sync", False),
                       ("after_ns", 500), ("before_ns", -1)]:
        assert host_tail_upper_ns(proof, **{**args, key: value}) is None
