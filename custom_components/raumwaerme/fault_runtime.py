"""Read-only adapter for fault_diagnostics using observed HA state snapshots.

No additional device polling, inference of hydraulic flow, service calls,
notifications or automation. The room response check is deliberately
conservative: recent reported heating plus uninterrupted polls and at least
two actual independent temperature reports, with no configured open window.
"""
from dataclasses import asdict
from math import isfinite

from .fault_diagnostics import Finding, Limits, Reading, Room, Signal, Thermostat, evaluate
from .measurements import fresh

POLL_MAX_GAP = 180


def report_ts(state):
    if state is None:
        return None
    try:
        ts = (getattr(state, "last_reported", None) or state.last_updated).timestamp()
        return ts if isfinite(ts) else None
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def room_reading(choice, states, now, limits):
    if choice.value is None or not choice.members or choice.source not in ("external", "thermostats"):
        return None
    # The oldest report contributing to an average limits the quality; never
    # replace a report's timestamp by the time the adapter happened to poll it.
    stamps = [report_ts(states.get(member)) for member in choice.members]
    if any(t is None or not 0 <= now-t <= limits.temperature_age for t in stamps):
        return None
    return Reading(choice.value, min(stamps))


class FaultMonitor:
    def __init__(self, room, limits=Limits()):
        self.room = room
        self.limits = limits
        self.reset()

    def reset(self):
        self.key = None
        self.last = None
        self.since = None
        self.baseline = None
        self.last_report = None

    def observe(self, *, now, choice, states, climates, target, active,
                climate_context, climate_error, window_id=None):
        limits = self.limits
        measurement = room_reading(choice, states, now, limits)
        independent = choice.source == "external"
        devices = []
        extra = []
        for d in climates:
            eid = d["entity_id"]
            state = states.get(eid)
            ts = report_ts(state)
            online = None
            if state is None:
                extra.append(Finding("device_entity_missing", eid, "warning", "messwertstatus",
                                     "Thermostat-Entität fehlt; Zuordnung prüfen"))
            elif fresh(state, now, limits.device_age):
                if state.state == "unavailable":
                    online = Signal(False, ts)
                elif state.state != "unknown":
                    online = Signal(True, ts)
            # Do not infer low battery, motor fault, physical flow, or a timed
            # out command from a generic climate state.
            devices.append(Thermostat(eid, online=online))

        contact = states.get(window_id) if window_id else None
        window = None
        if window_id:
            closed = fresh(contact, now, limits.heat_evidence_age) and contact.state == "off"
            # A configured missing/stale contact explicitly blocks inference.
            window = Signal(True, report_ts(contact)) if closed else Signal(False, now)

        # Only known, current heating/idle actions and an unambiguous single
        # shared heat boundary are eligible. Missing action != active heating.
        action_known = bool(climates) and all(
            fresh(states.get(d["entity_id"]), now, limits.heat_evidence_age)
            and not d["error"] and d["action"] in ("heating", "idle")
            for d in climates
        )
        eligible = (independent and measurement is not None
                    and target is not None and climate_error is None and active is True
                    and action_known and measurement.value < target-.5
                    and (not window_id or window.value is True))
        if eligible:
            key = (choice.key, climate_context, tuple(d["heat_target"] for d in climates), window_id)
            continuous = self.key == key and self.last is not None and 0 < now-self.last <= POLL_MAX_GAP
            if (not continuous or self.since is None or now-self.since > 24*3600
                    or (self.last_report is not None and measurement.ts < self.last_report)):
                self.reset()
                self.key, self.since = key, now
            self.last = now
            self.last_report = measurement.ts
            # A report predating the start of observed demand isn't a baseline.
            if self.baseline is None and measurement.ts >= self.since:
                self.baseline = measurement
            elif (self.baseline is not None and measurement.ts-self.baseline.ts >= limits.response_minutes*60
                  and measurement.value-self.baseline.value >= limits.minimum_rise):
                # Successful 30-minute interval; start a fresh interval to
                # detect a later plateau instead of comparing to yesterday.
                self.since, self.baseline = now, None
                if measurement.ts >= now:
                    self.baseline = measurement
        else:
            self.reset()

        diagnostics = evaluate(Room(
            room=self.room, circuit=None, temperature=measurement, independent_temperature=independent,
            baseline=self.baseline, stable_demand_since=self.since,
            target=Reading(target, now) if eligible else None,
            devices=tuple(devices), window_closed=window), (), now, limits)
        # Missing entity has its own diagnostic; avoid also listing ambiguous
        # device status for the exact same entity.
        missing = {f.subject for f in extra}
        diagnostics = (*extra, *(f for f in diagnostics
                          if not (f.code == "device_status_unknown" and f.subject in missing)))
        rank = {"critical":0,"urgent":1,"warning":2,"notice":3}
        ordered = sorted(diagnostics, key=lambda f:(rank.get(f.severity,4), f.code, f.subject))
        return {
            "fault_findings": [asdict(f) for f in ordered],
            "fault_coverage": "Nur Raumtemperatur, gemeldete Erreichbarkeit und beobachtete Heizreaktion; "
                              "kein Nachweis von Durchfluss, Batterie, Motor, Ventil oder Wärmeversorgung.",
            "fault_response_status": (
                "Warte auf einen neuen Raumfühler-Messwert" if eligible and self.baseline is None else
                "Beobachte Heizreaktion (mindestens 30 Minuten)" if eligible else
                "Heizreaktion derzeit nicht sicher beurteilbar"
            ),
        }
