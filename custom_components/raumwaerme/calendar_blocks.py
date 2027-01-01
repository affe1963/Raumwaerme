"""Dev18: read-only calendar exceptions. No HA imports, persistence or commands.
Pass a regular day_choice result as fallback. Supply instants with timezone.
Run this module directly for focused tests. No changes to Dev17.
"""
from dataclasses import dataclass
from datetime import datetime, timezone


def instant(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Zeit mit Zeitzone erforderlich")
    utc = value.astimezone(timezone.utc)
    if utc.astimezone(value.tzinfo).replace(tzinfo=None) != value.replace(tzinfo=None):
        raise ValueError("Nicht existierende Ortszeit")
    return utc


def identifier(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Leere Zuordnung")
    return value


@dataclass(frozen=True)
class CalendarBlock:
    site: str
    person: str
    rooms: tuple[str, ...]
    program: str
    start: datetime
    end: datetime

    def __post_init__(self):
        if not isinstance(self.rooms, tuple) or not self.rooms:
            raise ValueError("Mindestens einen Raum auswählen")
        for item in (self.site, self.person, self.program, *self.rooms):
            identifier(item)
        if instant(self.start) >= instant(self.end):
            raise ValueError("Ende muss nach dem Beginn liegen")


def preview(blocks, site, person, room, now, fallback):
    """Use only confirmed blocks. A conflict requires review, never a command."""
    at = instant(now)
    choices = {b.program for b in blocks
               if b.site == site and b.person == person and room in b.rooms
               and instant(b.start) <= at < instant(b.end)}
    if not choices:
        return fallback
    if len(choices) > 1:
        return None, "conflict"
    return choices.pop(), "block"


if __name__ == "__main__":
    import unittest
    from dataclasses import replace
    from zoneinfo import ZoneInfo
    berlin = ZoneInfo("Europe/Berlin")
    start = datetime(2026, 12, 31, 22, tzinfo=berlin)
    end = datetime(2027, 1, 1, 6, tzinfo=berlin)
    block = CalendarBlock("R", "H", ("Haus/Bad", "Haus/Küche"), "night", start, end)
    regular = ("free", "explicit")

    class Tests(unittest.TestCase):
        def check(self, at=start, site="R", person="H", room="Haus/Bad", blocks=(block,)):
            return preview(blocks, site, person, room, at, regular)

        def test_midnight_and_return(self):
            self.assertEqual(self.check(), ("night", "block"))
            self.assertEqual(self.check(end.replace(hour=1), room="Haus/Küche"), ("night", "block"))
            self.assertIs(self.check(end), regular)
            self.assertIs(self.check(start.replace(hour=21)), regular)

        def test_scope(self):
            for query in (dict(site="L"), dict(person="E"), dict(room="Stall/Bad")):
                self.assertIs(self.check(**query), regular)

        def test_conflict(self):
            self.assertEqual(self.check(blocks=(block, replace(block, program="away"))), (None, "conflict"))
            self.assertEqual(self.check(blocks=(block, block)), ("night", "block"))

        def test_invalid(self):
            for data in (dict(end=start), dict(rooms=()), dict(person=" "),
                         dict(start=start.replace(tzinfo=None)),
                         dict(start=datetime(2026, 3, 29, 2, 30, tzinfo=berlin))):
                with self.assertRaises(ValueError):
                    replace(block, **data)

        def test_repeated_hour(self):
            a = datetime(2026, 10, 25, 2, 30, tzinfo=berlin)
            b = a.replace(fold=1)
            blocks = (replace(block, start=a, end=b),)
            self.assertEqual(self.check(a, blocks=blocks), ("night", "block"))
            self.assertIs(self.check(b, blocks=blocks), regular)

    unittest.main()
