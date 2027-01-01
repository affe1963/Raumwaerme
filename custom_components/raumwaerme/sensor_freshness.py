"""Sensor-specific freshness for monitoring, independent of check frequency.

A HA last_reported timestamp proves receipt by HA, not a physical sensor
measurement. Precision analysis deliberately applies a stricter age bound.
"""
import re
from math import isfinite

ROLES = ("indoor", "outdoor", "mold_indoor_humidity", "mold_outdoor_humidity", "mold_wall_sensor")
PRECISION_AGE = 15 * 60
DEFAULT_AGE = 15 * 60


def valid_age_override(value):
    return type(value) in (int, float) and isfinite(value) and (value == 0 or 5 <= value <= 360)


def report_timestamp(state):
    try:
        # Equal reports advance last_reported, not last_updated. Older HA
        # versions lack last_reported; never substitute the time of a poll.
        ts = (getattr(state, "last_reported", None) or state.last_updated).timestamp()
        return ts if isfinite(ts) else None
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def _profile(text):
    text = text.lower()
    if re.search(r"(?<![a-z0-9])(?:th01|mt400)(?![a-z0-9])", text):
        return "th01_mt400", 75 * 60
    if "timmerflotte" in text:
        return "ikea_timmerflotte", 15 * 60
    return "unknown", DEFAULT_AGE


def resolve_profiles(hass, config):
    """Snapshot registry model information once per config-entry reload.
    A renamed entity is not a verified model; name-only hints are explicitly
    identified; the resulting profile is provisional and never relaxes
    precision analysis.
    """
    profiles = {}
    try:
        from homeassistant.helpers import device_registry as dr, entity_registry as er
        entities, devices = er.async_get(hass), dr.async_get(hass)
    except (ImportError, AttributeError):
        entities = devices = None
    for role in ROLES:
        eid = config.get(role)
        if not isinstance(eid, str) or not eid:
            continue
        model, origin = "", "unknown"
        item = entities.async_get(eid) if entities is not None else None
        device = devices.async_get(item.device_id) if item and item.device_id and devices is not None else None
        if device is not None:
            model = " ".join(str(x) for x in (device.manufacturer, device.model, getattr(device, "model_id", None)) if x)
            origin = "device_registry"
        profile, age = _profile(model)
        if profile == "unknown":
            state = hass.states.get(eid)
            name = eid + " " + str(state.attributes.get("friendly_name", "")) if state is not None else eid
            hinted, _ = _profile(name.replace("_", " "))
            if hinted != "unknown":
                profile, origin = hinted, "name_hint"
                # MT400 is a user label; choose the provisional monitoring
                # profile but visibly disclose the inference. No precision
                # thresholds are relaxed by this choice.
                age = _profile(name.replace("_", " "))[1]
        override = config.get(role + "_max_age", 0)
        if valid_age_override(override) and override:
            age, origin = float(override) * 60, "manual"
        elif not valid_age_override(override):
            age, origin = DEFAULT_AGE, "invalid_override"
        profiles[role] = dict(entity_id=eid, profile=profile, origin=origin, max_age_seconds=age)
    return profiles


def max_age(config, role):
    override = config.get(role + "_max_age", 0)
    if not valid_age_override(override):
        return DEFAULT_AGE
    if override:
        return float(override) * 60
    p = config.get("_sensor_profiles", {}).get(role, {})
    if p.get("entity_id") == config.get(role):
        age = p.get("max_age_seconds")
        if type(age) in (int, float) and isfinite(age) and 300 <= age <= 21600:
            return age
    return DEFAULT_AGE


def diagnostics(config, states, now):
    out = {}
    for role in ROLES:
        eid = config.get(role)
        if not isinstance(eid, str) or not eid:
            continue
        p = config.get("_sensor_profiles", {}).get(role, {})
        stamp = report_timestamp(states.get(eid))
        age = now - stamp if stamp is not None and 0 <= now-stamp else None
        limit = max_age(config, role)
        state = states.get(eid)
        usable = state is not None and state.state not in ("unknown", "unavailable") and age is not None and age <= limit
        warning = None
        if not usable:
            warning = "Messwert fehlt oder ist veraltet"
        elif age > PRECISION_AGE:
            warning = "Letzte Meldung alt · keine präzise Lernmessung"
        elif p.get("profile") == "th01_mt400":
            warning = "Ereignisabhängiger Sensor · für präzise Lernmessung eingeschränkt"
        elif p.get("profile", "unknown") == "unknown":
            warning = "Sensormodell unbekannt · Meldeintervall prüfen"
        if p.get("origin") == "name_hint":
            warning = (warning + " · " if warning else "") + "Modell nur aus Name vermutet"
        out[role] = dict(entity_id=eid, profile=p.get("profile", "unknown"), origin=p.get("origin", "unknown"),
                         max_age_seconds=limit, age_seconds=round(age, 1) if age is not None else None,
                         status="valid" if usable else "data_missing", warning=warning)
    return out
