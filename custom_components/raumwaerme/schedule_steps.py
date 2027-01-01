"""Automatic step policy for timed changes only. Never round a command."""
from dataclasses import replace
from .schedule_gate_preview import ScheduleGatePreview, Proposal
from .sync import HeatingState


def effective(state):
    if isinstance(state, HeatingState) and state.step_unreported and state.step is None:
        return replace(state, step=0.5, step_unreported=False)
    return state


class AutomaticStepGate(ScheduleGatePreview):
    def __init__(self, identity_provider):
        super().__init__()
        self.identity_provider = identity_provider
        self.initial = None
        self.target = None
        self.detail = {}

    def observe(self, now, plan, sync, states, **flags):
        identity = dict(self.identity_provider())
        if self.initial is None:
            self.initial = identity
        resolved = {e: effective(s) for e, s in states.items()}
        proposal = super().observe(now, plan, sync, resolved, **flags)
        if proposal.status not in ("proposal", "matched", "blocked"):
            return proposal
        self.requested = plan.decision(now).target
        self.detail = {}
        for e, s in resolved.items():
            if identity.get(e) != self.initial.get(e):
                self.detail[e] = "Gerätezuordnung geändert"
            elif isinstance(s, HeatingState) and s.mode == "heat" and (
                    not s.supports(self.requested) or not s.supports(s.target)):
                source = "automatisch 0,5 °C" if states[e].step_unreported else "Geräteangabe"
                self.detail[e] = f"Sollwert, Grenzen oder Schrittweite prüfen ({source})"
        if self.detail:
            return Proposal("unknown_step")
        if proposal.status == "proposal":
            self.target = proposal.target
            self.capabilities = self._capabilities(states)
        return proposal

    @staticmethod
    def _capabilities(states):
        return {eid: (s.minimum, s.maximum, s.step, s.step_unreported)
                for eid, s in states.items() if isinstance(s, HeatingState)}

    def still_valid(self, states, target):
        if (self.initial != self.identity_provider() or self.target != target or
                self.capabilities != self._capabilities(states)):
            return False
        return all(isinstance(s, HeatingState) and s.supports(target) and s.supports(s.target)
                   for s in map(effective, states.values()))


def identities(hass, members):
    """Opaque fingerprint, no serial numbers in diagnostics or settings."""
    from hashlib import sha256
    import json
    from homeassistant.helpers import entity_registry as er
    registry = er.async_get(hass)
    result = {}
    for eid in members:
        row = registry.async_get(eid)
        if row is None:
            continue
        key = (row.id, row.platform, row.unique_id, row.device_id, row.config_entry_id)
        if all(isinstance(v, str) and v for v in key):
            result[eid] = sha256(json.dumps(key).encode()).hexdigest()
    return result


