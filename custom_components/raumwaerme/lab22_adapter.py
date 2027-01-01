"""Read-only Dev22 lab boundary. One instance per config entry, no HA services."""
from .mold_runtime import (_available, _sensor_temperature, _sensor_humidity,
                           _humidity, MAX_WEATHER_AGE, MAX_INDOOR_AGE)
from .measurements import bounded
from .sensor_freshness import max_age, report_timestamp, PRECISION_AGE
from .dev22.runner import LabRunner
from .dev22.prevention import sat, valid


def outdoor(cfg, states, now):
    temp, rh, weather = (cfg.get(k) for k in ("outdoor","mold_outdoor_humidity","weather"))
    local = (_sensor_temperature(states.get(temp),now,-60,60,max_age(cfg,"outdoor")),
             _sensor_humidity(states.get(rh),now,max_age(cfg,"mold_outdoor_humidity")))
    remote = (None,None)
    w = states.get(weather)
    if isinstance(weather,str) and weather.startswith("weather.") and _available(w,now,MAX_WEATHER_AGE):
        a = w.attributes
        remote = (bounded(a.get("temperature"),a.get("temperature_unit"),-60,60),
                  _humidity(a.get("humidity")))
    room_roles={cfg.get("indoor"),cfg.get("mold_indoor_humidity"),cfg.get("mold_wall_sensor")}
    if temp and rh and temp!=rh and not ({temp,rh} & room_roles) and None not in local:
        source,ids,pair="local",[temp,rh],local
    elif None not in remote:
        source,ids,pair="weather",[weather],remote
    else:
        source,ids,pair="missing",[],(None,None)
    return pair,dict(mold_outdoor_sources=ids,mold_outdoor_mode=source,
        mold_outdoor_label={"local":"Lokaler Außensensor aktiv",
                            "weather":"Ersatzbetrieb über Wetterdienst",
                            "missing":"Keine gültigen Außenmesswerte"}[source],
        mold_local_pair=local,mold_weather_pair=remote)


