"""Optional per-room ventilation/moisture evidence; preview, no device writes."""
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from statistics import median
from .prevention import sat

WINDOW_SEC = 600
MIN_BASELINE_AGE = 120
MIN_POLL_SEC = 30
MAX_SAMPLES = 24
MAX_CONTACTS = 16
RECOVERY_SEC = 900
# Pilot assumptions, not calibrated detection thresholds.
TEMP_DROP = 0.8
AH_DROP = 1.0
AH_RISE = 1.5
RH_RISE = 8.0


def valid(value, low, high):
    return type(value) in (int, float) and isfinite(value) and low <= value <= high


def absolute_humidity(temp, rh):
    """Approximate g/m³ from concurrent temperature and relative humidity."""
    return 216.7 * sat(temp) * rh / 100 / (temp + 273.15)


@dataclass(frozen=True)
class EventResult:
    hint: str
    learning_eligible: bool
    contact_pause_proposal: bool = False  # only with an actual open configured contact


class RoomEvents:
    def __init__(self, *, enabled=False, contacts=(), shower_hint=False, pause_on_open=False):
        if any(type(x) is not bool for x in (enabled, shower_hint, pause_on_open)):
            raise ValueError("Optionen müssen ausdrücklich aktiviert werden")
        if (not isinstance(contacts, (tuple, list)) or len(contacts) > MAX_CONTACTS
                or any(not isinstance(x, str) or not x or len(x) > 255 for x in contacts)
                or len(set(contacts)) != len(contacts)):
            raise ValueError("Ungültige Tür-/Fensterkontakte")
        self.enabled, self.contacts = enabled, tuple(contacts)
        self.shower_hint, self.pause_on_open = shower_hint, pause_on_open
        self.samples = deque(maxlen=MAX_SAMPLES)
        self.last = None
        self.hold_until = None
        self.was_open = False

    def observe(self, ts, temperature, humidity=None, *, contact_states=None,
                temperature_fresh=True, humidity_fresh=True):
        if not self.enabled:
            return EventResult("disabled", True)
        if not valid(ts, 0, 10**12):
            self.samples.clear()
            return EventResult("data_missing", False)
        if self.last is not None and (ts < self.last or ts - self.last > WINDOW_SEC):
            self.samples.clear()
            self.hold_until = ts + RECOVERY_SEC
        states = contact_states if isinstance(contact_states, Mapping) else {}
        values = [states.get(c) for c in self.contacts]
        if "open" in values:
            self.samples.clear()
            self.was_open = True
            self.last = ts
            return EventResult("contact_open", False, self.pause_on_open)
        if any(x != "closed" for x in values):
            self.samples.clear()
            self.hold_until = ts + RECOVERY_SEC
            self.last = ts
            return EventResult("contact_unknown", False)
        if self.was_open:
            self.was_open = False
            self.hold_until = ts + RECOVERY_SEC
        if not (temperature_fresh is True and valid(temperature, -10, 55)):
            self.samples.clear()
            self.last = ts
            self.hold_until = ts + RECOVERY_SEC
            return EventResult("data_missing", False)
        rh = humidity if humidity_fresh is True and valid(humidity, 1, 100) else None
        ah = absolute_humidity(temperature, rh) if rh is not None else None
        while self.samples and ts - self.samples[0][0] > WINDOW_SEC:
            self.samples.popleft()
        base = [x for x in self.samples if MIN_BASELINE_AGE <= ts-x[0]]
        self.last = ts
        hint = None
        if len(base) >= 2:
            dt = temperature - median([x[1] for x in base])
            humidity_base = [x for x in base if x[2] is not None]
            drh = dah = None
            if rh is not None and len(humidity_base) >= 2:
                drh = rh - median([x[2] for x in humidity_base])
                dah = ah - median([x[3] for x in humidity_base])
            if dah is not None and drh is not None and dah >= AH_RISE and drh >= RH_RISE:
                hint = "possible_shower" if self.shower_hint else "rapid_moisture_rise"
            elif dt <= -TEMP_DROP or (dah is not None and dah <= -AH_DROP):
                hint = "possible_ventilation"
        if not self.samples or ts - self.samples[-1][0] >= MIN_POLL_SEC:
            self.samples.append((ts, temperature, rh, ah))
        if hint:
            self.hold_until = ts + RECOVERY_SEC
            return EventResult(hint, False)
        if self.hold_until is not None and ts < self.hold_until:
            return EventResult("recovery", False)
        if len(base) < 2:
            return EventResult("warming_up", False)
        return EventResult("stable", True)
