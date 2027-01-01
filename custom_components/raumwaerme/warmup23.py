"""Per-room observation only. No actuation, training or independent storage."""
from math import isfinite


def valid(value):
    return type(value) in (float, int) and isfinite(value)


class Warmup:
    """Capture a plan edge separately from acknowledgement and heating activity."""

    def __init__(self):
        self.prev = self.run = self.last = None

    def close(self, now, reason):
        r = self.run
        r.update(end=now, result=reason)
        self.last, self.run = r, None

    def observe(self, now, plan, indoor, source, allowed, climates, outdoor, outside_id, report_ts=None):
        before = self.prev
        scheduled = plan.get("schedule_status") == "preview" and plan.get("schedule_control_enabled") is True
        phase = plan.get("schedule_phase") if scheduled else None
        target = plan.get("schedule_target") if scheduled else None
        devices = {d["entity_id"]: d for d in climates}
        reports = {key: d["heat_target"] for key, d in devices.items()
                   if not d.get("error") and valid(d.get("heat_target"))}
        unanimous = bool(devices) and len(reports) == len(devices) and len(set(reports.values())) == 1
        common = next(iter(reports.values())) if unanimous else None
        if not scheduled:
            target = common
        linked = before is not None and 0 < now - before["at"] <= 180
        report = now if report_ts is None else report_ts
        usable = allowed and source and valid(indoor) and valid(report) and 0 <= now-report <= 15*60
        report_gap = before is not None and (report < before["report"] or report-before["report"] > 15*60)
        if report_gap:
            linked = False
        # Do not discard the last coherent manual setpoint when a companion
        # thermostat briefly lags. Never infer a heating event from a partial
        # setpoint or an unknown device state.
        if (not scheduled and common is None and linked and usable and before["usable"]
                and before["source"] == source and len(reports) == len(devices) and devices):
            if self.run:
                self.close(now, "Thermostat-Sollwerte unterscheiden sich")
            return {"running":False,"result":"Warte auf gemeinsame Sollwertmeldung"}
        # When a weekly plan is active, only a setback-to-comfort edge qualifies.
        # Without a plan a joint device increase has unknown cause.
        edge = linked and valid(target) and valid(before["target"]) and target > before["target"] and (
            (scheduled and before["phase"] == "setback" and phase == "comfort") or
            (not scheduled and not before["scheduled"]))
        self.prev = dict(at=now, target=target, phase=phase, scheduled=scheduled,
                         source=source, usable=bool(usable), common=common, report=report)
        if self.run:
            r = self.run
            if not linked:
                self.close(now, "Zeit- oder Messlücke")
            elif scheduled != r["planned"] or target != r["target"] or phase != r["phase"]:
                self.close(now, "Plan oder Sollwert geändert")
        if edge:
            self.run = dict(start=now, planned=scheduled, phase=phase, target=target,
                            old=before["target"], initial=indoor, source=source,
                            outside_start=outdoor, outside_source=outside_id if valid(outdoor) else None,
                            ack={}, all_at=None, heating_at=None, hit=None, result=None, start_report=report)
            if not before["usable"] or before["source"] != source:
                self.close(now, "Keine durchgängige Raumquelle am Start")
            elif valid(indoor) and indoor >= target:
                self.close(now, "Ziel bereits erreicht")
        r = self.run
        if r:
            reason = None
            if not allowed:
                reason = "Fenster offen oder Kontakt unbekannt"
            elif not usable or source != r["source"]:
                reason = "Raumfühler fehlt oder Quelle gewechselt"
            elif not devices or len(reports) != len(devices):
                reason = "Thermostatmeldung fehlt oder ungültig"
            elif now - r["start"] > 6 * 3600:
                reason = "Zeitgrenze von sechs Stunden überschritten"
            elif any(v not in (r["old"], target) or
                     (key in r["ack"] and v != target) for key, v in reports.items()):
                reason = "Abweichender Thermostat-Sollwert"
            if reason:
                self.close(now, reason)
            else:
                for key, value in reports.items():
                    if value == target:
                        r["ack"].setdefault(key, now)
                        if devices[key].get("action") == "heating" and r["heating_at"] is None:
                            r["heating_at"] = now
                if common == target and r["all_at"] is None:
                    r["all_at"] = now
                    r["at_ack"] = indoor
                if indoor >= target and report > r["start_report"] and report >= r["start"]:
                    r.update(hit=report, final=indoor, outside_end=outdoor,
                             outside_end_source=outside_id if valid(outdoor) else None,
                             minutes=round((report-r["start"])/60, 1))
                    if r["all_at"] is None or r["all_at"] >= report:
                        self.close(now, "Ziel ohne vorherige gemeinsame Sollwertmeldung erreicht")
                    else:
                        r["after_ack_min"] = round((report-r["all_at"])/60, 1)
                        self.close(now, "Ziel erreicht")
        # Never hand out a mutable reference to a previously published HA state.
        if self.run:
            return dict(self.run, ack=dict(self.run["ack"]), running=True,
                        result="Aufheizung läuft" if self.run["all_at"] else "Warte auf Sollwertmeldungen")
        return dict(self.last, running=False) if self.last else {"running": False, "result": "Warte auf Heizwechsel"}
