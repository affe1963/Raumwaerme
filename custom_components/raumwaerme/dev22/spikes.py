"""Describe recurring excursions, never change the risk thresholds."""
from .prevention import valid

WINDOW = 28*1440


class Spikes:
    def __init__(self,events=()):
        self.events = [tuple(e) for e in events]
        self.last = self.start = self.peak = None

    def sample(self,t,rh,enabled=True):
        self.events = [e for e in self.events if 0<=t-e[0]<WINDOW]
        if not enabled or not valid(rh,1,100):
            self.last = self.start = self.peak = None
            return {}
        if self.last and not 0<t-self.last[0]<=15:
            if t==self.last[0]:
                return self.status(t)
            self.last = self.start = self.peak = None
        if self.start is None and self.last and rh-self.last[1]>=6:
            self.start,self.peak = self.last,rh
        if self.start:
            a,base = self.start
            self.peak = max(self.peak,rh)
            if t-a>120:
                self.start = None
            elif rh<=base+2:
                self.events.append((t,t-a,base,self.peak))
                self.start = None
        self.last = (t,rh)
        return self.status(t)

    def status(self,t):
        weights = [1-(t-e[0])/WINDOW for e in self.events]
        typical = None
        if len(weights)>=3:
            typical = sum(e[1]*w for e,w in zip(self.events,weights))/sum(weights)
        return dict(events=len(weights),typical_minutes=typical,
                    spike=bool(self.start),slow=bool(self.start and typical
                    and t-self.start[0]>typical*1.5))
