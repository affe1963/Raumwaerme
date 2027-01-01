"""Non-actuating coordination proposal for a future single RoomSync writer.
No HA dependency, timers, service registration, or write calls. The gate returns
an immutable proposal, never a permission to execute outside the future adapter.
"""
from dataclasses import dataclass
from datetime import timezone
from math import isfinite
from .sync import HeatingState, equal
from .weekly_schedule import WeeklySchedule

@dataclass(frozen=True)
class Proposal:
    status: str
    members: tuple = ()
    target: float | None = None

class ScheduleGatePreview:
    def __init__(self):
        self.key = None
        self.last = None
        self.next = None
        self.last_monotonic = None

    def observe(self, now, plan, sync, states, *, armed=False, paused=False,
                window_clear=False, exclusive=False, celsius=False, sync_quiet=False, verified_targets=None, tick_monotonic=None):
        # The selection, room, and plan identity must remain stable.
        if (not isinstance(plan,WeeklySchedule) or now.tzinfo is None
              or now.utcoffset() is None):
            self.key=self.last=self.next=self.last_monotonic=None
            return Proposal("invalid")
        now=now.astimezone(timezone.utc)
        d=plan.decision(now,paused=paused)
        old_key,self.key=self.key,(plan.plan_key,tuple(sync.members))
        last,self.last=self.last,now
        previous,self.next=self.next,d.next_transition
        last_mono,self.last_monotonic=self.last_monotonic,tick_monotonic
        if armed is not True or d.target is None:
            self.key=self.last=self.next=self.last_monotonic=None
            return Proposal("off")
        if old_key != self.key or last is None:
            return Proposal("observing")
        # No startup, reconfigure, time jump, skipped window or catch-up command.
        if not 0 < (now-last).total_seconds() <= 90:
            return Proposal("gap")
        # Compare actual elapsed time with the wall clock. Even a small NTP
        # step across a boundary is not a genuine observed phase transition.
        # Optional argument keeps this pure model usable without a clock source;
        # the real RoomSync caller always supplies monotonic time.
        if tick_monotonic is not None:
            if (not isinstance(tick_monotonic,(int,float)) or not isinstance(last_mono,(int,float))
                    or not isfinite(tick_monotonic) or not isfinite(last_mono)
                    or tick_monotonic<=last_mono
                    or abs((now-last).total_seconds()-(tick_monotonic-last_mono))>2):
                return Proposal("clock_adjusted")
        if previous is None or not last < previous.astimezone(timezone.utc) <= now:
            return Proposal("waiting")
        next_after_crossing=plan.decision(previous).next_transition
        if next_after_crossing is not None and next_after_crossing.astimezone(timezone.utc)<=now:
            return Proposal("gap")
        # A conflicting/manual transfer or acknowledgement must never be
        # overtaken. Future adapter must consume in the SAME writer/lock,
        # reserve pending before submitting, and validate fresh snapshots again.
        if (window_clear is not True or exclusive is not True or celsius is not True or sync_quiet is not True
                or sync.fault or sync.pending or sync.candidate or sync.conflict):
            return Proposal("blocked")
        if set(states)!=set(sync.members) or not sync.members:
            return Proposal("blocked")
        target=d.target
        if any(not isinstance(s,HeatingState) or not s.supports(target) for s in states.values()):
            return Proposal("blocked")
        # No invented step: if any step is unreported, require target already
        # reported by one selected valve. A new arbitrary schedule target
        # requires a separately agreed capability policy.
        if verified_targets is not None:
            if any(s.step_unreported and target not in verified_targets.get(e, ())
                   for e,s in states.items()):
                return Proposal("unknown_step")
        elif any(s.step_unreported for s in states.values()) and not any(equal(s.target,target) for s in states.values()):
            return Proposal("unknown_step")
        dest=tuple(e for e in sync.members if not equal(states[e].target,target))
        return Proposal("proposal",dest,target) if dest else Proposal("matched")
