"""Read-only comparison. Never feed an inferred correction back to a device."""
from .sensor_freshness import PRECISION_AGE as MAX_AGE, report_timestamp
from .plan_book import trial

stamp = report_timestamp

class RoomTrial:
    def __init__(self):
        self.demand=None
        self.last_target=None

    def observe(self, cfg, now, states, climates, room, target):
        band=cfg.get("trial_band",.3)
        ext=cfg.get("indoor")
        ts=stamp(states.get(ext))
        if ts is None or not 0<=now-ts<=MAX_AGE:
            room=None
        if target!=self.last_target:
            self.demand=None
        self.last_target=target
        self.demand=trial(self.demand,room,target,band)
        results={}
        kinds=cfg.get("heater_kinds",{})
        return {"tolerance_preview_c":band,"tolerance_preview_demand":self.demand,
                "heater_kinds":{e:kinds.get(e,"radiator") for e in results},
                "offset_preview":results}
