"""Per-room optional calendar preview. Never feeds RoomSync or heating targets."""
from asyncio import wait_for
from datetime import datetime, timezone
from .calendar_runtime_preview import CalendarAssignment, async_preview
from .room_config import room_config

FIELDS=("calendar_site","calendar_person","calendar_entities","calendar_programs")
SITES=("Rattelsdorf","Laimbach")
MAX_SOURCES=4
MAX_RULES=24
MAX_TEXT=100
MAX_READ_SECONDS=10

def normalize(data):
    site=data.get("calendar_site")
    person=data.get("calendar_person")
    entities=data.get("calendar_entities")
    rules=data.get("calendar_programs")
    if site not in SITES or not isinstance(person,str) or not 1<=len(person.strip())<=60:
        raise ValueError("calendar_invalid")
    if not isinstance(entities,list) or not 1<=len(entities)<=MAX_SOURCES or not all(isinstance(e,str) for e in entities) or len(set(entities))!=len(entities):
        raise ValueError("calendar_invalid")
    if not isinstance(rules,str) or len(rules)>MAX_RULES*(2*MAX_TEXT+5):
        raise ValueError("calendar_rules_invalid")
    programs={}
    for line in rules.splitlines():
        if not line.strip():
            continue
        parts=line.split("=>")
        if len(parts)!=2:
            raise ValueError("calendar_rules_invalid")
        title,program=(x.strip() for x in parts)
        if not 1<=len(title)<=MAX_TEXT or not 1<=len(program)<=MAX_TEXT or title in programs or len(programs)>=MAX_RULES:
            raise ValueError("calendar_rules_invalid")
        programs[title]=program
    if not programs:
        raise ValueError("calendar_rules_invalid")
    # Validate canonical domain spelling and bounded mappings with original adapter.
    for e in entities:
        CalendarAssignment(e,site,person.strip(),("room",),programs)
    return dict(calendar_site=site,calendar_person=person.strip(),calendar_entities=list(entities),
                calendar_programs="\n".join(f"{title} => {program}" for title,program in programs.items()))

def assignments(cfg, room_id):
    c=normalize(cfg)
    programs=dict(tuple(x.strip() for x in line.split("=>")) for line in c["calendar_programs"].splitlines())
    return tuple(CalendarAssignment(e,c["calendar_site"],c["calendar_person"],(room_id,),programs)
                 for e in c["calendar_entities"])

def scope_conflict(cfg,entries,own_id):
    """Same calendar may serve several rooms only with identical site/person."""
    own=(cfg["calendar_site"],cfg["calendar_person"].casefold())
    sources=set(cfg["calendar_entities"])
    for entry in entries:
        if entry.entry_id==own_id:
            continue
        other=room_config(entry)
        if other.get("calendar_preview_enabled") is not True:
            continue
        try:
            candidate=normalize(other)
        except (ValueError,TypeError):
            # Avoid reading if a malformed active entry references the same source.
            raw=other.get("calendar_entities")
            if isinstance(raw,list) and any(isinstance(x,str) and x in sources for x in raw):
                return True
            continue
        if sources.intersection(candidate["calendar_entities"]) and own!=(candidate["calendar_site"],candidate["calendar_person"].casefold()):
            return True
    return False

def is_local(hass,eid):
    from homeassistant.helpers import entity_registry as er
    entry=er.async_get(hass).async_get(eid)
    return entry is not None and entry.domain=="calendar" and entry.platform=="local_calendar"

class RoomCalendarPreview:
    def __init__(self,room_id,cfg):
        self.room_id=room_id
        self.cfg=cfg
        self.enabled=cfg.get("calendar_preview_enabled") is True

    async def observe(self,hass,timestamp,week):
        fallback=week.get("schedule_status")=="preview"
        out=dict(calendar_preview_enabled=self.enabled,calendar_preview_status="disabled",
                 calendar_preview_program=None,calendar_weekly_available=fallback,calendar_preview_conflict=False)
        if not self.enabled:
            return out
        try:
            cfg=normalize(self.cfg)
            selected=assignments(cfg,self.room_id)
        except (ValueError,TypeError):
            out["calendar_preview_status"]="invalid"
            return out
        if scope_conflict(cfg,hass.config_entries.async_entries("raumwaerme"),self.room_id):
            out.update(calendar_preview_status="scope_conflict",calendar_preview_conflict=True)
            return out
        if not all(is_local(hass,eid) for eid in cfg["calendar_entities"]):
            out["calendar_preview_status"]="unavailable"
            return out
        try:
            result=await wait_for(async_preview(hass,selected,cfg["calendar_site"],cfg["calendar_person"],
                self.room_id,datetime.fromtimestamp(timestamp,timezone.utc),
                ("weekly",week.get("schedule_phase")) if fallback else None),MAX_READ_SECONDS)
        except (ValueError,TypeError,TimeoutError):
            out["calendar_preview_status"]="unavailable"
            return out
        out.update(calendar_preview_status=result.status,calendar_preview_conflict=result.conflict)
        if result.status=="block":
            out["calendar_preview_program"]=result.decision[0]
        return out
