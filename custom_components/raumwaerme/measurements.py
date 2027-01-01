"""Read-only HA climate and room temperature interpretation, all outputs in °C."""
from dataclasses import dataclass
from math import isfinite
from .sensor_freshness import report_timestamp, PRECISION_AGE

MODES = ("external", "thermostats", "auto_external", "auto_thermostats")
MAX_AGE = 7200
RECOVERY_SECONDS = 120
MAX_SPREAD = 4.0


def celsius(value, unit):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
        if not isfinite(n):
            return None
        if unit in ("°F", "F"):
            return (n - 32) * 5 / 9
        if unit in ("°C", "C"):
            return n
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def fresh(state, now, max_age=MAX_AGE):
    stamp = report_timestamp(state)
    return stamp is not None and 0 <= now-stamp <= max_age


def bounded(value, unit, low, high):
    t = celsius(value, unit)
    return t if t is not None and low <= t <= high else None


def climate_reading(entity, state, unit, now):
    """Use only the explicitly reported heat setpoint; never use a cooling target or actual as target."""
    mode = str(state.state) if state is not None else "missing"
    a = state.attributes if state is not None else {}
    action = a.get("hvac_action")
    actual = bounded(a.get("current_temperature"), unit, -10, 55)
    available = mode not in ("missing", "unknown", "unavailable")
    activity_fresh = fresh(state, now, PRECISION_AGE)
    current = actual if available and activity_fresh else None
    d = {"entity_id": entity, "mode":mode, "action":action,
         "actual":current, "activity_fresh":activity_fresh, "heat_target":None, "cool_target":None,
         "error":None, "actual_error":None if current is not None else "Istwert fehlt, ungültig oder veraltet"}
    if not available:
        d["error"] = "Entität fehlt oder Zustand " + mode
        return d
    if mode not in ("heat", "heat_cool"):
        d["error"] = "Kein Heizmodus: " + mode
        return d
    if mode == "heat_cool":
        low = bounded(a.get("target_temp_low"), unit, 5, 35)
        high = bounded(a.get("target_temp_high"), unit, 5, 35)
        d.update(heat_target=low, cool_target=high)
        if low is None or high is None or low >= high:
            d["error"] = "Heiz-/Kühlgrenzen fehlen oder widersprechen sich"
            return d
        # A range and a conflicting single target are ambiguous: don't guess.
        if a.get("temperature") is not None:
            single = bounded(a["temperature"], unit, 5, 35)
            if single is None or abs(single-low) > .05:
                d["error"] = "Widersprüchliche einzelne Solltemperatur"
                return d
        for key, default in (("min_temp", 5), ("max_temp", 35)):
            val = celsius(a[key], unit) if key in a else default
            if val is None or (key == "min_temp" and low < val) or (key == "max_temp" and high > val):
                d["error"] = "Heiz-/Kühlgrenzen außerhalb Gerätegrenzen"
                return d
        if action not in ("heating", "idle", "cooling"):
            d["error"] = "Aktivität bei Heizen/Kühlen unbekannt"
            return d
        if not fresh(state, now):
            d["error"] = "Heizen/Kühlen-Zustand veraltet"
            return d
    else:
        d["heat_target"] = bounded(a.get("temperature"), unit, 5, 35)
        if d["heat_target"] is None:
            d["error"] = "Heiz-Sollwert fehlt oder ungültig"
            return d
    if action == "cooling":
        d["error"] = "Aktive Kühlung: Heiz- und Abkühlmessung pausiert"
    # Preserve the old heat-mode behaviour for missing action, but not for contradictory actions.
    elif mode == "heat" and action not in (None, "unknown", "heating", "idle"):
        d["error"] = "Unplausible Heizaktivität"
    return d


