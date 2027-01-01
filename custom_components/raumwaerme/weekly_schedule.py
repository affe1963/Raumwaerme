"""Pure local weekly heating-plan model. No Home Assistant or device writes.

Windows use local wall time in Europe/Berlin; intervals are half-open. During
the spring clock jump missing wall times are skipped. During the autumn clock
change the repeated wall times follow the same weekly plan in both occurrences.
The next transition is always an actual instant at which the phase changes.
"""
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
import re
from zoneinfo import ZoneInfo

from .night import temperature

BERLIN = ZoneInfo("Europe/Berlin")
UTC = timezone.utc
DAY_MINUTES = 24 * 60
WEEK_MINUTES = 7 * DAY_MINUTES
MAX_WINDOWS_PER_DAY = 12
MAX_WINDOWS = 7 * MAX_WINDOWS_PER_DAY


def _minute(value, *, end=False):
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{2}:[0-9]{2}", value) is None:
        raise ValueError("Zeit im Format HH:MM angeben")
    hours, minutes = map(int, value.split(":"))
    if end and (hours, minutes) == (24, 0):
        return DAY_MINUTES
    if not 0 <= hours < 24 or not 0 <= minutes < 60:
        raise ValueError("Ungültige Uhrzeit")
    return hours * 60 + minutes


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Datum und Uhrzeit mit Zeitzone erforderlich")
    return value.astimezone(UTC)


def _local_minute(instant):
    local = instant.astimezone(BERLIN)
    return local.weekday() * DAY_MINUTES + local.hour * 60 + local.minute


def _offset(instant):
    return instant.astimezone(BERLIN).utcoffset()


def _clock_jumps(start, stop):
    """UTC instants of Berlin offset changes; no two changes in 12 hours.

    Search at most 15 days in bounded twelve-hour steps. Resolve the actual
    transition to the second, rather than approximating the wall time.
    """
    left = start.replace(microsecond=0)
    while left < stop:
        right = min(left + timedelta(hours=12), stop)
        if _offset(left) != _offset(right):
            lo, hi = left, right
            offset = _offset(left)
            while hi - lo > timedelta(seconds=1):
                seconds = int((hi - lo).total_seconds()) // 2
                mid = lo + timedelta(seconds=max(1, seconds))
                if _offset(mid) == offset:
                    lo = mid
                else:
                    hi = mid
            yield hi
        left = right


@dataclass(frozen=True)
class HeatingWindow:
    """Monday=0 through Sunday=6; 24:00 is a permitted end, not a start."""

    day: int
    start: str
    end: str

    def __post_init__(self):
        if type(self.day) is not int or not 0 <= self.day <= 6:
            raise ValueError("Wochentag muss zwischen 0 und 6 liegen")
        first = _minute(self.start)
        last = _minute(self.end, end=True)
        if first == last:
            raise ValueError("Heizbeginn und Heizende müssen verschieden sein")

    def minutes(self):
        first = _minute(self.start)
        last = _minute(self.end, end=True)
        if last < first:
            last += DAY_MINUTES
        base = self.day * DAY_MINUTES
        return range(base + first, base + last)


@dataclass(frozen=True)
class ManualOverride:
    """An explicitly requested temporary setpoint, tied to one unchanged plan."""

    target: float
    started_utc: datetime
    expires_utc: datetime
    plan_key: tuple = field(repr=False)

    def __post_init__(self):
        object.__setattr__(self, "target", temperature(self.target))
        object.__setattr__(self, "started_utc", _utc(self.started_utc))
        object.__setattr__(self, "expires_utc", _utc(self.expires_utc))
        if self.expires_utc <= self.started_utc:
            raise ValueError("Manuelle Temperaturänderung braucht eine spätere Endzeit")


@dataclass(frozen=True)
class ScheduleDecision:
    # target=None is a deliberate no-command state. The scheduled phase remains
    # available even when stopped so a UI can preview the configured plan.
    mode: str
    target: float | None
    scheduled_phase: str
    scheduled_target: float
    next_transition: datetime | None


