"""Offline Bavarian holiday and work profile rules, no HA dependency."""
from datetime import date, timedelta, time

PROFILES = {"half", "full", "free"}

def easter(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)

def holidays(year: int, assumption_day: bool = True, augsburg: bool = False):
    fixed = {(1,1): "Neujahr", (1,6): "Heilige Drei Könige",
             (5,1): "Tag der Arbeit", (10,3): "Tag der Deutschen Einheit",
             (11,1): "Allerheiligen", (12,25): "Erster Weihnachtstag",
             (12,26): "Zweiter Weihnachtstag"}
    if assumption_day:
        fixed[(8,15)] = "Mariä Himmelfahrt"
    if augsburg:
        fixed[(8,8)] = "Friedensfest"
    result = {date(year, m, d): name for (m,d), name in fixed.items()}
    for offset, name in [(-2,"Karfreitag"), (1,"Ostermontag"),
                         (39,"Christi Himmelfahrt"), (50,"Pfingstmontag"),
                         (60,"Fronleichnam")]:
        result[easter(year) + timedelta(days=offset)] = name
    return result

def work_profile(day, overrides=None, assumption_day=True):
    """Explicit changes win even on holidays; otherwise weekdays half, rest free."""
    override = (overrides or {}).get(day.isoformat())
    if override is not None:
        if override not in PROFILES:
            raise ValueError("Unbekanntes Arbeitsprofil")
        return override
    if day.weekday() >= 5 or day in holidays(day.year, assumption_day):
        return "free"
    return "half"

def comfort_windows(day, overrides=None, assumption_day=True, own_start=None,
                    free_start=time(8), half_start=time(13), full_start=time(17),
                    end=time(20)):
    """Example for living room: union with Harald's independent regular plan."""
    profile = work_profile(day, overrides, assumption_day)
    start = {"half":half_start, "full":full_start, "free":free_start}[profile]
    if own_start is None:
        own_start = time(15) if day.weekday() < 5 else time(13)
    start = min(start, own_start)
    if start >= end:
        raise ValueError("Komfortende muss nach Komfortbeginn liegen")
    return [(start, end)]
