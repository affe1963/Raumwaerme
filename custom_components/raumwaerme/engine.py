"""Pure, conservative observation logic. Temperatures in Celsius, time in seconds."""
from dataclasses import dataclass
from math import isfinite
from statistics import median

# A completed cycle is already a summary, not a row per sensor poll.
MAX_LEARNING_RECORDS = 100
MAX_HISTORY_RECORDS = MAX_LEARNING_RECORDS
MAX_ARCHIVED_CONFIGURATIONS = 10


def retain_archived_history(archive, active_count):
    """Fit historical configurations into a room's remaining FIFO budget.

    The currently matching history is prioritized. Archived configurations
    are ordered oldest-first, and each archived history is FIFO too. Keep at
    most the ten newest nonempty configurations, never use archives to learn
    with a different signature. This creates a fresh list; no caller mutation.
    """
    remaining = max(0, MAX_LEARNING_RECORDS - active_count)
    retained = []
    for item in reversed(archive or []):
        if not remaining or len(retained) >= MAX_ARCHIVED_CONFIGURATIONS:
            break
        if not isinstance(item, dict):
            continue
        history = item.get("history")
        if not isinstance(history, list) or not history:
            continue
        latest = history[-remaining:]
        retained.append({"signature": item.get("signature"), "history": latest})
        remaining -= len(latest)
    return list(reversed(retained))


@dataclass(frozen=True)
class Sample:
    ts: float
    indoor: float
    outdoor: float
    target: float
    source: str
    hvac_active: bool | None = None
    context: tuple = ()
    indoor_source: str = "external"
    indoor_members: tuple = ()
    report_ts: float | None = None

    @property
    def report(self):
        # Pure offline callers without a report timestamp supply independent
        # samples. The HA adapter MUST supply a real source timestamp.
        return self.ts if self.report_ts is None else self.report_ts

    def valid(self):
        return all(isfinite(x) for x in (self.ts,self.indoor,self.outdoor,self.target)) and (
            -10 <= self.indoor <= 55 and -50 <= self.outdoor <= 60 and 5 <= self.target <= 35)

