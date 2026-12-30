"""Offline, conditional gain bounds for a fixed chain of max joins (milliseconds)."""
from math import isfinite

from .observation_points import MODES, example


def bounds(extra, joins, *, verified=False):
    """Each join is (affected arrival, other arrivals, complete membership).
    Partial rivals give an upper bound only. No extrapolation to unobserved rivals.
    All inputs are nominal times, not confidence intervals.
    """
    def valid(v):
        return type(v) in (float, int) and isfinite(v) and v >= 0

    if verified is not True or not valid(extra) or not joins:
        return None
    upper = extra
    complete = True
    for arrival, rivals, covered in joins:
        if not valid(arrival) or type(covered) is not bool or not all(map(valid, rivals)):
            return None
        if covered and not rivals:
            return None
        if rivals:
            upper = min(upper, max(0, arrival - max(rivals)))
        complete &= covered
    return (upper if complete else 0, upper)


def replay(mode, *, omit_parallel=False):
    x = example(mode)
    joins = [(x["S"], [x["D"]], True), (x["E"], [x["N"]], True),
             (x["T"], [x["Q"]], True)]
    # Only for the verified final join U=max(F,P) with no work after it.
    if omit_parallel and x["F"] < x["U"]:
        joins.append((x["F"], [x["U"]], True))
    else:
        joins.append((x["F"], [] if omit_parallel else [x["P"]], not omit_parallel))
    return bounds(x["K"]-x["C"]-x["healthy_compute"], joins, verified=True)


if __name__ == "__main__":
    for mode in MODES:
        print(mode, "complete", replay(mode), "without P", replay(mode, omit_parallel=True))
