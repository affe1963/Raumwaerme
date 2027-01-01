"""One independently configurable entry per room, with explicit opt-in sync."""
from copy import deepcopy
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from .const import DOMAIN
from .measurements import MODES
from .room_config import room_config, validate
from .mold_runtime import FIELDS as MOLD_FIELDS, mold_errors
from .calendar_room_preview import FIELDS as CALENDAR_FIELDS, SITES, normalize as calendar_normalize, is_local, scope_conflict
from .schedule_config import FIELDS as SCHEDULE_FIELDS, DAY_FIELDS, from_form


# 0 = automatic device profile; all positive values are minutes.
_ROOM_AGE_FIELDS = {"indoor":"indoor_max_age", "outdoor":"outdoor_max_age"}
_MOLD_AGE_FIELDS = {"mold_indoor_humidity":"mold_indoor_humidity_max_age",
                    "mold_outdoor_humidity":"mold_outdoor_humidity_max_age",
                    "mold_wall_sensor":"mold_wall_sensor_max_age"}

def _age_selector():
    return selector.NumberSelector(selector.NumberSelectorConfig(
        min=0,max=360,step=5,mode="box",unit_of_measurement="min"))

def _age_fields(data, defaults, fields):
    errors={}
    for sensor,key in fields.items():
        if not data.get(sensor):
            data.pop(key,None)
            continue
        value=data.get(key,defaults.get(key,0))
        # Do not silently carry the former sensor's override to a replacement.
        if data.get(sensor)!=defaults.get(sensor) and value==defaults.get(key,0):
            value=0
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not (value==0 or 5<=value<=360):
            errors[key]="sensor_age_invalid"
        else:
            data[key]=int(value) if value==int(value) else value
    return errors


def source_schema(mode, options=False):
    # Both automatic choices use exactly the same sources; priority is explicit.
    labels = ("Nur externer Raumfühler", "Nur Thermostat-Isttemperaturen",
              "Beide – Raumfühler bevorzugt", "Beide – Thermostate bevorzugt")
    fields={vol.Required("temperature_source", default=mode if mode in MODES else "external"):
        selector.SelectSelector(selector.SelectSelectorConfig(
            options=[{"value":v,"label":label} for v,label in zip(MODES,labels)], mode="dropdown"))}
    if options:
        fields[vol.Optional("coldpoint_only",default=False)]=selector.BooleanSelector()
        fields[vol.Optional("planner_only",default=False)]=selector.BooleanSelector()
        fields[vol.Optional("calendar_only",default=False)]=selector.BooleanSelector()
    return vol.Schema(fields)


def schema(defaults=None, mode="external"):
    d = defaults or {}
    def field(name, required=False, default=None):
        value = d.get(name, default)
        cls = vol.Required if required else vol.Optional
        if value is not None and value != "":
            if required or isinstance(value, bool):
                return cls(name, default=value)
            return cls(name, description={"suggested_value": value})
        return cls(name)
    fields = {field("name", True, "Wohnzimmer"): selector.TextSelector()}
    if mode != "thermostats":
        fields[field("indoor", True)] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor",device_class="temperature"))
        fields[vol.Optional("indoor_max_age",default=d.get("indoor_max_age",0))]=_age_selector()
    fields.update({
        field("climates", True): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="climate", multiple=True)),
        field("outdoor"): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor",device_class="temperature")),
        vol.Optional("outdoor_max_age",default=d.get("outdoor_max_age",0)):_age_selector(),
        field("weather"): selector.EntitySelector(selector.EntitySelectorConfig(domain="weather")),
        field("comfort", True, 21): selector.NumberSelector(
            selector.NumberSelectorConfig(min=10,max=30,step=.5,mode="box",unit_of_measurement="°C")),
        field("window"): selector.EntitySelector(selector.EntitySelectorConfig(domain="binary_sensor")),
        field("adaptive_comfort", False, False): selector.BooleanSelector(),
        field("sync_enabled", False, False): selector.BooleanSelector(),
        field("mold_enabled", False, False): selector.BooleanSelector(),
        field("schedule_preview_enabled", False, False): selector.BooleanSelector(),
        field("calendar_preview_enabled", False, False): selector.BooleanSelector(),
    })
    return vol.Schema(fields)


