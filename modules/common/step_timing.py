"""Bounded timing statistics for one pre-partitioned run/attempt/workload.

All values must use the same unit. Callers, not the clock, identify distinct
updates. A monitor snapshot alone never establishes an optimizer step ID.
"""
from collections import deque
from math import isfinite, isclose
from statistics import median

MIN_HEALTHY = 5
HISTORY = 100
RECENT = 10
SHORT = 5
SUSTAINED = 3


def above(value, bound):
    return value > bound and not isclose(value, bound, rel_tol=1e-12)


def boundaries(samples, minimum_change=.10):
    if len(samples) < MIN_HEALTHY:
        raise ValueError("insufficient_step_history")
    if not all(type(x) in (int, float) and isfinite(x) and x>0 for x in samples):
        raise ValueError("invalid_step_duration")
    if not isfinite(minimum_change) or minimum_change <= 0:
        raise ValueError("invalid relative change")
    center = median(samples)
    noise = 3 * median(abs(x-center) for x in samples) / .6745
    return center, center + max(noise, center*minimum_change), noise


def progress_limit(intervals):
    """Upper bound for lack of progress. Distinct completion times may skip steps."""
    center, bound, _ = boundaries(intervals[-HISTORY:])
    return max(2*center, bound)


class StepHistory:
    """One bounded long reference and a short observation window, without lookahead."""
    def __init__(self, healthy, *, minimum_change=.10):
        self.history = deque(healthy, maxlen=HISTORY)
        self.minimum_change = minimum_change
        self.anchor, _, self.noise = boundaries(self.history, minimum_change)
        self.frozen = False
        self.interrupt()

    def interrupt(self):
        self.recent = deque(maxlen=RECENT)
        self.run = 0
        self.previous = None
        self.first = None
        self.recovered = 0

    def observe(self, step, value):
        if type(step) is not int or step < 0 or type(value) not in (int,float) or not isfinite(value) or value<=0:
            raise ValueError("invalid Step timing")
        if self.previous is not None:
            if step <= self.previous:
                raise ValueError("expected distinct ordered steps")
            if step != self.previous+1:
                self.interrupt()
        self.previous = step
        center, bound, _ = boundaries(self.history, self.minimum_change)
        slow = above(value, bound)
        self.recent.append((step, value, slow))
        if slow and not self.run:
            self.first = step
        self.run = self.run+1 if slow else 0
        hits = [i for i,_,hit in self.recent if hit]
        short = [v for _,v,_ in self.recent][-SHORT:]
        # Retain the pre-window anchor as a guard against gradually learning a slowdown.
        drift_limit = self.anchor+max(self.anchor*.05,self.noise)
        drift = (len(short)==SHORT and all(above(b,a) for a,b in zip(short, short[1:]))
                 and above(median(short),drift_limit))
        pattern = None
        if self.run >= SUSTAINED:
            pattern = "sustained"
        elif slow and len(hits)>=2:
            pattern = "intermittent" if hits[-1]-hits[-2]>1 else "short"
        elif slow:
            pattern = "spike" if value >= center*1.5 else "isolated"
        elif drift:
            pattern = "drift"
        if slow or drift:
            self.frozen = True
            self.recovered = 0
        elif self.frozen:
            self.recovered = self.recovered+1 if not above(value,drift_limit) else 0
            if self.recovered >= SUSTAINED:
                self.frozen = False
        result = dict(center=center, limit=bound, history_count=len(self.history),
                      pattern=pattern, drift=drift, slow=slow, run=self.run,
                      first=self.first if slow else None, hits=hits if slow else [],
                      frozen=self.frozen, short_center=median(short), drift_limit=drift_limit)
        if not self.frozen and not above(value,drift_limit):
            self.history.append(value)
        return result
