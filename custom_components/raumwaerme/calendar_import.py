"""Read-only Dev18 candidates from calendar.get_events. Review before use."""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo
if __package__:
    from .calendar_blocks import CalendarBlock
else:
    from calendar_blocks import CalendarBlock


def candidates(response, source, site, person, rooms, programs):
    """One explicitly assigned calendar. Exact title -> program. Fail as a batch."""
    events = response[source]["events"]
    if not isinstance(events, list) or len(events) > 256:
        raise ValueError("Kalenderdaten prüfen oder Zeitraum verkürzen")
    result = []
    for event in events:
        title = event.get("summary")
        if not isinstance(title, str) or not title.strip() or title not in programs:
            continue
        bounds = event["start"], event["end"]
        if all(len(x) == 10 for x in bounds):
            zone = ZoneInfo("Europe/Berlin")
            start, end = (datetime.combine(date.fromisoformat(x), time.min, zone)
                          for x in bounds)
        else:
            start, end = map(datetime.fromisoformat, bounds)
        result.append(CalendarBlock(site, person, rooms, programs[title], start, end))
    return tuple(result)


if __name__ == "__main__":
    from calendar_blocks import instant
    import unittest

    class Tests(unittest.TestCase):
        def read(self, start, end, title="Nacht", count=1):
            events = [dict(summary=title, start=start, end=end)] * count
            return candidates({"calendar.test": {"events": events}}, "calendar.test",
                              "Rattelsdorf", "A", ("Büro",), {"Nacht": "N", "Frei": "F"})

        def test_night(self):
            b, = self.read("2026-12-28T22:00:00+01:00", "2026-12-29T06:00:00+01:00")
            self.assertEqual((b.program, b.end.day), ("N", 29))

        def test_summer_time(self):
            b, = self.read("2026-03-29", "2026-03-30", "Frei")
            self.assertEqual((instant(b.end)-instant(b.start)).total_seconds(), 23*3600)

        def test_unknown(self):
            self.assertEqual(self.read("2026-01-01", "2026-01-02", "Nachtessen"), ())

        def test_missing_offset(self):
            with self.assertRaises(ValueError):
                self.read("2026-01-01T10:00", "2026-01-01T11:00")

        def test_limit(self):
            with self.assertRaises(ValueError):
                self.read("2026-01-01", "2026-01-02", count=257)

    unittest.main()