def heat_sample(climates):
    """Return one compatible heating boundary, action and cycle context, or a pause reason."""
    if not climates:
        return None, None, (), "Keine Thermostate ausgewählt"
    bad = [d for d in climates if d["error"]]
    if bad:
        return None, None, (), bad[0]["entity_id"] + ": " + bad[0]["error"]
    targets = [d["heat_target"] for d in climates]
    if max(targets) - min(targets) > .25:
        return None, None, (), "Thermostat-Heiz-Sollwerte unterscheiden sich"
    actions = [d["action"] if d.get("activity_fresh", True) else None for d in climates]
    active = True if "heating" in actions else (False if all(a == "idle" for a in actions) else None)
    if any(d["mode"] == "heat_cool" for d in climates) and any(a not in ("heating", "idle") for a in actions):
        return None, None, (), "Aktivität bei kombiniertem Heiz-/Kühlbetrieb nicht eindeutig"
    key = tuple((d["entity_id"], d["mode"], d["cool_target"]) for d in climates)
    return sum(targets)/len(targets), active, key, None


@dataclass(frozen=True)
class RoomReading:
    value: float | None
    source: str
    members: tuple
    quality: str
    warning: str | None

    @property
    def key(self):
        return self.source, self.members


def external_reading(entity, value):
    if value is not None and -10 <= value <= 55:
        return RoomReading(value, "external", (entity,), "external", None)
    return RoomReading(None, "external", (entity,) if entity else (), "invalid", "Raumfühler fehlt, ungültig oder veraltet")


def thermostat_reading(climates):
    values = [(d["entity_id"],d["actual"]) for d in climates if d["actual"] is not None]
    members = tuple(eid for eid, _ in values)
    temps = [v for _, v in values]
    if not temps:
        return RoomReading(None,"thermostats",members,"invalid","Keine gültige Thermostat-Isttemperatur")
    if max(temps)-min(temps) > MAX_SPREAD:
        return RoomReading(None,"thermostats",members,"invalid","Thermostat-Isttemperaturen widersprechen sich (> 4 K)")
    warning = "Heizkörpermessung ist nur eine Raumtemperatur-Näherung."
    if len(temps) == 1 or len(temps) != len(climates):
        warning += " Eingeschränkt: %s von %s Thermostaten." % (len(temps), len(climates))
    return RoomReading(sum(temps)/len(temps),"thermostats",members,
                       "limited" if len(temps) == 1 or len(temps)!=len(climates) else "approximate",warning)


class SourceChoice:
    """Fail over immediately; restore preferred source after at least 3 stable polls over 120 s."""
    def __init__(self, mode):
        self.mode = mode
        self.selected = None
        self.since = None
        self.count = 0
        self.candidate = None
        self.last = None
        self.last_poll = None

    def choose(self, now, external, thermostats):
        primary = external if self.mode in ("external","auto_external") else thermostats
        fallback = thermostats if self.mode == "auto_external" else external
        self.last = (external, thermostats)
        if self.mode not in MODES:
            return RoomReading(None,"none",(),"invalid","Unbekannter Temperaturquellenmodus")
        if self.mode in ("external","thermostats"):
            self.selected = primary.source
            return primary
        if self.selected == fallback.source and fallback.value is not None:
            if primary.value is not None:
                if self.candidate != primary.key or self.since is None or self.last_poll is None or not 0 < now-self.last_poll <= 180:
                    self.candidate, self.since, self.count = primary.key, now, 1
                else:
                    self.count += 1
                self.last_poll = now
                if self.count >= 3 and now-self.since >= RECOVERY_SECONDS:
                    self.selected = primary.source
                    self.since, self.count = None, 0
                    return primary
            else:
                self.since, self.count = None, 0
            return RoomReading(fallback.value,fallback.source,fallback.members,fallback.quality,
                               "Ersatzquelle aktiv; bevorzugte Quelle fehlt oder erholt sich. " + (fallback.warning or ""))
        self.since, self.count = None, 0
        if primary.value is not None:
            self.selected = primary.source
            return primary
        if fallback.value is not None:
            self.selected = fallback.source
            return RoomReading(fallback.value,fallback.source,fallback.members,fallback.quality,
                               "Ersatzquelle aktiv; bevorzugte Quelle fehlt. " + (fallback.warning or ""))
        self.selected = None
        return RoomReading(None,"none",(),"invalid","Beide Temperaturquellen fehlen oder sind ungültig")