def mold_schema(defaults=None):
    """Extra page only when the room opted in. Wall reading OR explicit estimate."""
    d = defaults or {}
    def field(name, required=False, default=None):
        value = d.get(name, default)
        cls = vol.Required if required else vol.Optional
        if value is not None and value != "":
            if required:
                return cls(name, default=value)
            return cls(name, description={"suggested_value": value})
        return cls(name)
    d={**d,"mold_interval":str(d.get("mold_interval",15))}
    humidity = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor",device_class="humidity"))
    return vol.Schema({
        field("mold_indoor_humidity", True): humidity,
        vol.Optional("mold_indoor_humidity_max_age",default=d.get("mold_indoor_humidity_max_age",0)):_age_selector(),
        field("mold_outdoor_humidity"): humidity,
        vol.Optional("mold_outdoor_humidity_max_age",default=d.get("mold_outdoor_humidity_max_age",0)):_age_selector(),
        field("mold_wall_sensor"): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor",device_class="temperature")),
        vol.Optional("mold_wall_sensor_max_age",default=d.get("mold_wall_sensor_max_age",0)):_age_selector(),
        field("mold_wall_offset"): selector.NumberSelector(
            selector.NumberSelectorConfig(min=0,max=15,step=.5,mode="box",unit_of_measurement="K")),
        field("mold_learning",True,True):selector.BooleanSelector(),
        field("mold_interval",True,str(d.get("mold_interval",15))):selector.SelectSelector(
            selector.SelectSelectorConfig(options=["5","15","30","60"],mode="dropdown")),
        field("mold_wait", True, 30): selector.NumberSelector(
            selector.NumberSelectorConfig(min=0,max=180,step=5,mode="box",unit_of_measurement="min")),
    })


def schedule_schema(defaults=None):
    d=defaults or {}
    num=selector.NumberSelector(selector.NumberSelectorConfig(min=5,max=30,step=.5,mode="box",unit_of_measurement="°C"))
    fields={vol.Required("schedule_comfort",default=d.get("schedule_comfort",d.get("comfort",21))):num,
            vol.Required("schedule_setback",default=d.get("schedule_setback",17)):num,
            vol.Optional("schedule_copy_weekdays",default=d.get("schedule_copy_weekdays") is True):selector.BooleanSelector(),
            vol.Optional("overwrite_days",default=False):selector.BooleanSelector(),
            vol.Optional("schedule_control_enabled",default=d.get("schedule_control_enabled") is True):selector.BooleanSelector()}
    for key in DAY_FIELDS:
        fields[vol.Optional(key,description={"suggested_value":d[key]}) if d.get(key)
               else vol.Optional(key)]=selector.TextSelector()
    return vol.Schema(fields)


def calendar_schema(defaults=None):
    d=defaults or {}
    def field(name,default=None):
        value=d.get(name,default)
        return vol.Required(name,default=value) if value is not None else vol.Required(name)
    return vol.Schema({
        field("calendar_site","Rattelsdorf"):selector.SelectSelector(
            selector.SelectSelectorConfig(options=list(SITES),mode="dropdown")),
        field("calendar_person"):selector.TextSelector(),
        field("calendar_entities"):selector.EntitySelector(
            selector.EntitySelectorConfig(domain="calendar",integration="local_calendar",multiple=True)),
        field("calendar_programs"):selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
    })


from .plan_flow import Planner
from .plan_book import PERSIST

