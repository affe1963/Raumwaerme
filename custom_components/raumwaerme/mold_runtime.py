"""Read-only room mold risk monitoring using configured HA measurements.
No services, schedules, presence assumptions, notifications or heating commands.
"""
from math import isfinite
import re
from .measurements import fresh, bounded
from .sensor_freshness import max_age, valid_age_override
from .prevention import Monitor, valid, sat

MAX_INDOOR_AGE = 15 * 60
MAX_WEATHER_AGE = 60 * 60
RESERVE = 1.0  # reserved for future, explicitly approved temperature measures
FIELDS = ("mold_indoor_humidity", "mold_outdoor_humidity", "mold_wall_sensor",
          "mold_wall_offset", "mold_wait", "mold_learning", "mold_interval", "mold_points",
          "mold_indoor_humidity_max_age", "mold_outdoor_humidity_max_age", "mold_wall_sensor_max_age")


def sensor_id(value):
    return isinstance(value, str) and re.fullmatch(r"sensor\.[a-z0-9_]+", value) is not None


def mold_errors(data):
    """Validation independent of HA, including migrated/direct option input."""
    if data.get("mold_enabled", False) is False:
        return {}
    if data.get("mold_enabled") is not True:
        return {"mold_enabled": "mold_invalid"}
    if data.get("temperature_source", "external") not in ("external", "auto_external"):
        return {"mold_enabled": "mold_external_required"}
    if not sensor_id(data.get("indoor")):
        return {"mold_enabled": "mold_external_required"}
    ih, oh, wall = (data.get(k) for k in FIELDS[:3])
    errors = {}
    for key in FIELDS[-3:]:
        if not valid_age_override(data.get(key, 0)):
            errors[key] = "mold_invalid"
    if not sensor_id(ih):
        errors["mold_indoor_humidity"] = "mold_sensor_required"
    if oh and not sensor_id(oh):
        errors["mold_outdoor_humidity"] = "mold_sensor_required"
    if oh and not sensor_id(data.get("outdoor")):
        errors["mold_outdoor_humidity"] = "mold_local_pair"
    if not oh and not data.get("weather"):
        errors["mold_outdoor_humidity"] = "mold_outside_required"
    if wall and not sensor_id(wall):
        errors["mold_wall_sensor"] = "mold_sensor_required"
    if wall and data.get("mold_wall_offset") is not None:
        errors["mold_wall_offset"] = "mold_wall_choose"
    if not wall and not valid(data.get("mold_wall_offset"), 0, 15):
        errors["mold_wall_offset"] = "mold_wall_required"
    if data.get("mold_interval",15) not in (5,15,30,60) or type(data.get("mold_learning",True)) is not bool:
        errors["base"]="mold_invalid"
    if not valid(data.get("mold_wait", 30), 0, 180):
        errors["mold_wait"] = "mold_invalid"
    assigned = [x for x in (data.get("indoor"), data.get("outdoor"), ih, oh, wall) if x]
    if any(not isinstance(x,str) for x in assigned) or len(assigned) != len(set(assigned)):
        errors["base"] = "mold_same_sensor"
    return errors


def _available(state, now, max_age=MAX_INDOOR_AGE):
    return state is not None and state.state not in ("unknown", "unavailable") and fresh(state, now, max_age)


def _humidity(value):
    if isinstance(value, bool):
        return None
    try:
        v = float(value)
        return v if isfinite(v) and 1 <= v <= 100 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _sensor_temperature(state, now, lo, hi, max_age=MAX_INDOOR_AGE):
    if not _available(state, now, max_age):
        return None
    return bounded(state.state, state.attributes.get("unit_of_measurement"), lo, hi)


def _sensor_humidity(state, now, max_age=MAX_INDOOR_AGE):
    if not _available(state, now, max_age) or state.attributes.get("unit_of_measurement") != "%":
        return None
    return _humidity(state.state)


