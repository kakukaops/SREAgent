"""Offline only. Bound a single AllGather tail without comparing rank clocks."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Evidence:
    # All evidence must refer to the same preselected operation and consumer.
    input_path: str
    before_required_write: bool
    wait_link_verified: bool
    direct_sync_verified: bool
    full_gather_verified: bool
    error_ns: int


@dataclass(frozen=True)
class LocalSpan(Evidence):
    same_stream_generation: bool
    span_ns: int


def _verified(sample: Evidence):
    return (sample.input_path in ("pack", "cast_copy")
            and all(x is True for x in (
                sample.before_required_write, sample.wait_link_verified,
                sample.direct_sync_verified, sample.full_gather_verified))
            and type(sample.error_ns) is int and sample.error_ns >= 0)


def tail_upper_ns(sample: LocalSpan):
    """T <= R_local <= max(R_i) <= E_local <= D, so E_local-max(R_i) <= D-T."""
    if (not _verified(sample) or sample.same_stream_generation is not True
            or type(sample.span_ns) is not int or sample.span_ns <= 0):
        return None
    return sample.span_ns + sample.error_ns


def screen(sample: LocalSpan, limit_ns: int):
    """Healthy tail is nonnegative. No inference of device or node fault."""
    if type(limit_ns) is not int or limit_ns <= 0:
        raise ValueError("positive threshold required")
    upper = tail_upper_ns(sample)
    if upper is None:
        return "missing_evidence"
    return "tail_growth_below_limit" if upper < limit_ns else "unresolved"


def host_tail_upper_ns(sample: Evidence, *, before_ns, after_ns,
                       same_monotonic_clock, covered_wait_before_sync):
    """Host envelope only. Pass the host clock's total duration error in sample.
    A verified existing consumer-stream sync can cover a different input stream.
    """
    if (not _verified(sample) or same_monotonic_clock is not True or covered_wait_before_sync is not True
            or type(before_ns) is not int or type(after_ns) is not int
            or before_ns < 0 or after_ns <= before_ns):
        return None
    return after_ns-before_ns + sample.error_ns
