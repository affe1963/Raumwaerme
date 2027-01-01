"""Experimental, diagnostic-only trajectory learner. No risk or actuator API.

Thresholds for replay, NOT validated safe humidity limits.
Time in monotonic UTC minutes; caller must validate observation freshness.
"""
from collections import deque
from .prevention import valid
from .spikes import WINDOW

RISE = 6
LOOKBACK = 360
MAX_GAP = 15
RECOVERY = 2
MAX_EVENT = 480
MAX_EVENTS = 256


class Trajectory:
    def __init__(self, events=()):
        self.events = []
        for e in events:
            if (isinstance(e, (tuple, list)) and len(e) == 4
                and valid(e[0], 0, 1e12) and valid(e[1], 0, MAX_EVENT)
                and valid(e[2], 1, 100) and valid(e[3], 1, 100)
                and e[3]-e[2] >= RISE):
                self.events.append(tuple(e))
        self.events = sorted(set(self.events))[-MAX_EVENTS:]
        self.reset_open()

    def reset_open(self):
        self.last = self.start = self.peak = self.return_since = None
        self.history = deque()
        self.kind = None

    def prune(self, t):
        self.events = [e for e in self.events if 0 <= t-e[0] < WINDOW][-MAX_EVENTS:]

    def sample(self, t, rh, enabled=True):
        if not valid(t, 0, 1e12):
            self.reset_open()
            return {}
        self.prune(t)
        if not enabled or not valid(rh, 1, 100):
            self.reset_open()
            return {}
        if self.last:
            gap = t-self.last[0]
            if gap == 0:
                # Duplicate evaluations aren't observations of a duration.
                if rh != self.last[1]:
                    self.reset_open()
                else:
                    return self.status(t)
            elif not 0 < gap <= MAX_GAP:
                self.reset_open()
        if self.start is None:
            while self.history and t-self.history[0][0] > LOOKBACK:
                self.history.popleft()
            if self.history:
                base = min(self.history, key=lambda x: (x[1], -x[0]))
                if rh-base[1] >= RISE:
                    self.start, self.peak = base, rh
                    self.kind = "fast" if self.last and rh-self.last[1] >= RISE else "gradual"
        if self.start is not None:
            a, base = self.start
            self.peak = max(self.peak, rh)
            if rh <= base+RECOVERY:
                if self.return_since is None:
                    self.return_since = t
                elif t-self.return_since >= 5:
                    if t-a <= MAX_EVENT:
                        self.events.append((t,t-a,base,self.peak))
                        self.prune(t)
                    self.reset_open()
            else:
                self.return_since = None
        # Max six hours, and bounded even with sub-minute input.
        self.history.append((t,rh))
        while self.history and (t-self.history[0][0] > LOOKBACK or len(self.history)>200):
            self.history.popleft()
        self.last = t,rh
        return self.status(t)

    def status(self,t):
        self.prune(t)
        weights = [1-(t-e[0])/WINDOW for e in self.events]
        typical = None
        if len(weights)>=3 and sum(weights)>0:
            typical = sum(e[1]*w for e,w in zip(self.events,weights))/sum(weights)
        duration = t-self.start[0] if self.start else 0
        return dict(events=len(weights),typical_minutes=typical,
                    spike=self.start is not None,kind=self.kind,
                    persistent=bool(self.start and duration>MAX_EVENT),
                    slow=bool(self.start and (duration>MAX_EVENT or
                       (typical is not None and duration>typical*1.5))))
