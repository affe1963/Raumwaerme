"""Plan data only. Room sensors, devices and permissions never enter a slot."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from .schedule_config import DAY_FIELDS, normalize

DAYS = ("Montag","Dienstag","Mittwoch","Donnerstag","Freitag","Samstag","Sonntag")
PROFILES = ("Morgens am Arbeitstag","Morgens am freien Tag",
            "Abends vor Arbeitstag","Abends vor freiem Tag")
EXTRA = ("plan_name","plan_mode","plan_input","work_days","work_profiles")
PERSIST = (*EXTRA, "plan_slots","plan_visit","heater_kinds","trial_band")
UTC = timezone.utc

def title(name):
    name = str(name).strip()
    if not name or len(name)>48 or any(not c.isprintable() for c in name):
        raise ValueError("Name")
    return name

def snapshot(cfg):
    raw = {"schedule_comfort":cfg.get("comfort",21),"schedule_setback":17,**cfg}
    result = normalize(raw)[0]
    for key in EXTRA:
        if key in cfg:
            result[key] = deepcopy(cfg[key])
    result.setdefault("plan_name","Wochenplan")
    result.setdefault("plan_mode","week")
    result.setdefault("plan_input","text")
    return result

def workweek(days, profiles):
    if len(profiles)!=4 or not set(days)<=set(range(7)):
        raise ValueError("Wochentage")
    for value in profiles:
        normalize({"schedule_comfort":21,"schedule_setback":17,"schedule_mon":value})
    return {key:", ".join(filter(None, (profiles[0 if i in days else 1],
            profiles[2 if (i+1)%7 in days else 3]))) for i,key in enumerate(DAY_FIELDS)}

def compile_week(cfg):
    cfg.setdefault("schedule_comfort",21)
    cfg.setdefault("schedule_setback",17)
    if cfg.get("plan_mode")=="work":
        cfg.update(workweek(cfg["work_days"],cfg["work_profiles"]))
    cfg.update(normalize(cfg)[0])

def slots(cfg):
    return deepcopy(cfg.get("plan_slots",[None]*5))

def manage(cfg,index,action,name,now,confirmed=False):
    book=slots(cfg)
    if index not in range(5) or (book[index] and not confirmed):
        raise ValueError("Bestätigung")
    if action=="store":
        compile_week(cfg)
        book[index]={"plan":{**snapshot(cfg),"plan_name":title(name)},"saved":now.isoformat()}
    elif not book[index]:
        raise ValueError("Leer")
    elif action=="rename":
        book[index]["plan"]["plan_name"]=title(name)
    elif action=="delete":
        book[index]=None
    else:
        raise ValueError("Aktion")
    cfg["plan_slots"]=book

def end_time(now,days,until):
    # Reject ambiguous and nonexistent local clock times instead of guessing.
    from .weekly_schedule import BERLIN
    if bool(days)==bool(until):
        raise ValueError("Dauer")
    local=now.astimezone(BERLIN).replace(tzinfo=None,second=0,microsecond=0)
    if days:
        if int(days)!=float(days) or not 1<=int(days)<=366:
            raise ValueError("Tage")
        wall=local+timedelta(days=int(days))
    else:
        wall=datetime.strptime(until.strip(),"%d.%m.%Y %H:%M")
    def utc(fold):
        return wall.replace(tzinfo=BERLIN,fold=fold).astimezone(UTC)
    if utc(0)!=utc(1) or utc(0)<=now+timedelta(minutes=3):
        raise ValueError("Zeit")
    return utc(0).timestamp()

def visit(cfg,now):
    v=cfg.get("plan_visit")
    return v if v and v["end"]>now.timestamp() else None

def load(cfg,index,now,end=None):
    if visit(cfg,now):
        raise ValueError("Ausnahme läuft")
    book=slots(cfg)
    if index not in range(5) or not book[index]:
        raise ValueError("Leer")
    chosen=snapshot(book[index]["plan"])
    cfg.pop("plan_visit",None)
    if end is None:
        for key in EXTRA:
            cfg.pop(key,None)
        cfg.update(chosen)
    else:
        compile_week(cfg)
        cfg["plan_visit"]={"plan":chosen,"start":int(now.timestamp())+120,"end":end}

def trial(previous,reading,target,band):
    """Observation only. Return an indication, never a setpoint."""
    if reading is None or target is None:
        return None
    if reading>=target:
        return False
    if reading<=round(target-band,3):
        return True
    return previous
