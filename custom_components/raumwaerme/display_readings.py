"""HA state snapshots for display ONLY; never feed control, alarms, or learning."""
from .measurements import bounded
from math import isfinite
from .sensor_freshness import report_timestamp

def display_reading(entity, state, now, kind, climate_unit=None):
    if not entity:
        return None
    status = str(state.state) if state is not None else "missing"
    result = {"entity": entity, "value": None, "status": "unavailable", "report": None}
    if status in ("missing", "unknown", "unavailable"):
        return result
    a = state.attributes
    if kind == "climate":
        value = bounded(a.get("current_temperature"), climate_unit, -10, 55)
    elif kind == "temperature":
        value = bounded(state.state, a.get("unit_of_measurement"), -10, 55)
    else:
        if a.get("unit_of_measurement") != "%":
            value = None
        else:
            try:
                value = float(state.state)
                if isinstance(state.state, bool) or not isfinite(value) or not 0 <= value <= 100:
                    value = None
            except (TypeError, ValueError, OverflowError):
                value = None
    stamp = report_timestamp(state)
    result.update(value=value, status="available" if value is not None else "invalid",
                  report=stamp if stamp is not None and 0 <= now-stamp else None)
    return result

def display_snapshot(config, states, now, climate_unit):
    def item(entity, kind):
        return display_reading(entity, states.get(entity), now, kind, climate_unit)
    return {"observed_at": now, "room": item(config.get("indoor"), "temperature"),
            "humidity": item(config.get("mold_indoor_humidity"), "humidity"),
            "thermostats": {eid: item(eid, "climate") for eid in sorted(config["climates"])}}