@dataclass(frozen=True)
class WeeklySchedule:
    room_id: str
    enabled: bool = False
    comfort_target: float = 21
    setback_target: float = 17
    windows: tuple[HeatingWindow, ...] = ()
    _week: bytes = field(init=False, repr=False, compare=False)
    _boundaries: tuple[int, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if not isinstance(self.room_id, str) or not self.room_id.strip() or len(self.room_id) > 128:
            raise ValueError("Eindeutige Raum-ID erforderlich")
        if type(self.enabled) is not bool:
            raise ValueError("Zeitplan ausdrücklich ein- oder ausschalten")
        object.__setattr__(self, "comfort_target", temperature(self.comfort_target))
        object.__setattr__(self, "setback_target", temperature(self.setback_target))
        if self.setback_target > self.comfort_target:
            raise ValueError("Absenktemperatur darf Komforttemperatur nicht überschreiten")
        if not isinstance(self.windows, (tuple, list)) or len(self.windows) > MAX_WINDOWS:
            raise ValueError("Zu viele oder ungültige Heizzeitfenster")
        windows = tuple(self.windows)
        object.__setattr__(self, "windows", windows)
        week = bytearray(WEEK_MINUTES)
        daily_counts = [0] * 7
        for window in windows:
            if not isinstance(window, HeatingWindow):
                raise ValueError("Ungültiges Heizzeitfenster")
            daily_counts[window.day] += 1
            if daily_counts[window.day] > MAX_WINDOWS_PER_DAY:
                raise ValueError("Zu viele Heizzeitfenster pro Tag")
            for minute in window.minutes():
                index = minute % WEEK_MINUTES
                if week[index]:
                    raise ValueError("Heizzeitfenster überschneiden sich")
                week[index] = 1
        object.__setattr__(self, "_week", bytes(week))
        object.__setattr__(self, "_boundaries", tuple(
            minute for minute in range(WEEK_MINUTES)
            if week[minute] != week[(minute - 1) % WEEK_MINUTES]
        ))

    @property
    def plan_key(self):
        """Stable key for one room and semantic configuration, not window order."""
        return (self.room_id, self.enabled, self.comfort_target,
                self.setback_target, self._week[0], self._boundaries)

    def _heating_at(self, instant):
        return bool(self._week[_local_minute(instant)])

    def phase_at(self, now):
        return "comfort" if self._heating_at(_utc(now)) else "setback"

    def next_transition(self, now):
        """Next phase change in Berlin time (fold preserved), strictly after now.

        Search actual candidate instants of each recurring wall-clock boundary
        plus UTC clock jumps. Fifteen days cover a skipped weekly recurrence.
        Adjacent windows merge into the same phase without spurious transitions.
        """
        now = _utc(now)
        if not self._boundaries:
            return None
        local_day = now.astimezone(BERLIN).date()
        horizon = now + timedelta(days=15)
        candidates = set(_clock_jumps(now, horizon))
        by_day = [[] for _ in range(7)]
        for boundary in self._boundaries:
            day, minute = divmod(boundary, DAY_MINUTES)
            by_day[day].append(minute)
        for offset in range(16):
            day = local_day + timedelta(days=offset)
            for minute in by_day[day.weekday()]:
                hour, minute = divmod(minute, 60)
                wall = datetime.combine(day, time(hour, minute))
                for fold in (0, 1):
                    candidate = wall.replace(tzinfo=BERLIN, fold=fold).astimezone(UTC)
                    # A nonexistent spring wall time cannot create an event.
                    if candidate.astimezone(BERLIN).replace(tzinfo=None) == wall:
                        candidates.add(candidate)
        for candidate in sorted(candidates):
            if now < candidate <= horizon and (
                self._heating_at(candidate - timedelta(microseconds=1))
                != self._heating_at(candidate)
            ):
                return candidate.astimezone(BERLIN)
        return None

    def manual_override(self, now, target):
        now = _utc(now)
        if not self.enabled:
            raise ValueError("Zeitplan ist ausgeschaltet")
        change = self.next_transition(now)
        if change is None:
            raise ValueError("Kein nächster Zeitwechsel: Zeitplan stattdessen pausieren")
        return ManualOverride(target, now, change, self.plan_key)

    def decision(self, now, *, paused=False, override=None):
        """Compute a preview only. Never invoke a service or mutate room data."""
        now = _utc(now)
        if type(paused) is not bool:
            raise ValueError("Ungültiger Pausenzustand")
        if override is not None and not isinstance(override, ManualOverride):
            raise ValueError("Ungültige manuelle Temperaturänderung")
        phase = self.phase_at(now)
        scheduled = self.comfort_target if phase == "comfort" else self.setback_target
        change = self.next_transition(now)
        mode, target = phase, scheduled
        if not self.enabled:
            mode, target = "disabled", None
        elif paused:
            mode, target = "paused", None
        elif override is not None and (
            override.plan_key == self.plan_key
            and override.started_utc <= now < override.expires_utc
            # A constructed or stale override must never survive a plan change
            # or claim an arbitrary later end time.
            and change is not None and _utc(change) == override.expires_utc
        ):
            mode, target = "manual", override.target
        return ScheduleDecision(mode, target, phase, scheduled, change)
