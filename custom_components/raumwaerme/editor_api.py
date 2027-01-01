"""HA event-loop only. No await between revision check and entry update."""
from datetime import datetime, timezone
from .const import DOMAIN
from .room_config import room_config
from .plan_catalog import catalog, merge, view, revision
from uuid import uuid4
from .plan_book import visit, load
from .room_config import validate
from copy import deepcopy
from .schedule_config import DAY_FIELDS

def rooms(hass):
    return {entry.entry_id:entry for entry in hass.config_entries.async_entries(DOMAIN)
            if not getattr(entry,'disabled_by',None) and room_config(entry).get('climates')}

def describe(current,entry,now):
    running=visit(current,now)
    # Display the actual configured base fields, even for an old work profile.
    base=view({**current,'plan_mode':'week','schedule_comfort':current.get('schedule_comfort',current.get('comfort',21)),
               'schedule_setback':current.get('schedule_setback',17)})
    info={'control':current.get('schedule_control_enabled') is True, 'preview':current.get('schedule_preview_enabled') is True, 'base':base if all(k in current for k in DAY_FIELDS) else None,
          'name':current.get('name') or entry.title,
          'visit':{'start':running['start'],'end':running['end'],'name':running['plan'].get('plan_name')} if running else None}
    return info

def client_catalog(entry,current):
    result=catalog(entry.entry_id,current)
    result["revision"]=revision([result["revision"],entry.options.get("rw22_generation"),
                                str(getattr(entry,"modified_at",""))])
    return result

def activate(hass,entry,current,data,now):
    key=entry.entry_id
    before=client_catalog(entry,current)
    if set(data)!={"action","room","revision","slot","minutes"} or data['room']!=key or data['revision']!=before['revision']:
        raise ValueError("Raum oder Revision geändert")
    action,slot,minutes=data["action"],data["slot"],data["minutes"]
    if type(minutes) is not int:
        raise ValueError("Dauer ungültig")
    updated=deepcopy(current)
    running=visit(updated,now)
    if action=="return":
        if slot is not None or minutes!=0 or not running:
            raise ValueError("Keine aktuelle Ausnahme")
        if running['start']>now.timestamp():
            updated.pop("plan_visit")
        else:
            running['end']=min(running['end'],int(now.timestamp())+120)
    elif action in ("permanent","temporary"):
        if type(slot) is not int or slot not in range(5) or running:
            raise ValueError("Platz prüfen oder Ausnahme zuerst beenden")
        end=None
        if action=="temporary":
            if minutes not in (15,60,240,1440) or not all(k in current for k in DAY_FIELDS):
                raise ValueError("Dauer oder Grundplan fehlt")
            # Refuse to recompile an inconsistent work profile silently.
            view(current)
            end=int(now.timestamp())+120+minutes*60
        elif minutes!=0:
            raise ValueError("Dauer ungültig")
        load(updated,slot,now,end)
    else:
        raise ValueError("Aktion ungültig")
    if validate(updated,hass.config_entries.async_entries(DOMAIN),key):
        raise ValueError("Raumzuordnung prüfen")
    if updated.get("schedule_control_enabled") and (not updated.get("schedule_preview_enabled") or
            len(updated["climates"])>1 and not updated.get("sync_enabled")):
        raise ValueError("Freigaben in den Raumoptionen prüfen")
    info=describe(updated,entry,now)
    fresh=catalog(key,updated)
    if updated!=current:
        hass.config_entries.async_update_entry(entry,options={**entry.options,'room':updated,'rw22_generation':uuid4().hex})
        if room_config(entry)!=updated: raise RuntimeError("Speicherstatus unklar")
    return dict(info,catalog=client_catalog(entry,updated),activation=action)

def execute(hass,admin,msg):
    if not admin:
        raise PermissionError
    entries=rooms(hass)
    if 'room' not in msg:
        if 'draft' in msg: raise ValueError('Raum fehlt')
        return [{'id':k,'name':room_config(v).get('name') or v.title} for k,v in entries.items()]
    key=msg['room']
    if key not in entries: raise ValueError('Unbekannter Raum')
    entry=entries[key]
    current=room_config(entry)
    now=datetime.now(timezone.utc)
    info=describe(current,entry,now)
    if 'draft' not in msg:
        return dict(info,catalog=client_catalog(entry,current))
    data=msg['draft']
    if isinstance(data,dict) and 'action' in data:
        return activate(hass,entry,current,data,now)
    if not isinstance(data,dict) or not isinstance(data.get('rows'),list) or len(data['rows'])>5:
        raise ValueError('Ungültiger Planbestand')
    if sum(isinstance(r,dict) and r.get('slot') is None for r in data['rows'])>1:
        raise ValueError('Nur eine Kopie pro Vorgang')
    if data.get("revision")!=client_catalog(entry,current)["revision"]:
        raise ValueError("Raum oder Revision geändert")
    updated,fresh=merge(key,current,{**data,"revision":revision(current)},now)
    if updated!=current:
        # Only the slot list is writable, never replace current schedule, permissions or devices.
        opts=dict(entry.options,rw22_generation=uuid4().hex)
        opts['room']={**current,'plan_slots':updated['plan_slots']}
        hass.config_entries.async_update_entry(entry,options=opts)
        if room_config(entry)!=updated: raise RuntimeError('Speicherstatus unklar')
    return dict(info,catalog=client_catalog(entry,updated))

def register(hass):
    import voluptuous as vol
    from homeassistant.components import websocket_api as ws
    reloading=set()

    @ws.websocket_command({vol.Required('type'):'raumwaerme/plans',
                           vol.Optional('room'):str,vol.Optional('draft'):dict})
    @ws.async_response
    async def plans(hass,connection,msg):
        if not connection.user.is_admin:
            connection.send_error(msg['id'],'unauthorized','Administratorrechte erforderlich')
            return
        try:
            key=msg.get("room")
            if key in reloading and "draft" in msg:
                raise ValueError("Raum wird neu geladen")
            result=execute(hass,True,msg)
        except (ValueError,TypeError,KeyError,AttributeError,IndexError) as err:
            connection.send_result(msg['id'],{'error':'Plan nicht übernommen. Bitte Stand und Eingaben prüfen. '+str(err)[:100]})
            return
        if isinstance(result,dict) and "activation" in result:
            reloading.add(key)
            try:
                # Acknowledgement is not confirmation from physical thermostats.
                result["reloaded"]=bool(await hass.config_entries.async_reload(key))
            except Exception:
                result["reloaded"]=False
            finally:
                reloading.discard(key)
        connection.send_result(msg['id'],result)
    ws.async_register_command(hass,plans)