class _MoldFlow(Planner):
    """Shared conditional step for creation, reconfiguration and options."""
    async def _after_room(self, data):
        data.update({k:self._defaults[k] for k in PERSIST if k in self._defaults})
        if "mold_points" in self._defaults:
            data["mold_points"]=deepcopy(self._defaults["mold_points"])
        if "heater_kinds" in data:
            data["heater_kinds"]={e:v for e,v in data["heater_kinds"].items() if e in data["climates"]}
        if data.get("mold_enabled") is True:
            self._pending_room = data
            return await self.async_step_mold()
        # Dormant selections are preserved for deliberate later reactivation.
        for key in MOLD_FIELDS:
            if key in self._defaults:
                data[key] = self._defaults[key]
        return await self._after_mold(data)

    async def async_step_mold(self, user_input=None):
        errors = {}
        if user_input is not None:
            data = {**self._pending_room,
                    **{k: user_input[k] for k in (*MOLD_FIELDS,*_MOLD_AGE_FIELDS.values()) if k in user_input}}
            if str(data.get("mold_interval")) in ("5","15","30","60"):
                data["mold_interval"]=int(data["mold_interval"])
            errors = _age_fields(data,self._defaults,_MOLD_AGE_FIELDS) or mold_errors(data)
            if not errors:
                return await self._after_mold(data)
        return self.async_show_form(step_id="mold", data_schema=mold_schema(
            user_input if user_input is not None else self._defaults), errors=errors)

    async def _after_mold(self, data):
        if data.get("schedule_preview_enabled") is True:
            self._pending_room=data
            init={**{k:self._defaults[k] for k in (*SCHEDULE_FIELDS,"schedule_control_enabled")
                     if k in self._defaults},**data}
            if set(init["climates"])!=set(self._defaults.get("climates",())):
                init["schedule_control_enabled"]=False
            return await self.open_plan(init)
        data["schedule_control_enabled"]=False
        for key in SCHEDULE_FIELDS:
            if key in self._defaults:
                data[key]=self._defaults[key]
        return await self._after_schedule(data)

    async def async_step_schedule(self, user_input=None):
        errors={}
        defaults={**self._pending_room,**self._defaults}
        if set(self._pending_room["climates"])!=set(self._defaults.get("climates",())):
            defaults["schedule_control_enabled"]=False
        defaults["schedule_copy_weekdays"]=False
        if user_input is not None:
            try:
                if user_input.get("schedule_copy_weekdays") and any(
                    user_input.get(k) and user_input.get(k)!=user_input.get(DAY_FIELDS[0])
                    for k in DAY_FIELDS[1:5]) and not user_input.get("overwrite_days"):
                    return self.async_show_form(step_id="schedule",data_schema=schedule_schema(
                        user_input),errors={"base":"confirm_copy"})
                fields=from_form(user_input)
            except (ValueError,TypeError):
                errors={"base":"schedule_invalid"}
            else:
                data={**self._pending_room,**fields,"schedule_control_enabled":user_input.get("schedule_control_enabled") is True}
                if data["schedule_control_enabled"] and len(data["climates"])>1 and not data.get("sync_enabled"):
                    errors={"base":"schedule_sync_required"}
                elif data["schedule_control_enabled"] and validate(data,self.hass.config_entries.async_entries(DOMAIN),
                        getattr(self._rw_entry if hasattr(self,"_rw_entry") else self.config_entry,"entry_id",None)):
                    errors={"base":"schedule_invalid"}
                else:
                    return await self._after_schedule(data)
        return self.async_show_form(step_id="schedule",data_schema=schedule_schema(
            user_input if user_input is not None else defaults),errors=errors)

    async def _after_schedule(self,data):
        if data.get("calendar_preview_enabled") is True:
            self._pending_room=data
            return await self.async_step_calendar()
        for key in CALENDAR_FIELDS:
            if key in self._defaults:
                data[key]=self._defaults[key]
        return self._finish_room(data)

    async def async_step_calendar(self,user_input=None):
        errors={}
        if user_input is not None:
            try:
                fields=calendar_normalize(user_input)
            except (ValueError,TypeError) as err:
                key=str(err)
                errors={"base":key if key in ("calendar_invalid","calendar_rules_invalid") else "calendar_invalid"}
            else:
                entry=getattr(self,"_rw_entry",None) if hasattr(self,"_rw_entry") else self.config_entry
                if not all(is_local(self.hass,e) for e in fields["calendar_entities"]):
                    errors={"calendar_entities":"calendar_local_required"}
                elif scope_conflict(fields,self.hass.config_entries.async_entries(DOMAIN),entry.entry_id if entry else None):
                    errors={"calendar_entities":"calendar_scope_conflict"}
                else:
                    return self._finish_room({**self._pending_room,**fields})
        return self.async_show_form(step_id="calendar",data_schema=calendar_schema(
            user_input if user_input is not None else self._defaults),errors=errors)

    def _room_mold_errors(self, data):
        if data.get("mold_enabled") is True and self._mode not in ("external", "auto_external"):
            return {"mold_enabled": "mold_external_required"}
        return {}


