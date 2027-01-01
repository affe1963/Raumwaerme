"""Pure simulation. One state per (site, area, room). No service calls."""
from dataclasses import dataclass, field
from math import exp, log, ceil, isfinite


def sat(t):
    return 6.112 * exp(17.62*t/(243.12+t))


def inverse(p):
    x = log(p/6.112)
    return 243.12*x/(17.62-x)


def valid(x, low, high):
    return type(x) in (float, int) and low <= x <= high and isfinite(x)


@dataclass
class Monitor:
    since: dict = field(default_factory=dict)
    asked: int | None = None
    last: int | None = None
    active: bool = False
    clear: int | None = None

    def reset(self):
        self.since.clear()
        self.asked = self.last = self.clear = None
        self.active = False

    def sample(self, minute, t, rh, *, enabled=False, automatic=False,
               offset=1, wall=None, outside=None, away=False, asleep=False,
               wait=30, base=17, reserve=1, cap=24, rise=3, fresh=True):
        """Monotonic minutes. Outdoor input (°C, RH) must be fresh or None.
        base is the unmodified schedule target, never the previous boost.
        """
        if not enabled:
            self.reset()
            return dict(action='off')
        if not (fresh and valid(minute,0,10**12) and valid(t,0,45)
                and valid(rh,1,100) and valid(offset,0,25)
                and (wall is None or valid(wall,-25,55))
                and valid(wait,0,1440) and valid(base,5,30)
                and valid(cap,5,30) and valid(reserve,0,5) and valid(rise,0,10)):
            self.reset()
            return dict(action='check_input')
        if self.last is not None and not 0 <= minute-self.last <= 15:
            self.reset()
        self.last = minute
        surface = t-offset if wall is None else wall
        p = sat(t)*rh/100
        wet = p*100/sat(surface)
        result = dict(wall_rh=round(min(wet,100),2), dew=round(inverse(p),2))
        for threshold, duration in [(70,360),(75,180),(80,60),(90,15),(100,0)]:
            if wet + 1e-8 < threshold:
                self.since.pop(threshold,None)
            elif minute-self.since.setdefault(threshold,minute) >= duration:
                if threshold >= 80:
                    self.active = True
                result['level'] = threshold
        if not self.active:
            return dict(result,action='observe' if 'level' in result else 'monitor')
        if wet < 75:
            if self.clear is None:
                self.clear = minute
            if minute-self.clear >= 60:
                self.reset()
                return dict(result,action='resume_schedule')
            return dict(result,action='observe_recovery')
        self.clear = None
        if outside is None or len(outside)!=2 or not valid(outside[0],-60,60) or not valid(outside[1],1,100):
            self.asked = None
            return dict(result,action='check_outdoor')
        if not (away or asleep) and sat(outside[0])*outside[1]/100 < p-0.5:
            if self.asked is None:
                self.asked = minute
            if minute-self.asked < wait:
                return dict(result,action='ventilate')
        if not automatic:
            return dict(result,action='warn')
        # Fixed wall delta is an estimate, including when derived from a sensor.
        required = ceil(2*(inverse(p/.75)+max(0,t-surface)+reserve))/2
        limit = min(cap,base+rise)
        target = min(required,limit)
        if target <= max(base,t):
            return dict(result,action='check_effect')
        return dict(result,action='simulate_boost',target=target,limited=required>limit)


@dataclass(frozen=True)
class Recipient:
    user: str
    scopes: frozenset  # exact (site, area, source) tuples from trusted config
    channels: tuple
    escalation_only: bool = False
    critical_override: bool = False


class Incident:
    """Isolated incident ledger. Caller must authenticate each principal."""
    def __init__(self, scope, start):
        self.scope, self.start = scope, start
        self._events, self._last = [], {}
        self.closed = False

    def history(self, principal):
        if self.scope not in principal.scopes:
            raise PermissionError
        return tuple(e for e in self._events if e[1] == principal.user)

    def acknowledge(self, principal, minute):
        if self.closed or not self.history(principal):
            raise PermissionError
        self._events.append((minute,principal.user,'ack','local'))

    def route(self, minute, recipients, *, critical=False, resolved=False,
              quiet=(), escalate=90, repeat=30):
        if self.closed or minute < self.start:
            return []
        sent = []
        for r in recipients:
            if self.scope not in r.scopes:
                continue
            if resolved:
                if r.user not in self._last:
                    continue
                level = 'clear'
            else:
                if r.escalation_only and not critical and minute-self.start < escalate:
                    continue
                if r.user in quiet and not (critical and r.critical_override):
                    continue
                level = 'critical' if critical else 'warning'
                last = self._last.get(r.user)
                if last and last[1]==level and minute-last[0] < repeat:
                    continue
            for channel in set(r.channels) & {'email','push'}:
                sent.append((minute,r.user,level,'simulated:'+channel))
                self._last[r.user] = minute,level
        self.closed = resolved
        self._events.extend(sent)
        return sent
