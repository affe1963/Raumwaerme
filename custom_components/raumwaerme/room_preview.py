"""Combine existing planning and humidity rules without changing HA state."""
from .night import at_night, resolve, temperature
from .planning_preview import area_presence
from .safety_preview import MoldPreview


class RoomPreview:
    def __init__(self):
        self.mold = MoldPreview()

    def evaluate(self, sites, location, area, room, presence, *, local_time,
                 night_start, night_end, minute, indoor=None, outdoor=None,
                 asleep=False, comfort_window=False):
        """Preview a target. Times and presence come from the caller's plan."""
        settings = sites[location]["areas"][area]["rooms"][room]
        night = resolve(sites, location, area, room)
        occupancy, occupancy_source = area_presence(sites, location, area, presence)
        nighttime = at_night(local_time, night_start, night_end)
        if occupancy == "away":
            base = temperature(settings.get("away_target", night["target"]))
            reason = "away"
        elif not comfort_window and (nighttime or asleep):
            base, reason = night["target"], "night"
        else:
            base = temperature(settings.get("comfort", 21))
            reason = "comfort"
        mold = self.mold.evaluate(
            (location, area, room), minute, indoor, outdoor,
            enabled=settings.get("mold_enabled", False),
            automatic=settings.get("mold_automatic", False),
            away=occupancy == "away", asleep=asleep or nighttime,
            wall_offset=settings.get("wall_offset", 1), base=base,
            cap=settings.get("mold_cap", 24), rise=settings.get("mold_rise", 3),
        )
        proposal = mold["proposal"]
        return {
            "occupancy": occupancy, "occupancy_source": occupancy_source,
            "base": base, "base_reason": reason, "night": night["target"],
            "night_source": night["source"], "proposed_target": proposal,
            "mold": mold, "mode": "simulation",
        }
