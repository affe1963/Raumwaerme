"""One-shot read-only HA calendar adapter, NOT wired into heating or polling.

The caller supplies explicit site/person/room assignments and a weekly fallback.
Only matching sources are read; unavailable sources are not evidence of absence.
No event creation, mutation, logging of event titles, storage or climate calls.
"""
from asyncio import wait_for
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from collections.abc import Mapping
import re
from .calendar_blocks import identifier, instant, preview
from .calendar_import import candidates

MAX_ASSIGNMENTS = 32
MAX_ROOM_SOURCES = 8
MAX_ROOMS = 32
MAX_PROGRAMS = 64
QUERY_MARGIN = timedelta(seconds=1)
READ_TIMEOUT = 10

@dataclass(frozen=True)
class CalendarAssignment:
    source: str
    site: str
    person: str
    rooms: tuple[str, ...]
    programs: Mapping

    def __post_init__(self):
        if not isinstance(self.source,str) or not re.fullmatch(r"calendar\.[a-z0-9_]+",self.source):
            raise ValueError("Kalender auswählen")
        for value in (self.site,self.person):
            identifier(value)
        if not isinstance(self.rooms,tuple) or not 1<=len(self.rooms)<=MAX_ROOMS:
            raise ValueError("Räume auswählen")
        for room in self.rooms:
            identifier(room)
        if len(set(self.rooms))!=len(self.rooms):
            raise ValueError("Raum doppelt zugeordnet")
        if not isinstance(self.programs,Mapping) or not 1<=len(self.programs)<=MAX_PROGRAMS:
            raise ValueError("Programme zuordnen")
        for title, program in self.programs.items():
            identifier(title); identifier(program)
        object.__setattr__(self,"programs",MappingProxyType(dict(self.programs)))

@dataclass(frozen=True)
class CalendarPreview:
    status: str
    decision: object
    weekly_fallback: object
    failed_sources: tuple[str,...] = ()
    conflict: bool = False

def select(assignments,site,person,room):
    for value in (site,person,room):
        identifier(value)
    if not isinstance(assignments,(tuple,list)) or len(assignments)>MAX_ASSIGNMENTS:
        raise ValueError("Kalenderzuordnungen prüfen")
    source_owners={}
    for a in assignments:
        if not isinstance(a,CalendarAssignment):
            raise ValueError("Kalenderzuordnungen prüfen")
        # No same calendar in multiple site/person assignments. This prevents
        # a calendar inadvertently leaking one person's events to another site.
        if a.source in source_owners:
            raise ValueError("Kalender eindeutig nur einer Person und einem Standort zuordnen")
        source_owners[a.source]=(a.site,a.person)
    matches=tuple(a for a in assignments if a.site==site and a.person==person and room in a.rooms)
    if len(matches)>MAX_ROOM_SOURCES:
        raise ValueError("Zu viele Kalender für einen Raum")
    return matches

async def async_preview(hass, assignments, site, person, room, now, fallback):
    """Return one scoped proposal, never a service write or presence inference.

    Query spans only the requested instant to include events already
    active (HA get_events returns overlapping events). The preview never
    assumes the response is exhaustive outside this bounded read. Missing or
    failed sources yield decision=None; fallback remains available as a
    separately labeled weekly plan, never interpreted as an absence.
    """
    now=instant(now)
    matches=select(assignments,site,person,room)
    if not matches:
        return CalendarPreview("not_configured",None,fallback)
    if not hass.services.has_service("calendar","get_events"):
        return CalendarPreview("unavailable",None,fallback,tuple(a.source for a in matches))
    blocks=[]
    failed=[]
    # Request a single exact mapped entity at a time; don't read unrelated
    # calendar descriptions or calendars of other persons/sites.
    for a in matches:
        state=hass.states.get(a.source)
        if state is None or state.state not in ("on","off"):
            failed.append(a.source)
            continue
        try:
            response=await wait_for(hass.services.async_call(
                "calendar","get_events",
                {"entity_id":a.source,
                 "start_date_time":(now-QUERY_MARGIN).isoformat(),
                 "end_date_time":(now+QUERY_MARGIN).isoformat()},
                blocking=True,return_response=True),READ_TIMEOUT)
            data=candidates(response,a.source,a.site,a.person,a.rooms,a.programs)
        except Exception:
            # Do not log event payload, title, description, or exception body.
            # asyncio cancellation is BaseException and continues propagating.
            failed.append(a.source)
            continue
        blocks.extend(data)
    sentinel=object()
    decision=preview(blocks,site,person,room,now,sentinel)
    conflict=decision==(None,"conflict")
    if failed:
        return CalendarPreview("unavailable",None,fallback,tuple(failed),conflict)
    if conflict:
        return CalendarPreview("conflict",None,fallback,conflict=True)
    if decision is sentinel:
        return CalendarPreview("weekly",fallback,fallback)
    return CalendarPreview("block",decision,fallback)
