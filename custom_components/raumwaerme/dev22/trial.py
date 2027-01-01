"""Offline replay adapter. No HA state or service access."""
from .prevention import Monitor, valid
from .coldspots import Book
from .spikes import Spikes


class Trial:
    def __init__(self,interval=15,saved=None):
        if interval not in (5,15,30,60):
            raise ValueError("Invalid interval")
        self.interval = interval
        self.monitor = Monitor()
        self.spikes = Spikes((saved or {}).get("events",[]))
        self.book = Book((saved or {}).get("points",[]))
        self.key = self.result = self.time = None

    def export(self):
        return dict(events=list(self.spikes.events),points=self.book.export())

    def sample(self,t,inside,rh,outside,out_rh,*,fresh=True,learning=True,**kw):
        if self.time is not None and t<self.time:
            raise ValueError("Replay must be chronological")
        self.time = t
        point = self.book.coldest(inside,outside,**kw)
        if not (fresh and point and valid(inside,0,45) and valid(rh,1,100)
                and valid(outside,-60,60) and valid(out_rh,1,100)):
            self.monitor.reset()
            self.spikes.sample(t,None)
            self.key = None
            return dict(action="data_missing",next_check=t+5)
        trend = self.spikes.sample(t,rh,learning)
        key = (inside,rh,outside,out_rh,point,learning)
        # New measurements always bypass the periodic check.
        if key!=self.key or t>=self.result["next_check"]:
            self.key = key
            m = self.monitor
            r = m.sample(t,inside,rh,enabled=True,automatic=False,wall=point[0],
                         outside=(outside,out_rh),wait=30)
            delay = 5 if trend.get("spike") or r["wall_rh"]>=70 or m.active else self.interval
            deadlines = [t+delay]
            for level,duration in ((70,360),(75,180),(80,60),(90,15)):
                if level in m.since:
                    deadlines.append(m.since[level]+duration)
            if m.clear is not None:
                deadlines.append(m.clear+60)
            if m.asked is not None:
                deadlines.append(m.asked+30)
            self.result = dict(r,point=point,next_check=min(d for d in deadlines if d>t))
        return dict(self.result,trend=trend)
