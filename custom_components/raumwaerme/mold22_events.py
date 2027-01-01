"""One read-only, room-scoped queue for HA measurements and evidence deadlines."""
from collections import deque
from datetime import datetime, timezone
from types import SimpleNamespace
import asyncio
import logging
from .measurements import external_reading
from .sensor_freshness import max_age
from .mold_runtime import _sensor_temperature

_LOGGER = logging.getLogger(__name__)


class MoldEvents:
    def __init__(self, owner):
        self.owner = owner
        self.hass = owner.hass
        self.active = False
        self.listeners = []
        self.pending = deque()
        self.timer = self.worker = None
        self.latest = {}

    def start(self):
        if self.active or self.owner.cfg.get("mold_enabled") is not True:
            return
        from homeassistant.core import callback
        from homeassistant.helpers.event import async_track_state_change_event, async_track_state_report_event
        cfg = self.owner.cfg
        ids = (*self.owner.mold.entity_ids(), cfg.get("indoor"), cfg.get("outdoor"), cfg.get("weather"))
        self.ids = frozenset(e for e in ids if isinstance(e, str) and e and e != self.owner.entity_id)
        if not self.ids:
            return

        @callback
        def report(event):
            self.enqueue()

        self.active = True
        try:
            for track in (async_track_state_change_event, async_track_state_report_event):
                self.listeners.append(track(self.hass, self.ids, report))
        except Exception:
            self.detach()
            raise
        self.latest = {k:v for k,v in self.owner._attr_extra_state_attributes.items() if k.startswith("mold_")}
        self.enqueue()

    def enqueue(self):
        if not self.active:
            return
        # Freeze the report time as HA updates last_reported in place for equal values.
        states = {}
        for eid in self.ids:
            state = self.hass.states.get(eid)
            if state is not None:
                states[eid] = SimpleNamespace(state=state.state, attributes=state.attributes,
                    last_updated=state.last_updated, last_reported=getattr(state,"last_reported",None))
        now = datetime.now(timezone.utc).timestamp()
        indoor = self.owner.cfg.get("indoor")
        choice = external_reading(indoor, _sensor_temperature(states.get(indoor), now, 0, 45, max_age(self.owner.cfg, "indoor")))
        if self.owner.selector.selected == "thermostats":
            choice = external_reading(indoor, None)
        self.pending.append((now, states, choice))
        if self.worker is None or self.worker.done():
            self.worker = self.hass.async_create_task(self.drain())

    async def drain(self):
        while self.active and self.pending:
            snapshot = self.pending.popleft()
            try:
                result = await self.owner.mold.observe(*snapshot)
            except Exception:
                _LOGGER.exception("Schimmelüberwachung konnte Messwerte nicht auswerten")
                result = dict(mold_enabled=True, mold_status="data_missing",
                    mold_previous_warning_unresolved=True, mold_message="Messwerte und Speicher prüfen")
            if not self.active:
                return
            self.latest = result
            if self.timer is not None:
                self.timer.cancel()
            now = datetime.now(timezone.utc).timestamp()
            due = result.get("mold_next_check_utc_seconds") or now+60
            self.timer = asyncio.get_running_loop().call_later(max(0.01,due-now),self.enqueue)
            previous = self.owner._attr_extra_state_attributes
            self.owner._attr_extra_state_attributes = {
                **{k:v for k,v in previous.items() if not k.startswith("mold_")}, **result}
            self.owner.async_write_ha_state()

    def detach(self):
        self.active = False
        while self.listeners:
            self.listeners.pop()()
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        self.pending.clear()

    async def stop(self):
        self.detach()
        if self.worker and not self.worker.done():
            # Let an outstanding store write finish before reloading the same room.
            await self.worker
