"""A bounded second schedule. Both boundaries use the existing single writer."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from .weekly_schedule import WeeklySchedule, BERLIN

@dataclass(frozen=True)
class Period(WeeklySchedule):
    guest: WeeklySchedule = None
    start: float = 0
    end: float = 0

    @property
    def plan_key(self):
        return (super().plan_key,self.guest.plan_key,self.start,self.end)

    def decision(self, now, *, paused=False, override=None):
        stamp=now.timestamp()
        active=self.start<=stamp<self.end
        decide=self.guest.decision if active else super().decision
        result=decide(now,paused=paused,override=override)
        if stamp>=self.end:
            return result
        edge=datetime.fromtimestamp(self.end if active else self.start,timezone.utc)
        if result.next_transition is None or edge.timestamp()<result.next_transition.timestamp():
            return replace(result,next_transition=edge.astimezone(BERLIN))
        return result

def wrap(base,visit,normalize):
    if not visit:
        return base
    cfg,w=normalize(visit["plan"])
    guest=WeeklySchedule(base.room_id,True,cfg["schedule_comfort"],cfg["schedule_setback"],w)
    start,end=visit["start"],visit["end"]
    if not 0<start<end<253402214400:
        raise ValueError("Dauer")
    return Period(base.room_id,True,base.comfort_target,base.setback_target,base.windows,guest,start,end)
