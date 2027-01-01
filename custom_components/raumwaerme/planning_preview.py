"""Pure planning helpers; no thermostat, calendar or persistence writes.
Unknown presence and holiday status deliberately never trigger a setback.
"""
from .roster import rotation


def day_choice(calendar, site, person, day, *, holiday, first_monday=None,
               weeks=None, weekday_default=None):
    """Return (choice, source); explicit confirmed entries always win.

    Rotation cells are program IDs (including 'free'), or None for open days.
    Holidays require an explicit entry. No assumed weekday profile unless enabled.
    """
    key = site, person, day
    if key in calendar:
        return calendar[key], "explicit"
    if holiday is not False:
        return None, "holiday_review"
    if (first_monday is None) != (weeks is None):
        raise ValueError("Anker und Wochen gemeinsam angeben")
    if weeks is not None:
        choice = rotation(day, first_monday, weeks)
        if choice is not None:
            return choice, "rotation"
    if weekday_default is not None and day.weekday() < 5:
        return weekday_default, "weekday_default"
    return None, "open"


def area_presence(sites, location, area, presence):
    """Resolve location-scoped presence for the selected area's members only.

    presence keys are (location, person): 'home', 'away', or 'unknown'.
    Explicit area setting overrides location default. When neither is set,
    absence can only be inferred if every assigned person is known away.
    No members or incomplete telemetry -> unknown (not permission to set back).
    """
    site = sites[location]
    zone = site["areas"][area]
    override = zone.get("away")
    if override is None:
        override = site.get("away")
    if override is not None:
        if type(override) is not bool:
            raise ValueError("Ungültiger Abwesenheitsmodus")
        return ("away" if override else "home"), "manual"
    members = tuple(zone.get("members", ()))
    states = [presence.get((location, person), "unknown") for person in members]
    if any(s not in ("home", "away", "unknown") for s in states):
        raise ValueError("Ungültige Anwesenheit")
    if "home" in states:
        return "home", "members"
    if states and all(s == "away" for s in states):
        return "away", "members"
    return "unknown", "members"
