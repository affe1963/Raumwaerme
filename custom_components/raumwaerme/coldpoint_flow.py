"""One room's measured references, committed through the existing options flow."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from .dev22.coldspots import Reading, Book
from .lab22_adapter import outdoor
from .mold_runtime import _sensor_humidity, _sensor_temperature

def snapshot(hass, cfg):
    now=datetime.now(timezone.utc).timestamp()
    keys=("indoor","mold_indoor_humidity","outdoor","mold_outdoor_humidity","weather")
    states={cfg[k]:hass.states.get(cfg[k]) for k in keys if cfg.get(k)}
    t=_sensor_temperature(states.get(cfg.get("indoor")),now,0,45)
    h=_sensor_humidity(states.get(cfg.get("mold_indoor_humidity")),now)
    pair,meta=outdoor(cfg,states,now)
    if None in (t,h,pair[0]):
        return None
    return dict(minute=now/60,indoor=t,humidity=h,outdoor=pair[0])

def label(row):
    d=row['reading']
    when=datetime.fromtimestamp(d['minute']*60,ZoneInfo('Europe/Berlin'))
    return f"{row['name']} · {when:%d.%m.%Y %H:%M %Z} · {d['wall']:g} °C"

def change(rows,index,name,values,confirm=False,delete=False):
    book=Book(rows)
    if index is not None:
        old=rows[index]
        book.delete(old['name'],old['reading']['minute'])
    if not delete:
        if not name.strip() or len(name)>48 or (name.strip(),values['minute']) in book.rows:
            raise ValueError('name')
        book.put(name,Reading(**values),confirmed=confirm)
    return book.export()
