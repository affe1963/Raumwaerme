"""Offline roster review. No calendar or device writes."""
from datetime import date, time
from dataclasses import dataclass

SHIFTS = {("08:00", "12:00"): "half", ("09:45", "16:15"): "full",
          ("07:30", "16:15"): "full"}


@dataclass(frozen=True)
class Entry:
    day: date
    start: time
    end: time
    profile: str


def review(day, start, end, symbol=None):
    """Normalized input from a reader. Unknown marks require human review."""
    profile = SHIFTS.get((start, end), "review")
    if symbol not in (None, "work"):
        profile = "review"
    if symbol in ("blue", "x") and start == end == "00:00":
        profile = "free"
    return Entry(date.fromisoformat(day), time.fromisoformat(start),
                 time.fromisoformat(end), profile)


def commit(calendar, site, person, entries, *, confirmed=False):
    """One explicit, atomic import. Other persons and dates are preserved."""
    if confirmed is not True or not site or not person:
        raise ValueError("Standort, Person und Freigabe erforderlich")
    changes = {}
    for entry in entries:
        key = site, person, entry.day
        if key in changes or entry.profile not in ("half", "full", "free"):
            raise ValueError("Doppelter oder ungeklärter Tag")
        if (entry.start == entry.end) != (entry.profile == "free"):
            raise ValueError("Zeitangaben prüfen")
        changes[key] = entry
    return calendar | changes


def rotation(day, first_monday, weeks):
    """Anchor on an actual Monday so ISO week 53 is counted."""
    if first_monday.weekday() or not weeks or any(len(w) != 7 for w in weeks):
        raise ValueError("Montag und vollständige Wochen erforderlich")
    if day < first_monday:
        return None
    return weeks[((day-first_monday).days // 7) % len(weeks)][day.weekday()]


def shifts_for(calendar, site, members, day):
    return {p: calendar[site, p, day] for p in members if (site, p, day) in calendar}