class Observer:
    """Track only observed setpoint changes (not a guessed heating start).

    Discard interrupted or missing-data cycles, no incomplete records at restart.
    Cooling is a descriptive indicator, not a U-value or measured heat loss.
    """
    def __init__(self, history=None):
        self.history = list(history or [])[-MAX_LEARNING_RECORDS:]
        self.previous = None
        self.cycle = None
        self.status = "Warte auf Sollwertwechsel"

    def invalidate(self, reason):
        if self.cycle is not None:
            reason = "Messung abgebrochen: " + reason
        self.previous = None
        self.cycle = None
        self.status = reason

    def awaiting_targets(self, reason):
        """Keep the last coherent target for at most the ordinary poll-gap
        limit, but never finish a cycle through inconsistent setpoints."""
        self.cycle = None
        self.status = reason

    def push(self, sample):
        if not sample.valid():
            self.invalidate("Ungültige Messwerte")
            return None
        if not isfinite(sample.report) or not 0 <= sample.ts-sample.report <= 15*60:
            self.invalidate("Raumtemperaturmeldung zu alt für Lernmessung")
            return None
        old = self.previous
        self.previous = sample
        if old is None:
            self.status = "Warte auf Sollwertwechsel"
            return None
        if not 0 < sample.ts - old.ts <= 180 or sample.source != old.source or sample.context != old.context or sample.report < old.report or sample.report-old.report > 15*60:
            self.cycle = None
            self.status = "Messlücke oder Quellenwechsel"
            return None
        new_report = sample.report > old.report
        change = sample.target - old.target
        if abs(change) >= .25:
            self.cycle = None
            if change >= .5 and sample.target - sample.indoor >= .5:
                self.cycle = {"kind":"heat", "start":sample, "out_sum":sample.outdoor, "out_count":1, "reports":0}
                self.status = "Aufheizung wird gemessen"
            elif change <= -.5 and sample.indoor - sample.target >= .75:
                self.cycle = {"kind":"cool", "start":sample, "baseline":None}
                self.status = "Abkühlung: Warte auf Restwärme"
            else:
                self.status = "Sollwert geändert"
            return None
        c = self.cycle
        if c is None:
            return None
        start = c["start"]
        elapsed = (sample.ts - start.ts) / 60
        if abs(sample.target-start.target) > .24:
            self.cycle = None
            self.status = "Sollwert nicht stabil"
            return None
        if c["kind"] == "heat":
            if new_report and sample.report >= start.ts:
                c["reports"] += 1
                c["out_sum"] += sample.outdoor
                c["out_count"] += 1
            if new_report and sample.report >= start.ts and c["reports"] >= 1 and sample.indoor >= start.target - .2 and (sample.report-start.ts)/60 >= 1:
                result = {"kind":"heat", "verified":False, "ts":start.ts, "minutes":round((sample.report-start.ts)/60,1),
                          "start_indoor":start.indoor, "target":start.target,
                          "end_indoor":sample.indoor, "outside":round(c["out_sum"]/c["out_count"],2),
                          "source":start.source, "indoor_source":start.indoor_source,
                          "indoor_members":list(start.indoor_members)}
                return self.finish(result)
            if elapsed >= 360:
                self.cycle = None
                self.status = "Solltemperatur nicht innerhalb 6 h erreicht"
            return None
        if sample.hvac_active is True or sample.indoor <= sample.target + .4:
            self.cycle = None
            reason = "erneute Heizaktivität" if sample.hvac_active is True else "Sollwertnähe"
            self.status = "Abkühlmessung abgebrochen: " + reason + " (keine Lerndaten)"
            return None
        if elapsed >= 360:
            self.cycle = None
            self.status = "Abkühlmessung abgebrochen: Zeitgrenze (keine Lerndaten)"
            return None
        if elapsed < 30:
            return None
        if c["baseline"] is None:
            if not new_report or sample.report < start.ts+30*60:
                self.status = "Abkühlung: Warte auf neuen Raumfühler nach Restwärme"
                return None
            c["baseline"] = sample
            c["out_sum"] = sample.outdoor
            c["out_count"] = 1
            c["activity_known"] = sample.hvac_active is False
            c["reports"] = 1
            self.status = "Abkühlung wird gemessen"
            return None
        base = c["baseline"]
        c["activity_known"] &= sample.hvac_active is False
        if not new_report:
            return None
        c["reports"] += 1
        c["out_sum"] += sample.outdoor
        c["out_count"] += 1
        hours = (sample.report-base.report)/3600
        if hours < 1:
            return None
        outside = c["out_sum"]/c["out_count"]
        rate = (base.indoor-sample.indoor)/hours
        differential = (base.indoor+sample.indoor)/2-outside
        if differential < 3 or rate < 0 or base.indoor-sample.indoor < .1 or c["reports"] < 3:
            self.cycle = None
            self.status = "Abkühlmessung abgebrochen: zu wenig verwertbare Messwerte (keine Lerndaten)"
            return None
        return self.finish({"kind":"cool","ts":base.report,"minutes":round(hours*60,1),
                            "start_indoor":base.indoor,"end_indoor":sample.indoor,
                            "target":sample.target,"outside":round(outside,2),
                            "rate":round(rate,3),"relative_rate":round(rate/differential,4),
                            "activity_known":c["activity_known"],"source":sample.source,
                            "indoor_source":sample.indoor_source,"indoor_members":list(sample.indoor_members)})

    def finish(self, result):
        self.history.append(result)
        self.history = self.history[-MAX_LEARNING_RECORDS:]
        self.cycle = None
        self.status = "Messung abgeschlossen"
        return result

    def recommendation(self, sample, desired_target=None):
        """Only independently verified, distinct completed runs can affect a lead time.
        Raw thermostat actions are never physical verification. The current observer
        records provisional cycles; a future explicit review may mark eligible runs.
        Legacy history without a verification marker stays provisional.
        """
        if sample.indoor_source != "external":
            return None
        target = sample.target if desired_target is None else desired_target
        gap = target - sample.indoor
        if gap <= .2:
            return 0
        values = []
        seen = set()
        for h in self.history:
            if (h["kind"] == "heat" and h.get("verified") is True and h["ts"] not in seen and h["source"] == sample.source
                and h.get("indoor_source","external") == sample.indoor_source
                and (not h.get("indoor_members") or h["indoor_members"] == list(sample.indoor_members))
                and abs(h["outside"]-sample.outdoor) <= 3
                and abs(h["target"]-target) <= .5
                and abs(h["start_indoor"]-sample.indoor) <= .5
                and 0 <= sample.ts-h["ts"] <= 90*86400):
                values.append(h["minutes"])
                seen.add(h["ts"])
        return round(median(values)) if len(values) >= 3 else None