class MoldRuntime:
    """One monitor per observer; resets on source change, loss or reload."""
    def __init__(self, cfg):
        self.cfg = cfg
        self.monitor = Monitor()
        self.key = None

    def _stop(self, status, message):
        self.monitor.reset()
        self.key = None
        return {"mold_enabled": self.cfg.get("mold_enabled") is True,
                "mold_status": status, "mold_message": message,
                "mold_wall_rh": None, "mold_dew_point": None,
                "mold_indoor_humidity": None, "mold_outdoor_humidity": None,
                "mold_wall_temperature": None, "mold_wall_quality": None,
                "mold_outdoor_sources": [], "mold_ventilation": None,
                "mold_temperature_proposal": None}

    def entity_ids(self):
        if self.cfg.get("mold_enabled") is not True:
            return ()
        return tuple(self.cfg[k] for k in FIELDS[:3] if sensor_id(self.cfg.get(k)))

    def observe(self, now, states, choice):
        cfg = self.cfg
        if cfg.get("mold_enabled") is not True:
            return self._stop("disabled", "Schimmelüberwachung aus")
        if mold_errors(cfg):
            return self._stop("data_missing", "Schimmel-Einstellungen prüfen")
        if choice.source != "external" or choice.quality != "external" or choice.members != (cfg["indoor"],):
            return self._stop("data_missing", "Unabhängige Raumtemperatur fehlt; Schimmelüberwachung pausiert")
        indoor = _sensor_temperature(states.get(cfg["indoor"]), now, 0, 45, max_age(cfg, "indoor"))
        humid = _sensor_humidity(states.get(cfg["mold_indoor_humidity"]), now, max_age(cfg, "mold_indoor_humidity"))
        if indoor is None or humid is None:
            return self._stop("data_missing", "Raumtemperatur oder Innenluftfeuchte fehlt oder ist veraltet")
        wall_id = cfg.get("mold_wall_sensor")
        wall = _sensor_temperature(states.get(wall_id), now, -25, 55, max_age(cfg, "mold_wall_sensor")) if wall_id else indoor-cfg["mold_wall_offset"]
        if wall is None or not valid(wall, -25, 55):
            return self._stop("data_missing", "Wandtemperatur fehlt oder ist ungültig")
        # Prefer a complete same-location local pair; weather fallback is a
        # complete pair from ONE weather entity, never mixed with local humidity.
        sources = ()
        if cfg.get("outdoor") and cfg.get("mold_outdoor_humidity"):
            ot = _sensor_temperature(states.get(cfg["outdoor"]), now, -60, 60, max_age(cfg, "outdoor"))
            oh = _sensor_humidity(states.get(cfg["mold_outdoor_humidity"]), now, max_age(cfg, "mold_outdoor_humidity"))
            if ot is not None and oh is not None:
                sources = (cfg["outdoor"], cfg["mold_outdoor_humidity"])
        if not sources:
            weather = states.get(cfg.get("weather"))
            if cfg.get("weather") and _available(weather, now, MAX_WEATHER_AGE):
                ot = bounded(weather.attributes.get("temperature"), weather.attributes.get("temperature_unit"), -60, 60)
                oh = _humidity(weather.attributes.get("humidity"))
                if ot is not None and oh is not None:
                    sources = (cfg["weather"],)
        if not sources:
            return self._stop("data_missing", "Außentemperatur oder Außenluftfeuchte fehlt; keine sichere Lüftungsempfehlung")
        key = (cfg["indoor"], cfg["mold_indoor_humidity"], wall_id, sources)
        if key != self.key:
            self.monitor.reset()
            self.key = key
        # The existing risk model has duration-based thresholds and recovery.
        # Occupancy is not yet known: all ventilation hints are conditional.
        # No automatic heating, even if a future/foreign flag accidentally exists.
        r = self.monitor.sample(now/60, indoor, humid, enabled=True,
                                automatic=False, wall=wall, outside=(ot,oh),
                                wait=cfg.get("mold_wait",30), reserve=RESERVE)
        action = r["action"]
        if action in ("check_input", "check_outdoor"):
            return self._stop("data_missing","Schimmel-Messwerte unplausibel")
        warning = action in ("observe", "ventilate", "warn", "check_effect", "observe_recovery")
        useful = sat(ot)*oh/100 < sat(indoor)*humid/100 - .5
        # A window-open report or absence is not inferred from humidity alone.
        messages = {
            "monitor": "Überwachung aktiv – kein aktueller Hinweis nach Modell",
            "observe": "Erhöhte Oberflächenfeuchte; Verlauf beobachten",
            "ventilate": "Schimmelrisiko erhöht – wenn vor Ort, gezielt lüften",
            "warn": "Schimmelrisiko weiterhin erhöht – Ursache und Messwerte prüfen",
            "observe_recovery": "Feuchte sinkt – Erholung wird beobachtet",
            "resume_schedule": "Modellwarnung nach Erholung beendet",
        }
        return {"mold_enabled": True, "mold_status": "warning" if warning else "monitoring",
                "mold_message": messages.get(action, "Schimmelüberwachung aktiv"),
                "mold_wall_rh": r.get("wall_rh"), "mold_dew_point": r.get("dew"),
                "mold_indoor_humidity": humid, "mold_outdoor_humidity": oh,
                "mold_wall_temperature": round(wall,2),
                "mold_wall_quality": "measured" if wall_id else "estimated",
                "mold_outdoor_sources": list(sources),
                "mold_ventilation": ("outside_drier" if useful else "outside_not_drier"),
                "mold_temperature_proposal": None}
