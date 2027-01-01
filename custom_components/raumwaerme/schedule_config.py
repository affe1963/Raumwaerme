"""Opt-in weekly preview; no IO, commands, or changes to the existing RoomSync."""
from datetime import datetime, timezone
import re
from .plan_period import wrap
from .weekly_schedule import WeeklySchedule, HeatingWindow, MAX_WINDOWS_PER_DAY

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_FIELDS = tuple("schedule_"+day for day in DAYS)
FIELDS = ("schedule_comfort", "schedule_setback", *DAY_FIELDS)

def normalize(data):
    """Validate the entire plan, preserving empty days and explicit overnight windows."""
    result = {}
    windows = []
    for day, key in enumerate(DAY_FIELDS):
        v = data.get(key, "")
        if not isinstance(v, str) or len(v)>240:
            raise ValueError("invalid window")
        items = [x.strip() for x in v.split(",")] if v.strip() else []
        if len(items)>MAX_WINDOWS_PER_DAY:
            raise ValueError("too many windows")
        normalized = []
        for item in items:
            m = re.fullmatch(r"([0-9]{2}:[0-9]{2})\s*[-–]\s*([0-9]{2}:[0-9]{2})",item)
            if not m:
                raise ValueError("invalid window")
            windows.append(HeatingWindow(day,*m.groups()))
            normalized.append("-".join(m.groups()))
        result[key] = ", ".join(normalized)
    plan = WeeklySchedule("preview",True,data.get("schedule_comfort"),data.get("schedule_setback"),tuple(windows))
    result.update(schedule_comfort=plan.comfort_target, schedule_setback=plan.setback_target)
    return result, tuple(windows)

def from_form(data):
    cfg = dict(data)
    if cfg.get("schedule_copy_weekdays") is True:
        for key in DAY_FIELDS[1:5]:
            cfg[key]=cfg.get(DAY_FIELDS[0],"")
    return normalize(cfg)[0]

class SchedulePreview:
    def __init__(self, room_id, cfg):
        self.enabled=cfg.get("schedule_preview_enabled") is True
        self.visit=cfg.get("plan_visit")
        self.name=cfg.get("plan_name","Wochenplan")
        self.plan=None
        if self.enabled:
            try:
                fields, windows=normalize(cfg)
                base=WeeklySchedule(room_id,True,fields["schedule_comfort"],fields["schedule_setback"],windows)
                self.plan=wrap(base,self.visit,normalize)
            except (ValueError,TypeError,KeyError):
                pass

    def observe(self, timestamp):
        out=dict(schedule_preview_enabled=self.enabled, schedule_status="disabled",
                 schedule_phase=None,schedule_target=None,schedule_next=None,
                 schedule_control_enabled=False)
        if not self.enabled:
            return out
        if self.plan is None:
            out["schedule_status"]="invalid"
            return out
        out["schedule_name"]=self.name
        if self.visit and timestamp<self.visit["end"]:
            v=self.visit
            out.update(schedule_return_name=self.name,schedule_return_at=datetime.fromtimestamp(
                v["end"],timezone.utc).isoformat(),schedule_temporary_name=v["plan"]["plan_name"])
            if timestamp>=v["start"]:
                out["schedule_name"]=v["plan"]["plan_name"]
        d=self.plan.decision(datetime.fromtimestamp(timestamp, timezone.utc))
        out.update(schedule_status="preview",schedule_phase=d.scheduled_phase,
                   schedule_target=d.scheduled_target,
                   schedule_next=d.next_transition.isoformat() if d.next_transition else None)
        return out


    def analysis_preview(self, timestamp):
        """Forward-only weekly/temporary plan blocks. No calendar or manual claims."""
        if not self.enabled or self.plan is None:
            return []
        rows = []
        cursor = timestamp
        horizon = timestamp + 25 * 3600  # Dev023: full local day including autumn DST
        # The weekly model allows up to 12 daytime windows; bound work per call.
        for _ in range(64):
            view = self.observe(cursor)
            if view["schedule_status"] != "preview":
                break
            next_at = view["schedule_next"]
            edge = min(horizon, datetime.fromisoformat(next_at).timestamp()) if next_at else horizon
            if edge <= cursor:
                break
            rows.append(dict(start=datetime.fromtimestamp(cursor,timezone.utc).isoformat(),
                end=datetime.fromtimestamp(edge,timezone.utc).isoformat(),
                target=view["schedule_target"], name=view["schedule_name"]))
            cursor = edge
            if cursor >= horizon:
                break
        return rows