class LabAdapter:
    def __init__(self,cfg,saved=None):
        self.cfg=dict(cfg)
        if not isinstance(self.cfg.get("weather"),str):
            self.cfg.pop("weather",None)
        if "mold_points" in cfg:
            saved=dict(saved or {},points=cfg["mold_points"])
        self.runner=LabRunner(cfg.get("mold_interval",15),saved)
        self.required_expiry=None

    def export(self):
        return self.runner.export()

    def observe(self,now,states,choice):
        c=self.cfg
        if c.get("mold_enabled") is not True:
            self.runner.break_evidence()
            return dict(mold_status="disabled",mold_temperature_proposal=None)
        (ot,oh),attrs=outdoor(c,states,now)
        ti,hi=c.get("indoor"),c.get("mold_indoor_humidity")
        ok=(bool(ti and hi and ti!=hi) and choice.source=="external"
            and choice.quality=="external" and choice.members==(ti,))
        inside=_sensor_temperature(states.get(ti),now,0,45,max_age(c,"indoor")) if ok else None
        h=states.get(hi)
        humidity=_sensor_humidity(h,now,max_age(c,"mold_indoor_humidity"))
        stamp=report_timestamp(h) if humidity is not None else None
        wall_id=c.get("mold_wall_sensor")
        wall=_sensor_temperature(states.get(wall_id),now,-25,55,max_age(c,"mold_wall_sensor")) if wall_id else None
        offset=c.get("mold_wall_offset")
        usable=bool(ok and inside is not None and humidity is not None)
        if wall_id:
            usable=usable and wall is not None and wall_id not in (ti,hi,c.get("outdoor"),c.get("mold_outdoor_humidity"))
            offset=None
        if not valid(offset,0,15):
            offset=None
        # Re-evaluate the exact expiry of valid sources even at 60-min idle
        # setting. Inclusive age limit, then a 1-s expiry callback.
        def expiry(eid,limit):
            st=states.get(eid)
            if not _available(st,now,limit): return None
            stamp=report_timestamp(st)
            return stamp+limit+1 if stamp is not None else None
        roles=[(r,c.get(r),max_age(c,r)) for r in ("indoor","mold_indoor_humidity","mold_wall_sensor","outdoor","mold_outdoor_humidity") if c.get(r)]
        if c.get("weather"): roles.append(("weather",c.get("weather"),MAX_WEATHER_AGE))
        limits={eid:limit for _,eid,limit in roles}
        req_ids=[eid for eid in (ti,hi,wall_id) if eid]
        required=[expiry(eid,limits[eid]) for eid in req_ids]
        cached=[eid for eid in req_ids if _available(states.get(eid),now,limits[eid])
                and not _available(states.get(eid),now,min(PRECISION_AGE,limits[eid]))]
        precise=usable and not cached
        # Never clear a warning with old cached values. Recheck the stricter
        # evidence deadline independently of the sensor monitoring limit.
        precise_expiry=[expiry(eid,min(PRECISION_AGE,limits[eid])) for eid in req_ids]
        expiry_set=[x for x in required if x is not None]
        if self.required_expiry is not None and now>self.required_expiry+60:
            self.runner.break_evidence()
        self.required_expiry=min(expiry_set,default=None) if usable else None
        r=self.runner.sample(now/60,inside,humidity,ot,oh,fresh=usable,
            direct={"Wandfühler":wall} if wall_id else {},offset=offset,
            learning=precise and c.get("mold_learning",True) is True,
            allow_clear=bool(precise), report=stamp/60 if stamp is not None else None,wait=c.get("mold_wait",30))
        risk=self.runner.monitor.active or r.get("action")=="observe"
        pending=r["previous_warning_unresolved"]
        status=("data_missing" if r["action"]=="data_missing" else
                "warning" if risk else "unresolved" if pending else "monitoring")
        ventilation=None
        outside_precise=all(_available(states.get(eid),now,(limits[eid] if eid == c.get("weather") else min(PRECISION_AGE,limits[eid])))
                            for eid in attrs["mold_outdoor_sources"])
        if ot is not None and status!="data_missing" and precise and outside_precise:
            ventilation="outside_drier" if sat(ot)*oh/100<sat(inside)*humidity/100-.5 else "not_drier"
        action=r["action"]
        if status != "data_missing" and (cached or not outside_precise) and action=="ventilate":
            action="warn" if risk else "monitor"
        point=r.get("point",(None,None,None))
        # Source ages also matter for the two displayed pairs, even if not active.
        all_expiry=expiry_set+precise_expiry+[expiry(eid,limit) for _,eid,limit in roles]
        next_check=min([r["next_check"]*60]+[x for x in all_expiry if x is not None and x>now])
        missing=[]
        for eid,value in ((ti,inside),(hi,humidity),(wall_id,wall)):
            if eid and value is None: missing.append(eid)
        source_ages={}
        for eid in (ti,hi,wall_id,c.get("outdoor"),c.get("mold_outdoor_humidity"),c.get("weather")):
            if not isinstance(eid,str): continue
            st=states.get(eid)
            try:
                stamp=report_timestamp(st)
                age=now-stamp
                source_ages[eid]=round(age,1) if valid(age,0,1e12) else None
            except (AttributeError,TypeError,ValueError,OverflowError):
                source_ages[eid]=None
        evidence=("missing" if status=="data_missing" else "unresolved" if pending else
                  "warning" if risk else "cached" if cached else "pending_duration" if r.get("wall_rh",0)>=70 else "observing")
        return dict(attrs,mold_status=status,mold_missing_sources=missing,
            mold_source_ages_seconds=source_ages,mold_source_max_ages_seconds=limits,
            mold_cached_sources=cached,mold_evidence_status=evidence,mold_previous_warning_unresolved=pending,
            mold_action=action,mold_wall_temperature=point[0],mold_point=point[1],
            mold_wall_quality=point[2],mold_wall_rh=r.get("wall_rh"),mold_dew_point=r.get("dew"),
            mold_indoor_humidity=humidity,mold_outdoor_humidity=oh,
            mold_temperature_proposal=None,mold_ventilation=ventilation,
            mold_next_check_utc_seconds=next_check,mold_trend=r.get("trend",{}))
