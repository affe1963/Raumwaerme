"""Pure functions for the per-site night schedule. No device writes."""
from datetime import time
from math import isfinite


def temperature(value):
    if (type(value) not in (float, int) or not 5 <= value <= 30
            or not isfinite(value) or value * 2 != int(value * 2)):
        raise ValueError("Erwartet 5 bis 30 °C in halben Schritten")
    return float(value)


def at_night(now: time, start: time, end: time):
    if start == end:
        raise ValueError("Beginn und Ende müssen verschieden sein")
    if start < end:
        return start <= now < end
    return now >= start or now < end


def resolve(sites, location, area, room):
    """Missing IDs fail closed. None means inherit, even for absence."""
    site = sites[location]
    zone = site["areas"][area]
    local = zone["rooms"][room]
    away = zone.get("away")
    if away is None:
        away = site.get("away")
    if away is None:
        away = False
    if type(away) is not bool:
        raise ValueError("Ungültige Abwesenheit")
    for level, cfg in (("room", local), ("area", zone), ("site", site)):
        if cfg.get("night") is not None:
            return dict(target=temperature(cfg["night"]), source=level, away=away)
    return dict(target=17., source="default", away=away)


def copy_temperatures(source, destination, selected):
    """Return a preview. Only the caller can commit it after confirmation."""
    if not set(selected) <= {"comfort", "night", "away_target"}:
        raise ValueError("Nur Temperaturvorgaben erlaubt")
    changes = {name: None if source[name] is None else temperature(source[name])
               for name in selected}
    return {**destination, **changes}
