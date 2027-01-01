"""Home Assistant adapter for the independent synchronization state machine."""
import asyncio
import logging
from copy import deepcopy
from datetime import datetime, timezone
from time import monotonic
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event
from .const import DOMAIN
from .room_config import room_config, sync_overlap
from .sync import HeatingState, SyncPlan
from .schedule_config import SchedulePreview
from .schedule_steps import AutomaticStepGate, identities, effective
from .schedule_gate_preview import Proposal

_LOGGER = logging.getLogger(__name__)


class RoomSync:
    def __init__(self, hass, entry, config):
        self.hass, self.entry = hass, entry
        self.plan = SyncPlan(config["climates"], config.get("sync_enabled") is True)
        self.unsubscribe = None
        self.timer = None
        self.ack_timer = None
        self.recovery_timer = None
        self.task = None
        self.manual_ids = None
        self.logged_fault = None
        self.active = False
        self.schedule = SchedulePreview(entry.entry_id, config)
        self.schedule_armed = (config.get("schedule_control_enabled") is True
                               and self.schedule.plan is not None
                               and bool(self.plan.members)
                               and (len(self.plan.members)==1 or self.plan.enabled))
        self.comfort_ready = False
        self.comfort_at = monotonic()
        self.schedule_cfg = deepcopy(config)
        self.schedule_gate = AutomaticStepGate(self.device_ids)
        self.schedule_timer = None
        self.schedule_status = "Warte auf nächsten geplanten Wechsel" if self.schedule_armed else "Aus"
        self.schedule_pending = False

    @callback
    def start(self):
        # No writes or first reconciliation; only subscribe to future state changes.
        if self.plan.enabled or self.schedule_armed:
            if self.plan.enabled:
                self.manual_ids = self.device_ids()
            self.active = True
            self.unsubscribe = async_track_state_change_event(self.hass, self.plan.members, self.on_change)
        if self.schedule_armed:
            self.schedule_tick()

    @callback
    def stop(self):
        self.active = False
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None
        if self.schedule_timer:
            self.schedule_timer.cancel()
            self.schedule_timer = None
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.ack_timer:
            self.ack_timer.cancel()
            self.ack_timer = None
        if self.recovery_timer:
            self.recovery_timer.cancel()
            self.recovery_timer = None
        if self.task and not self.task.done():
            self.task.cancel()

    @callback
    def on_change(self, event):
        if not self.active:
            return
        payload = event.data
        old = HeatingState.from_state(payload.get("old_state"))
        new = HeatingState.from_state(payload.get("new_state"))
        if self.schedule_armed:
            if (not old or not new or old.mode!=new.mode or
                (old.target!=new.target and not (self.schedule_pending and
                 self.plan.pending.get(payload["entity_id"])==new.target))):
                self.comfort_ready=False
            self.check_pending()
            if self.plan.fault:
                self.update_schedule_completion()
                return
        now = monotonic()
        # A deferred manual value must not survive replacement of a registered
        # thermostat, even if the new device has the same entity_id.
        if (self.plan.manual_source is not None and self.manual_ids != self.device_ids()):
            self.plan.fail("Gerätezuordnung während Kopplung geändert; Kopplung pausiert")
        changed = self.plan.changed(payload["entity_id"], old, new, now)
        self.update_schedule_completion()
        if not self.plan.pending and self.ack_timer:
            self.ack_timer.cancel()
            self.ack_timer = None
        self.note_fault()
        # Separate read-only timer, never invokes transfer. Never rearm a
        # scheduled controller automatically after a fault.
        if self.plan.fault and not self.schedule_armed:
            if self.recovery_timer:
                self.recovery_timer.cancel()
                self.recovery_timer = None
            if self.plan.recovery_candidate is not None:
                self.recovery_timer = self.hass.loop.call_later(
                    max(0.01, self.plan.recovery_after-now+0.01), self.check_recovery)
        if changed:
            if self.timer:
                self.timer.cancel()
            self.timer = self.hass.loop.call_later(max(1.0, self.plan.settle_until-now+0.01), self.launch)

    def note_fault(self):
        # Publish genuine stalls once, rather than silently latching a fault
        # or flooding the Home Assistant log on each sensor poll.
        if not self.plan.fault:
            self.logged_fault = None
        elif self.logged_fault != self.plan.status:
            self.logged_fault = self.plan.status
            _LOGGER.warning("Raumwärme: Kopplung/Steuerung pausiert (%s): %s",
                            self.entry.entry_id, self.plan.status)

    @callback
    def check_ack_deadline(self):
        self.ack_timer = None
        if not self.active or not self.plan.pending:
            return
        now = monotonic()
        if now < self.plan.deadline:
            self.ack_timer = self.hass.loop.call_later(self.plan.deadline-now+0.01,
                                                       self.check_ack_deadline)
            return
        self.plan.expired(now)
        self.update_schedule_completion()
        self.note_fault()

    @callback
    def check_recovery(self):
        self.recovery_timer = None
        cfg = room_config(self.entry)
        if (not self.active or self.schedule_armed or cfg.get("sync_enabled") is not True
                or tuple(dict.fromkeys(cfg["climates"])) != self.plan.members
                or self.manual_ids != self.device_ids()
                or self.timer or (self.task and not self.task.done())
                or sync_overlap(cfg, self.hass.config_entries.async_entries(DOMAIN), self.entry.entry_id)
                or not self.hass.services.has_service("climate", "set_temperature")):
            self.plan.recovery_candidate = None
            return
        window = cfg.get("window")
        if window:
            state = self.hass.states.get(window)
            if state is None or state.state != "off":
                self.plan.recovery_candidate = None
                return
        states = {eid: HeatingState.from_state(self.hass.states.get(eid)) for eid in self.plan.members}
        if not self.plan.recover(states, monotonic()):
            # A failed check is not a permanent deferred permission.
            self.plan.recovery_candidate = None
        self.note_fault()

    @callback
    def launch(self):
        self.timer = None
        if self.active:
            if self.task and not self.task.done():
                # HA may emit the exact acknowledgement before its service
                # coroutine finishes. Never create a competing writer for a
                # queued source edit; wait only within the prior deadline.
                now = monotonic()
                if (self.plan.candidate is not None and not self.plan.fault
                        and not self.plan.pending and now < self.plan.deadline):
                    self.timer = self.hass.loop.call_later(
                        min(1.0, self.plan.deadline-now), self.launch)
                    return
                self.plan.fail("Vorherige Übertragung noch aktiv; Kopplung pausiert")
                self.note_fault()
                return
            self.task = self.hass.async_create_task(self.transfer())

    async def transfer(self):
        cfg = room_config(self.entry)
        if (not self.active or cfg.get("sync_enabled") is not True
                or tuple(dict.fromkeys(cfg["climates"])) != self.plan.members):
            self.plan.candidate, self.plan.conflict = None, False
            return
        if self.manual_ids != self.device_ids():
            self.plan.fail("Gerätezuordnung geändert; Kopplung pausiert")
            self.note_fault()
            return
        if sync_overlap(cfg, self.hass.config_entries.async_entries(DOMAIN), self.entry.entry_id):
            self.plan.fail("Thermostate in mehreren Räumen; Kopplung pausiert")
            return
        # Respect an optional window contact; no implicit change of HVAC mode.
        window = cfg.get("window")
        if window:
            state = self.hass.states.get(window)
            if state is None or state.state != "off":
                self.plan.candidate, self.plan.conflict = None, False
                self.plan.status = "Fenster offen oder Kontakt nicht verfügbar; keine Übertragung"
                return
        if not self.hass.services.has_service("climate", "set_temperature"):
            self.plan.fail("Temperaturdienst fehlt; Kopplung pausiert")
            return
        states = {eid: HeatingState.from_state(self.hass.states.get(eid)) for eid in self.plan.members}
        batch = self.plan.prepare(states, monotonic())
        if batch is None:
            return
        targets, target = batch
        if self.ack_timer:
            self.ack_timer.cancel()
        self.ack_timer = self.hass.loop.call_later(
            max(0.01,self.plan.deadline-monotonic()+0.01), self.check_ack_deadline)
        try:
            await self.hass.services.async_call("climate", "set_temperature",
                {"entity_id": targets, "temperature": target}, blocking=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.plan.fail("Sollwertübertragung fehlgeschlagen; Kopplung pausiert")
            _LOGGER.exception("Raumwärme: Sollwertkopplung fehlgeschlagen")

    def device_ids(self):
        return identities(self.hass, self.plan.members)

    def check_pending(self):
        if self.schedule_pending and self.plan.pending:
            flags, states = self.schedule_snapshot()
            gate = self.schedule_gate
            if (not flags["armed"] or not flags["celsius"] or
                    not gate.still_valid(states, gate.target)):
                self.plan.fail("Gerät oder Schrittweite während Übertragung geändert")

    def schedule_snapshot(self):
        cfg=room_config(self.entry)
        window=cfg.get("window")
        ws=self.hass.states.get(window) if window else None
        # HA climate setpoint is in the system unit; require Celsius explicitly.
        unit=self.hass.config.units.temperature_unit
        flags=dict(armed=self.active and self.schedule_armed and {k:v for k,v in cfg.items() if k!="plan_slots"}=={k:v for k,v in self.schedule_cfg.items() if k!="plan_slots"},
                   window_clear=not window or (ws is not None and ws.state=="off"),
                   exclusive=not sync_overlap(cfg,self.hass.config_entries.async_entries(DOMAIN),self.entry.entry_id),
                   celsius=str(unit)=="°C",
                   sync_quiet=(not self.timer and not (self.task and not self.task.done())
                               and monotonic()>=self.plan.settle_until
                               and self.hass.services.has_service("climate","set_temperature")))
        states={e:HeatingState.from_state(self.hass.states.get(e)) for e in self.plan.members}
        return flags,states

    @callback
    def schedule_tick(self, now=None):
        if self.schedule_timer:
            self.schedule_timer.cancel()
        self.schedule_timer=None
        if not self.active or not self.schedule_armed:
            return
        try:
            self.check_pending()
            self.plan.expired(monotonic())
            self.update_schedule_completion()
            flags,states=self.schedule_snapshot()
            proposal=self.schedule_gate.observe(now or datetime.now(timezone.utc),self.schedule.plan,
                self.plan,states,**flags,tick_monotonic=monotonic())
            if proposal.status!="waiting":
                self.comfort_ready=False
                if proposal.status in ("proposal","matched") and self.schedule_cfg.get("adaptive_comfort") is True:
                    view=self.schedule.observe((now or datetime.now(timezone.utc)).timestamp())
                    self.comfort_ready=view.get("schedule_phase")=="comfort"
                    self.comfort_at=monotonic()
            labels={"off":"Aus oder Konfiguration geändert","observing":"Warte auf nächsten geplanten Wechsel",
                    "gap":"Zeitlücke: kein Nachholen","clock_adjusted":"Uhrzeit korrigiert: kein Nachholen","waiting":None,
                    "blocked":"Wechsel gesperrt: Geräte, Fenster oder konkurrierende Steuerung prüfen",
                    "unknown_step":"Wechsel gesperrt: Zielwert am Thermostat noch nicht gemeldet",
                    "matched":"Geplanter Sollwert bereits gemeldet","invalid":"Ungültiger Zeitplan"}
            if proposal.status=="proposal":
                # Single writer and shared acknowledgement state, reserved before
                # dispatch; no separate loop, retries or manual override writes.
                self.plan.pending=dict.fromkeys(proposal.members,proposal.target)
                self.plan.deadline=monotonic()+60
                self.plan.status="Zeitplan: warte auf Sollwertmeldungen"
                self.schedule_status="Geplanter Wechsel angefordert"
                self.schedule_pending=True
                self.task=self.hass.async_create_task(self.schedule_transfer(proposal,states))
            elif labels.get(proposal.status) and not self.plan.fault:
                self.schedule_status=labels[proposal.status]
                if proposal.status == "unknown_step":
                    gate = self.schedule_gate
                    details = " | ".join(f"{e} – {v}" for e, v in gate.detail.items())
                    self.schedule_status = f"Wechsel gesperrt ({self.schedule_gate.requested:g} °C) – {details}"
        except Exception:
            self.plan.fail("Zeitsteuerung: Fehler; Steuerung pausiert")
            self.schedule_status="Fehler: Zeitsteuerung pausiert"
            _LOGGER.exception("Raumwärme: Zeitsteuerung fehlgeschlagen")
        finally:
            if self.active and self.schedule_armed:
                self.schedule_timer=self.hass.loop.call_later(30,self.schedule_tick)

    def comfort_valid(self, token):
        sample, expected, target, captured, utc = token
        now = datetime.now(timezone.utc).timestamp()
        if (not self.comfort_ready or self.schedule_cfg.get("adaptive_comfort") is not True
                or not 0 <= monotonic()-captured <= 10 or not 0 <= now-utc <= 15
                or any(self.hass.states.get(k) is not v for k,v in sample.items())):
            return False
        view=self.schedule.observe(now)
        if (view.get("schedule_phase")!="comfort" or view.get("schedule_target")!=expected
                or target not in (expected,expected-.5)):
            return False
        edge=view.get("schedule_next")
        return not edge or datetime.fromisoformat(edge).timestamp()-now>180

    def comfort_request(self, info, states, utc):
        """Reserve the existing single writer only for a bounded, fresh proposal."""
        if self.schedule_cfg.get("adaptive_comfort") is not True or not self.schedule_armed:
            return "Beobachtung"
        if not self.comfort_ready:
            return "Pausiert bis zum nächsten Komfortwechsel"
        if self.plan.fault:
            return "Kopplung gestört"
        target=info.get("request")
        if target is None:
            return "Aktiv · kein Stellbefehl"
        if monotonic()-self.comfort_at<600:
            return "Mindestabstand zwischen Änderungen"
        flags,current=self.schedule_snapshot()
        if not all(flags.values()) or self.plan.pending or self.plan.candidate or self.plan.conflict:
            return "Übertragung gesperrt"
        expected=info["target"]
        old=expected if target<expected else expected-.5
        gate=self.schedule_gate
        if (not current or set(gate.initial or {})!=set(current) or gate.initial!=self.device_ids()
                or any(not isinstance(s,HeatingState) or s.target!=old or not effective(s).supports(target)
                       or not effective(s).supports(old) for s in current.values())):
            return "Gerät, Sollwert oder Schrittweite prüfen"
        keys=[*current,self.schedule_cfg.get("indoor"),self.schedule_cfg.get("window")]
        sample={k:states.get(k) for k in keys if k}
        token=(sample,expected,target,monotonic(),utc)
        if not self.comfort_valid(token):
            return "Messwerte geändert oder Planwechsel steht bevor"
        gate.target=target
        gate.capabilities=gate._capabilities(current)
        proposal=Proposal("proposal",tuple(current),target)
        self.plan.pending=dict.fromkeys(current,target)
        self.plan.deadline=monotonic()+60
        self.schedule_pending=True
        self.plan.status=self.schedule_status="Komfortregelung wartet auf Rückmeldungen"
        self.comfort_at=monotonic()
        self.task=self.hass.async_create_task(self.schedule_transfer(proposal,current,token))
        return "Änderung angefordert · Rückmeldung ausstehend"

    async def schedule_transfer(self, proposal, snapshot, comfort=None):
        try:
            flags,states=self.schedule_snapshot()
            if (comfort is not None and (not self.comfort_valid(comfort) or self.plan.fault)
                    or not all(flags[k] for k in ("armed","window_clear","exclusive","celsius"))
                    or not self.hass.services.has_service("climate","set_temperature")
                    or not self.schedule_gate.still_valid(states, proposal.target)
                    or self.plan.expired(monotonic()) or states!=snapshot
                    or self.plan.pending!=dict.fromkeys(proposal.members,proposal.target)):
                self.plan.fail("Zeitplan vor Übertragung gesperrt")
                return
            await self.hass.services.async_call("climate","set_temperature",
                {"entity_id":list(proposal.members),"temperature":proposal.target},blocking=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.plan.fail("Zeitplanübertragung fehlgeschlagen; Steuerung pausiert")
            _LOGGER.exception("Raumwärme: Zeitplanübertragung fehlgeschlagen")

    def update_schedule_completion(self):
        if not self.schedule_pending:
            return
        if self.plan.fault:
            self.schedule_status="Zeitsteuerung pausiert: "+self.plan.status
        elif not self.plan.pending:
            self.schedule_status="Geplante Sollwerte gemeldet (keine physische Bestätigung)"
        else:
            return
        self.schedule_pending=False

    def schedule_attributes(self):
        self.plan.expired(monotonic())
        self.update_schedule_completion()
        self.note_fault()
        return {"schedule_control_enabled":self.schedule_armed,
                "schedule_control_status":self.schedule_status,
                "schedule_control_fault":self.plan.fault if self.schedule_armed else False}

    def status(self):
        self.plan.expired(monotonic())
        self.note_fault()
        return self.plan.status
