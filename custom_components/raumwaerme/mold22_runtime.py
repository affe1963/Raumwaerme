"""HA boundary for the tested Dev22 read-only monitor."""
from datetime import datetime
from zoneinfo import ZoneInfo
from math import ceil
from .dev22.prevention import inverse,sat,valid
from .schedule_config import SchedulePreview
from .lab22_session import Session
from .mold_runtime import MoldRuntime, mold_errors

class Mold22Runtime:
    def __init__(self, cfg, entry_id, store):
        self.cfg = cfg
        self.schedule = SchedulePreview(entry_id,cfg)
        self.legacy = MoldRuntime(cfg)
        self.session = Session(entry_id, cfg, store)
    def entity_ids(self):
        return self.legacy.entity_ids()
    async def observe(self, now, states, choice):
        if self.cfg.get("mold_enabled") is not True:
            return self.legacy.observe(now, states, choice)
        if mold_errors(self.cfg):
            return self.legacy.observe(now, states, choice)
        try:
            result = await self.session.observe(now, states, choice)
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            return dict(self.legacy._stop("data_missing", "Schimmelüberwachung: Daten oder Speicher prüfen"),
                        mold_previous_warning_unresolved=True, mold_storage_status="invalid")
        messages = {
            "warning": "Erhöhte Oberflächenfeuchte – Ursache prüfen",
            "unresolved": "Frühere Warnung noch nicht sicher entkräftet",
            "data_missing": "Messwerte fehlen oder sind veraltet",
            "monitoring": "Überwachung aktiv – kein aktueller Hinweis nach Modell",
            "disabled": "Schimmelüberwachung aus",
        }
        message = messages.get(result["mold_status"], "Schimmelüberwachung: Nachweis prüfen")
        cached = result.get("mold_cached_sources", [])
        if cached and result["mold_status"] != "data_missing":
            message += " · Ältere Sensormeldung; keine Entwarnung oder Lernwerte"
        if result.get("mold_storage_status") != "ok":
            message += " · Speicherstatus prüfen"
        elif not cached and result.get("mold_ventilation") is not None and result["mold_status"]=="warning" and result.get("mold_action") in ("warn","ventilate"):
            hour=datetime.fromtimestamp(now,ZoneInfo("Europe/Berlin")).hour
            if result["mold_action"]=="ventilate" and 7<=hour<20:
                message+=" · Wenn vor Ort, gezielt lüften"
            else:
                target=self.schedule.observe(now).get("schedule_target")
                indoor=choice.value
                wall=result.get("mold_wall_temperature")
                humidity=result.get("mold_indoor_humidity")
                if valid(target,5,30) and valid(indoor,0,45) and valid(wall,-25,55) and valid(humidity,1,100):
                    required=inverse(sat(indoor)*humidity/75)+max(0,indoor-wall)+1
                    proposal=min(24,target+3,ceil(required*2)/2)
                    if proposal>max(target,indoor):
                        result["mold_temperature_proposal"]=proposal
                        message+=f" · Vorschlag {proposal:g} °C, keine automatische Änderung"
        return dict(result,mold_enabled=True,mold_message=message)