class RaumwaermeConfigFlow(_MoldFlow, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return RaumwaermeOptionsFlow()

    async def async_step_user(self, user_input=None):
        self._rw_entry = None
        self._defaults = {}
        if user_input is not None and user_input.get("temperature_source") in MODES:
            self._mode = user_input["temperature_source"]
            return await self.async_step_room()
        return self.async_show_form(step_id="user", data_schema=source_schema("external"))

    async def async_step_reconfigure(self, user_input=None):
        self._rw_entry = self._get_reconfigure_entry()
        self._defaults = deepcopy(room_config(self._rw_entry))
        if user_input is not None and user_input.get("temperature_source") in MODES:
            self._mode = user_input["temperature_source"]
            return await self.async_step_room()
        return self.async_show_form(step_id="reconfigure",
                                    data_schema=source_schema(self._defaults.get("temperature_source","external")))

    async def async_step_room(self, user_input=None):
        errors = {}
        if user_input is not None:
            data = {**user_input, "temperature_source": self._mode,
                    "mold_enabled": user_input.get("mold_enabled", self._defaults.get("mold_enabled", False)),
                    "schedule_preview_enabled": user_input.get("schedule_preview_enabled", self._defaults.get("schedule_preview_enabled",False)),
                    "calendar_preview_enabled": user_input.get("calendar_preview_enabled", self._defaults.get("calendar_preview_enabled",False))}
            if self._mode == "thermostats":
                data.pop("indoor", None)
            entry = self._rw_entry
            errors = _age_fields(data,self._defaults,_ROOM_AGE_FIELDS) or validate(data, self._async_current_entries(), entry.entry_id if entry else None)
            errors = errors or self._room_mold_errors(data)
            if not errors:
                return await self._after_room(data)
        return self.async_show_form(step_id="room",data_schema=schema(
            user_input if user_input is not None else self._defaults,self._mode),errors=errors)


    def _finish_room(self, data):
        entry = self._rw_entry
        if entry is None:
            return self.async_create_entry(title=data["name"], data=data)
        # Final guard also covers the legacy schedule/calendar routes, and
        # any change after the planner's earlier review.
        if room_config(entry) != self._defaults:
            return self.async_abort(reason="plan_changed")
        self.hass.config_entries.async_update_entry(entry, options={})
        return self.async_update_reload_and_abort(entry,data=data,title=data["name"],
                                                  reason="reconfigure_successful")


class RaumwaermeOptionsFlow(_MoldFlow, config_entries.OptionsFlowWithReload):
    """Same optional pages as creation; keep the existing entry and unique ID."""
    async def async_step_init(self, user_input=None):
        self._defaults = deepcopy(room_config(self.config_entry))
        if user_input and user_input.get("coldpoint_only") is True:
            return await self.async_step_coldpoint()
        if user_input is not None and user_input.get("planner_only") is True:
            return await self.open_plan(self._defaults,quick=True)
        if user_input is not None and user_input.get("calendar_only") is True:
            return await self.async_step_calendar_setup()
        if user_input is not None and user_input.get("temperature_source") in MODES:
            self._mode = user_input["temperature_source"]
            return await self.async_step_room()
        return self.async_show_form(step_id="init",
                                    data_schema=source_schema(self._defaults.get("temperature_source","external"),options=True))

    async def async_step_calendar_setup(self,user_input=None):
        if user_input is not None:
            data={**self._defaults,"calendar_preview_enabled":user_input.get("calendar_preview_enabled") is True}
            return await self._after_schedule(data)
        return self.async_show_form(step_id="calendar_setup",data_schema=vol.Schema({
            vol.Optional("calendar_preview_enabled",default=self._defaults.get("calendar_preview_enabled") is True):
                selector.BooleanSelector()}))

    async def async_step_room(self, user_input=None):
        errors = {}
        if user_input is not None:
            data = {**user_input, "temperature_source": self._mode,
                    "mold_enabled": user_input.get("mold_enabled", self._defaults.get("mold_enabled", False)),
                    "schedule_preview_enabled": user_input.get("schedule_preview_enabled", self._defaults.get("schedule_preview_enabled",False)),
                    "calendar_preview_enabled": user_input.get("calendar_preview_enabled", self._defaults.get("calendar_preview_enabled",False))}
            if self._mode == "thermostats":
                data.pop("indoor", None)
            errors = _age_fields(data,self._defaults,_ROOM_AGE_FIELDS) or validate(data, self.hass.config_entries.async_entries(DOMAIN), self.config_entry.entry_id)
            errors = errors or self._room_mold_errors(data)
            if not errors:
                return await self._after_room(data)
        return self.async_show_form(step_id="room",data_schema=schema(
            user_input if user_input is not None else self._defaults,self._mode),errors=errors)

    def _finish_room(self, data):
        # The card may have saved plan slots since this options draft began.
        # Compare before returning the final result; never overwrite a newer room.
        if room_config(self.config_entry) != self._defaults:
            return self.async_abort(reason="plan_changed")
        return self.async_create_entry(title="", data={"room": data})

    async def async_step_coldpoint(self,user_input=None):
        from .coldpoint_flow import snapshot,label,change
        from time import time
        rows=self._defaults.get("mold_points",[])
        if user_input is not None:
            action=user_input["point_action"]
            if action=="cancel":
                return self.async_abort(reason="point_cancelled")
            self._point_index=None if action=="add" else int(action)
            if self._point_index is None:
                self._conditions=snapshot(self.hass,self._defaults)
                self._point_name=""
            else:
                row=rows[self._point_index]
                self._conditions=dict(row["reading"])
                self._point_name=row["name"]
            if self._conditions:
                return await self.async_step_point_value()
        choices=[dict(value="add",label="+ Messwert hinzufügen")]
        choices.extend(dict(value=str(i),label=label(row)) for i,row in enumerate(rows))
        choices.append(dict(value="cancel",label="Abbrechen"))
        return self.async_show_form(step_id="coldpoint",data_schema=vol.Schema({
            vol.Required("point_action"):selector.SelectSelector(selector.SelectSelectorConfig(
                options=choices,mode="dropdown"))}),errors={"base":"point_missing"} if user_input else {})

    async def async_step_point_value(self,user_input=None):
        from .coldpoint_flow import change
        from time import time
        from datetime import datetime
        from zoneinfo import ZoneInfo
        d=self._conditions
        fresh=self._point_index is None
        errors={}
        if user_input is not None:
            if user_input.get("cancel_point"):
                return self.async_abort(reason="point_cancelled")
            if fresh and not 0<=time()/60-d["minute"]<=5:
                return self.async_abort(reason="point_expired")
            try:
                rows=change(self._defaults.get("mold_points",[]),self._point_index,
                    user_input["point_name"],dict(d,wall=user_input["point_wall"]),
                    user_input.get("point_confirm") is True,
                    not fresh and user_input.get("point_delete") is True)
            except (ValueError,TypeError):
                errors["base"]="point_invalid"
            else:
                return self._finish_room(dict(self._defaults,mold_points=rows))
        prior=user_input or {}
        fields={
            vol.Required("point_name",default=prior.get("point_name",self._point_name)):selector.TextSelector(),
            (vol.Required("point_wall",default=prior.get("point_wall",d.get("wall"))) if "wall" in d or prior else vol.Required("point_wall")):
                selector.NumberSelector(selector.NumberSelectorConfig(min=-25,max=55,step=.1,mode="box",unit_of_measurement="°C")),
            vol.Optional("point_confirm",default=False):selector.BooleanSelector(),
            vol.Optional("cancel_point",default=False):selector.BooleanSelector()}
        if not fresh:
            fields[vol.Optional("point_delete",default=False)]=selector.BooleanSelector()
        stamp=datetime.fromtimestamp(d["minute"]*60,ZoneInfo("Europe/Berlin"))
        return self.async_show_form(step_id="point_value",data_schema=vol.Schema(fields),errors=errors,
            description_placeholders={"conditions":f"{stamp:%d.%m.%Y %H:%M %Z} · Innen {d['indoor']:g} °C · Außen {d['outdoor']:g} °C · {d['humidity']:g} %"})
