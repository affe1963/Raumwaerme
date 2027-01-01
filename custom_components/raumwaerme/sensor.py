"""Room observer; separate, explicitly enabled setpoint synchronization adapter."""
from datetime import datetime, timedelta, timezone
from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.storage import Store
from .const import DOMAIN, VERSION
from .engine import Sample, Observer, retain_archived_history, MAX_HISTORY_RECORDS
from .room_config import room_config
from .fault_runtime import FaultMonitor
from .mold22_runtime import Mold22Runtime
from .mold22_events import MoldEvents
from .schedule_config import SchedulePreview
from .calendar_room_preview import RoomCalendarPreview
from .sync_runtime import RoomSync
from .room_trial import RoomTrial, stamp
from .sensor_freshness import resolve_profiles, max_age, diagnostics, PRECISION_AGE, report_timestamp
from .comfort23 import Comfort
from .display_readings import display_snapshot
import logging
_LOG = logging.getLogger(__name__)
from .warmup23 import Warmup
from .measurements import (celsius, fresh, climate_reading, heat_sample,
                           external_reading, thermostat_reading, SourceChoice)

SCAN_INTERVAL = timedelta(seconds=60)

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([RoomObserver(hass,entry)], True)

to_celsius = celsius

class RoomObserver(SensorEntity):
    _attr_icon = "mdi:home-thermometer"
    _attr_should_poll = True
    _attr_has_entity_name = False
    # Request HA Recorder to exclude transient calendar-derived data.
    _unrecorded_attributes = frozenset({"calendar_preview_program","calendar_preview_status",
        "calendar_preview_conflict","calendar_weekly_available","calendar_preview_enabled",
        "rw22_preview","mold_source_ages_seconds","mold_next_check_utc_seconds","sensor_freshness"})

    def __init__(self,hass,entry):
        self.hass = hass
        self.cfg = room_config(entry)
        self.cfg["_sensor_profiles"] = resolve_profiles(hass, self.cfg)
        self.trial = RoomTrial()
        self.warmup = Warmup()
        self.comfort = Comfort()
        self.comfort_store = Store(hass,1,f"{DOMAIN}.{entry.entry_id}.comfort23")
        self.saved_at = 0
        self.comfort_writable = True
        self.sync = RoomSync(hass, entry, room_config(entry))
        self._attr_unique_id = entry.entry_id + "_analysis"
        self._attr_name = self.cfg["name"] + " Raumwärme Analyse"
        self.store = Store(hass,1,f"{DOMAIN}.{entry.entry_id}")
        self.loaded = False
        self.observer = Observer()
        self.faults = FaultMonitor(self.cfg["name"])
        self.mold = Mold22Runtime(self.cfg, entry.entry_id, Store(hass,1,f"{DOMAIN}.{entry.entry_id}.mold22"))
        self.mold_events = MoldEvents(self)
        self.schedule = SchedulePreview(entry.entry_id,room_config(entry))
        self.calendar = RoomCalendarPreview(entry.entry_id,room_config(entry))
        self.archive = []
        self.source_mode = self.cfg.get("temperature_source", "external")
        self.selector = SourceChoice(self.source_mode)
        self.source_log = []
        self.last_source_key = None
        self._attr_native_value = "Warte auf Messwerte"
        self._attr_extra_state_attributes = {"raumwaerme_analysis":True}
        self.signature = [self.cfg.get("indoor"), sorted(self.cfg["climates"]),
                          self.cfg.get("outdoor"), self.cfg.get("weather"),self.cfg.get("window")]
        if self.source_mode != "external":
            self.signature.append(self.source_mode)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.mold_events.start()
        self.sync.start()

    async def async_will_remove_from_hass(self):
        self.sync.stop()
        await self.mold_events.stop()
        await self.flush_comfort(datetime.now(timezone.utc).timestamp(), True)
        await super().async_will_remove_from_hass()

    async def flush_comfort(self, now, force=False):
        if not self.comfort_writable or not self.comfort.dirty or (not force and now-self.saved_at<1800):
            return
        self.saved_at = now
        self.comfort.dirty = False
        try:
            await self.comfort_store.async_save(self.comfort.snapshot(self.signature))
        except Exception:
            self.comfort.dirty = True
            _LOG.exception("Komfortdaten konnten nicht gespeichert werden")

    def read_temp(self,entity_id,weather=False):
        return self.read_temp_state(self.hass.states.get(entity_id) if entity_id else None,
                                    datetime.now(timezone.utc).timestamp(), weather,
                                    3*3600 if weather else max_age(self.cfg,"outdoor"))

    @staticmethod
    def read_temp_state(state, now, weather=False, age_limit=None):
        if not state or state.state in ("unknown","unavailable"):
            return None
        age_limit = age_limit if age_limit is not None else (3*3600 if weather else 15*60)
        if not fresh(state, now, age_limit):
            return None
        attrs = state.attributes
        return to_celsius(attrs.get("temperature") if weather else state.state,
                          attrs.get("temperature_unit") if weather else attrs.get("unit_of_measurement"))

    async def async_update(self):
        if not self.loaded:
            stored = await self.store.async_load() or {}
            stored_archive = stored.get("archive") or []
            self.source_log = (stored.get("source_log") or [])[-100:]
            if stored.get("signature") == self.signature:
                self.observer = Observer(stored.get("history", []))
            elif stored.get("history"):
                stored_archive = list(stored_archive) + [{"signature":stored.get("signature"),
                    "history":stored["history"]}]
            self.archive = retain_archived_history(stored_archive, len(self.observer.history))
            # The first source event below persists this bounded migration exactly once.
            self.saved_at = datetime.now(timezone.utc).timestamp()
            try:
                self.comfort.restore(await self.comfort_store.async_load(),self.signature,self.saved_at)
            except Exception:
                self.comfort = Comfort()
                self.comfort_writable = False
                _LOG.exception("Komfortdaten nicht lesbar, nur temporäre Beobachtung")
            self.loaded = True
        now = datetime.now(timezone.utc).timestamp()
        unit = self.hass.config.units.temperature_unit
        # One snapshot of the states contributing to the read-only diagnostics.
        ids = {*self.cfg["climates"], self.cfg.get("indoor"), self.cfg.get("window"), self.cfg.get("outdoor"), self.cfg.get("weather")}
        if self.cfg.get("mold_enabled") is True:
            ids.update(self.mold.entity_ids())
            ids.update((self.cfg.get("outdoor"), self.cfg.get("weather")))
        states = {eid:self.hass.states.get(eid) for eid in ids if eid}
        climates = [climate_reading(eid,states.get(eid),unit,now)
                    for eid in sorted(self.cfg["climates"])]
        ext = external_reading(self.cfg.get("indoor"),
                               self.read_temp_state(states.get(self.cfg.get("indoor")),now,age_limit=max_age(self.cfg,"indoor")))
        trv = thermostat_reading(climates)
        choice = self.selector.choose(now, ext, trv)
        indoor = choice.value
        if self.mold_events.active:
            # Keep source recovery and the periodic fallback on the same ordered queue.
            self.mold_events.enqueue()
            mold_attributes = self.mold_events.latest
        else:
            mold_attributes = await self.mold.observe(now, states, choice)
        source_key = choice.key if indoor is not None else ("none", ())
        if self.last_source_key != source_key:
            self.last_source_key = source_key
            self.source_log = (self.source_log + [{"ts":now, "source":source_key[0],
                "members":list(source_key[1]), "quality":choice.quality, "warning":choice.warning}])[-100:]
            self.observer.invalidate("Raumtemperaturquelle geändert; Messzyklus neu starten")
            await self.save()
        outdoor = self.read_temp_state(states.get(self.cfg.get("outdoor")),now,age_limit=max_age(self.cfg,"outdoor"))
        source = self.cfg.get("outdoor")
        if outdoor is None or not -50 <= outdoor <= 60:
            outdoor = self.read_temp_state(states.get(self.cfg.get("weather")),now,True)
            source = self.cfg.get("weather")
        target, active, climate_context, climate_error = heat_sample(climates)
        window = self.cfg.get("window")
        ws = states.get(window) if window else None
        allowed = not window or (ws is not None and ws.state == "off")
        fault_attributes = self.faults.observe(now=now, choice=choice, states=states,
            climates=climates, target=target, active=active, climate_context=climate_context,
            climate_error=climate_error, window_id=window)
        reports = [report_timestamp(states.get(eid)) for eid in choice.members]
        report = min(reports) if reports and all(t is not None for t in reports) else None
        precise = report is not None and 0 <= now-report <= PRECISION_AGE
        outside_report = report_timestamp(states.get(source))
        outdoor_precise = (outside_report is not None and 0 <= now-outside_report <=
                           (3*3600 if source == self.cfg.get("weather") else PRECISION_AGE))
        estimate = None
        if not allowed:
            self.observer.invalidate("Fenster offen oder Kontakt nicht verfügbar")
        elif indoor is None or outdoor is None:
            self.observer.invalidate("Temperaturquelle fehlt oder ist veraltet")
        elif not precise or not outdoor_precise:
            self.observer.invalidate("Temperaturmeldung zu alt für Lernmessung")
        elif climate_error == "Thermostat-Heiz-Sollwerte unterscheiden sich":
            self.observer.awaiting_targets(climate_error)
        elif climate_error is not None:
            self.observer.invalidate(climate_error)
        else:
            sample = Sample(now,indoor,outdoor,target,source,active,
                            (source_key,climate_context),choice.source,choice.members,report)
            result = self.observer.push(sample)
            if result is not None:
                await self.save()
            if sample.valid() and choice.source == "external":
                estimate = self.observer.recommendation(sample, self.cfg["comfort"])
        heats = [x for x in self.observer.history if x["kind"]=="heat"]
        cools = [x for x in self.observer.history if x["kind"]=="cool"]
        weekly_attributes = self.schedule.observe(now)
        weekly_attributes["schedule_control_enabled"] = self.sync.schedule_armed
        try:
            info = self.comfort.observe(now, weekly_attributes,
                indoor if choice.source=="external" and precise else None,
                stamp(states.get(self.cfg.get("indoor"))),allowed,climates,outdoor if outdoor_precise else None)
            info["mode"] = (self.sync.comfort_request(info,states,now)
                            if self.comfort_writable else "Nur Beobachtung · Lernspeicher prüfen")
            weekly_attributes["rw23_comfort"] = info
        except Exception:
            self.sync.comfort_ready = False
            self.comfort.reset()
            weekly_attributes["rw23_comfort"] = {"mode":"Pausiert","reason":"Berechnungsfehler"}
            _LOG.exception("Komfortregelung pausiert")
        await self.flush_comfort(now)
        weekly_attributes["rw23_warmup"] = self.warmup.observe(
            now, weekly_attributes, indoor if precise and choice.source == "external" else None,
            self.cfg.get("indoor") if choice.source == "external" else None,
            allowed, climates, outdoor if outdoor_precise and outdoor is not None and -50 <= outdoor <= 60 else None, source,
            report_ts=report if precise else None)
        weekly_attributes.update(self.trial.observe(self.cfg,now,states,climates,
            indoor if allowed and precise and choice.source=="external" else None,
            weekly_attributes.get("schedule_target")))
        calendar_attributes = await self.calendar.observe(self.hass,now,weekly_attributes)
        if self.mold_events.active:
            mold_attributes = self.mold_events.latest
        # Recorder keeps compact real HA report times, not poll times. The
        # wider device-specific monitoring allowance must not draw a fresh
        # precision-analysis curve through a reporting gap.
        room_report = report_timestamp(states.get(self.cfg.get("indoor")))
        rh_state = states.get(self.cfg.get("mold_indoor_humidity"))
        rh_report = None
        try:
            if (rh_state.attributes.get("unit_of_measurement") == "%" and
                    float(rh_state.state) == mold_attributes.get("mold_indoor_humidity")):
                rh_report = report_timestamp(rh_state)
        except (AttributeError, TypeError, ValueError):
            pass
        display_states = dict(states)
        display_humidity = self.cfg.get("mold_indoor_humidity")
        if display_humidity and display_humidity not in display_states:
            display_states[display_humidity] = self.hass.states.get(display_humidity)
        self._attr_native_value = self.observer.status[:255]
        self._attr_extra_state_attributes = {
            "raumwaerme_analysis":True, "program_version": VERSION, "mode":"scheduled_control" if self.sync.schedule_armed else ("setpoint_sync" if self.sync.plan.enabled else "observation_only"),
            "sync_enabled":self.sync.plan.enabled, "sync_status":self.sync.status(),
            "indoor_temperature":indoor, "outdoor_temperature":outdoor,
            "sensor_freshness":diagnostics(self.cfg,states,now),
            "rw23_measurement_reports":{"room":room_report,"humidity":rh_report},
            "rw24_display":display_snapshot(self.cfg,display_states,now,unit),
            "temperature_source_mode":self.source_mode, "indoor_source":choice.source if indoor is not None else "none",
            "indoor_quality":choice.quality, "indoor_warning":choice.warning,
            "indoor_source_entities":list(choice.members), "external_indoor_temperature":ext.value,
            "thermostat_indoor_temperature":trv.value,
            "indoor_source_difference":round(trv.value-ext.value,2) if trv.value is not None and ext.value is not None else None,
            "last_indoor_source_change":self.source_log[-1] if self.source_log else None,
            "thermostat_diagnostics":climates, "effective_heat_target":target,
            "climate_warning":climate_error,
            "outdoor_source":source, "comfort_target":self.cfg["comfort"],
            "estimated_heat_minutes":estimate,
            "heat_cycles":len(heats), "verified_heat_cycles":sum(h.get("verified") is True for h in heats), "cool_cycles":len(cools),
            "last_heat_minutes":heats[-1]["minutes"] if heats else None,
            "last_cooling_rate":cools[-1]["rate"] if cools else None,
            "last_cooling_activity_known":cools[-1]["activity_known"] if cools else None,
            "last_heat":heats[-1] if heats else None, "last_cooling":cools[-1] if cools else None,
            "rw22_preview":self.schedule.analysis_preview(now),
            "history_storage":"local",
            "history_limit":MAX_HISTORY_RECORDS,
            "archived_configurations":len(self.archive),
            **fault_attributes, **mold_attributes, **weekly_attributes, **self.sync.schedule_attributes(), **calendar_attributes
        }

    async def save(self):
        self.archive = retain_archived_history(self.archive, len(self.observer.history))
        await self.store.async_save({"signature":self.signature,
            "history":self.observer.history,"archive":self.archive,"source_log":self.source_log})
