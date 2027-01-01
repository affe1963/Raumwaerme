"""Offline proposed scheduling/evidence adapter. No HA or heater calls.

Fresh is an explicit caller assertion about every required source at this
evaluation. It is not inferred from equal values. Integration must derive it
from source timestamps, and call on every new measurement or next_check.
Missed due time (one-minute lab tolerance) breaks continuous evidence, even
when the next observed values are numerically identical.
"""
from .prevention import Monitor, valid
from .coldspots import Book
from .spikes_doti import Trajectory


class LabRunner:
    def __init__(self, interval=15, saved=None):
        if interval not in (5,15,30,60):
            raise ValueError("Invalid interval")
        self.interval=interval
        self.monitor=Monitor()
        self.spikes=Trajectory((saved or {}).get("events",[]))
        self.book=Book((saved or {}).get("points",[]))
        self.key=self.result=self.time=None
        self.unresolved=(saved or {}).get("warning_open") is True
        self.recheck_clear=None
        self.last_report=None

    def export(self):
        return dict(events=list(self.spikes.events),points=self.book.export(),
                    warning_open=self.unresolved or self.monitor.active)

    def break_evidence(self):
        self.unresolved = self.unresolved or self.monitor.active
        self.recheck_clear = None
        self.monitor.reset()
        self.spikes.reset_open()
        self.key=self.result=None

    def sample(self,t,inside,rh,outside,out_rh,*,fresh,outdoor_fresh=True,learning=True,report=None,wait=30,allow_clear=True,**kw):
        if not valid(t,0,1e12) or (self.time is not None and t<self.time):
            raise ValueError("Invalid or backward replay time")
        if not valid(wait,0,180):
            raise ValueError("Invalid wait")
        self.time=t
        outdoor_ok=(outdoor_fresh is True and valid(outside,-60,60) and valid(out_rh,1,100))
        if not outdoor_ok:
            outside=out_rh=None
            kw.pop("mean",None)
        point=self.book.coldest(inside,outside,**kw) if valid(inside,0,45) else None
        if not (fresh is True and point and valid(inside,0,45) and valid(rh,1,100)
                ):
            self.break_evidence()
            self.spikes.sample(t,None)
            return dict(action="data_missing",next_check=t+5,previous_warning_unresolved=self.unresolved)
        missed=bool(self.result and t>self.result["next_check"]+1)
        if missed:
            self.break_evidence()
        # Only a genuinely new, chronological humidity report may teach.
        # Keep high-water mark across observation resets. Equal report with a
        # contradictory value is invalid learning evidence; stale data cannot
        # become a new anchor after reordering.
        report = t if report is None else report
        if not learning or not valid(report,max(0,t-15),t):
            self.spikes.reset_open()
            trend={}
        elif self.last_report and report < self.last_report[0]:
            self.spikes.reset_open()
            trend={}
        elif self.last_report and report == self.last_report[0]:
            if rh != self.last_report[1]:
                self.spikes.reset_open()
                trend={}
            else:
                trend=self.spikes.status(t)
        else:
            self.last_report=(report,rh)
            trend=self.spikes.sample(report,rh,learning)
        # Learning is diagnostic. Its toggle cannot change risk or warning deadlines.
        key=(inside,rh,outside,out_rh,point,wait)
        m=self.monitor
        # Continued warning is allowed on cached values within the configured
        # monitoring limit. Clearing requires continuous precise evidence.
        if not allow_clear:
            m.clear=self.recheck_clear=None
        if self.result and key==self.key and t<self.result["next_check"] and not self.unresolved:
            # An independently fresh, unchanged value extends the observation
            # only within the proven gap. No silent extension past deadlines.
            if m.last is not None and 0<=t-m.last<=15:
                m.last=t
                delay=5 if trend.get("spike") else self.interval
                self.result["next_check"]=min(self.result["next_check"],t+delay)
                return dict(self.result,trend=trend)
        # A long, timely quiet interval is allowed, but never carries safety
        # evidence over a gap >15 min. The original monitor remains unchanged.
        self.key=key
        r=m.sample(t,inside,rh,enabled=True,automatic=False,wall=point[0],
                   outside=(outside,out_rh) if outdoor_ok else None,wait=wait)
        if not allow_clear:
            m.clear=self.recheck_clear=None
        if self.unresolved:
            if m.active:
                self.unresolved=False
                self.recheck_clear=None
            elif allow_clear and r["wall_rh"] < 75:
                if self.recheck_clear is None:
                    self.recheck_clear=t
                if t-self.recheck_clear>=60:
                    self.unresolved=False
                    self.recheck_clear=None
            else:
                self.recheck_clear=None
        delay=5 if trend.get("spike") or r["wall_rh"]>=70 or m.active or self.unresolved else self.interval
        deadlines=[t+delay]
        for level,duration in ((70,360),(75,180),(80,60),(90,15)):
            if level in m.since:
                deadlines.append(m.since[level]+duration)
        if m.clear is not None:
            deadlines.append(m.clear+60)
        if m.asked is not None:
            deadlines.append(m.asked+wait)
        # Risk evidence survives an outdoor outage. Advice does not.
        if not outdoor_ok and m.active and r.get("action")!="observe_recovery":
            r["action"]="check_outdoor"
        self.result=dict(r,point=point,outdoor_valid=outdoor_ok,previous_warning_unresolved=self.unresolved,next_check=min(d for d in deadlines if d>t))
        return dict(self.result,trend=trend)
