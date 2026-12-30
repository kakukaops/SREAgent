"""Offline sensitivity checks. No device calls or changes to online classification."""
from math import isfinite

from .phase_check import audit, example


def interval(row):
    """Bounds on compute for an ordered span with independently bounded other work."""
    def valid(x):
        return type(x) in (float, int) and isfinite(x) and x >= 0

    duration, error, other = (row.get(k) for k in ("span_ms", "error_ms", "max_other_ms"))
    if not valid(duration) or duration == 0 or not valid(error):
        raise ValueError("invalid elapsed time or total error")
    if other is not None and not valid(other):
        raise ValueError("invalid non-compute upper bound")
    return (0 if other is None else max(0, duration-error-other), duration+error)


def excess(healthy, incident):
    """Conditional, same work and identity. No inference about a device fault."""
    a, b = interval(healthy)
    c, d = interval(incident)
    return c-b, d-a


def coverage(pattern, width=3, required=2, *, require_target=False):
    """All possible starting offsets for one fixed observation point."""
    if (type(pattern) is not str or not pattern or set(pattern) - set("01")
            or type(width) is not int or type(required) is not int or not 0 < required <= width):
        raise ValueError("invalid schedule or window")
    counts = [sum(pattern[(offset+j) % len(pattern)] == "1" for j in range(width))
              for offset in range(len(pattern))]
    hits = sum(count >= required and (not require_target or pattern[(offset+width-1) % len(pattern)] == "1")
               for offset, count in enumerate(counts))
    return min(counts), hits, len(counts)


if __name__ == "__main__":
    for pattern in ("1"+"0"*19, "11"+"0"*38, "10", "110", "1"):
        print(pattern, coverage(pattern), coverage(pattern, require_target=True))
    base = dict(span_ms=60, error_ms=1, max_other_ms=0)
    for other in (None, 20, 4, 0):
        print("other upper bound", other, "extra ms", excess(base, dict(base, span_ms=80, max_other_ms=other)))
    print("unverified span", audit(dict(example()[0], wait_excluded=False)))
