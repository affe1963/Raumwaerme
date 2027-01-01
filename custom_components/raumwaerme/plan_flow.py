"""Tablet editor. All actions edit a private draft until explicit final save."""
from copy import deepcopy
from datetime import datetime, timezone
import voluptuous as vol
from homeassistant.helpers import selector as sel
from .plan_book import (DAYS, PROFILES, compile_week, end_time, title,
                        manage, slots, load, visit)
from .schedule_config import DAY_FIELDS
from .weekly_schedule import BERLIN
from .room_config import validate
from .const import DOMAIN

def now():
    return datetime.now(timezone.utc)

def fmt(ts):
    return datetime.fromtimestamp(ts,BERLIN).strftime("%d.%m.%Y %H:%M")

def pick(options,multi=False):
    return sel.SelectSelector(sel.SelectSelectorConfig(
        options=[{"value":str(k),"label":str(v)} for k,v in options],
        multiple=multi,mode="dropdown"))

def numbered(names,multi=False):
    return pick(enumerate(names),multi)

def temps():
    return pick((str(i/2),str(i/2).replace(".",",")+" °C") for i in range(10,61))

def textval(key,value):
    return vol.Optional(key,description={"suggested_value":value}) if value else vol.Optional(key)

def req(key,value):
    return vol.Required(key,default=value)

def render(cfg):
    lines=[]
    for i,k in enumerate(DAY_FIELDS):
        lines.append(f"**{DAYS[i]}** · {cfg.get(k) or 'Absenkung'}")
    return "  \n".join(lines)

def summary(cfg):
    v=visit(cfg,now())
    head=f"{cfg['plan_name']} · {cfg['schedule_comfort']:g} / {cfg['schedule_setback']:g} °C"
    if v:
        mins=max(0,int((v["end"]-now().timestamp())/60))
        head=(f"Befristet · {v['plan']['plan_name']} · {fmt(v['start'])} bis {fmt(v['end'])} "
              f"· noch {mins//1440} Tage {(mins%1440)//60} h {mins%60} min\n\n"
              +render(v["plan"])+"\n\nAutomatische Rückkehr zu "+head)
    if cfg.get("plan_mode")=="work":
        selected=", ".join(DAYS[i] for i in cfg["work_days"]) or "keine"
        head+="\n\nArbeitstage · "+selected
    return head+"\n\n"+render(cfg)

class Planner:
    def _form(self,step,fields,note="",bad=False):
        return self.async_show_form(step_id=step,data_schema=vol.Schema(fields),
            description_placeholders={"info":note or " "},errors={"base":"plan_invalid"} if bad else {})

    async def open_plan(self,room,quick=False):
        self._original=deepcopy(self._defaults)
        self._quick=quick
        self._week_review=False
        self._new_visit=self._returning=False
        b=self._book=deepcopy(room)
        if not visit(b,now()):
            b.pop("plan_visit",None)
        b.setdefault("plan_name","Wochenplan")
        b.setdefault("plan_mode","week")
        b.setdefault("plan_input","text" if self._defaults else "menu")
        b.setdefault("schedule_comfort",b.get("comfort",21))
        b.setdefault("schedule_setback",17)
        b.setdefault("work_days",[0,1,2,3,4])
        b.setdefault("work_profiles",["","","",""])
        # Isolate all unconfirmed draft edits from a library-only save.
        self._week_base=deepcopy(b)
        self._week_input=None
        if b["plan_mode"] in ("week","work") and not visit(b,now()):
            return await self.async_step_weekedit()
        return await self.async_step_planner()

    async def async_step_weekedit(self,user_input=None):
        """One shared draft. Existing review and write safeguards remain in charge."""
        b=self._book
        if visit(b,now()) or b.get("plan_mode") not in ("week","work"):
            return await self.async_step_planner()
        error=False
        u=user_input
        if u and u.get("rw_h03_next")=="back":
            self._book=deepcopy(self._week_base)
            self._week_review=False
            self._week_input=None
            return self._week_form()
        if u is not None:
            try:
                draft=deepcopy(b)
                draft.update(plan_name=title(u["name"]),schedule_comfort=float(u["comfort"]),
                             schedule_setback=float(u["setback"]))
                mode=u.get("rw_mode","week")
                if mode not in ("week","work"):
                    raise ValueError("Planart")
                draft["plan_mode"]=mode
                if mode=="work":
                    selected=u.get("rw_days",[])
                    if not isinstance(selected,list) or not set(selected)<=set("0123456"):
                        raise ValueError("Arbeitstage")
                    draft["work_days"]=sorted({int(x) for x in selected})
                    draft["work_profiles"]=[u.get(f"rw_p{i}","").strip() for i in range(4)]
                else:
                    for key in DAY_FIELDS:
                        draft[key]=u.get(key,"").strip()
                compile_week(draft)
                action=u.get("rw_h03_next",u.get("next","review"))
                if action=="new":
                    book=slots(self._week_base)
                    if slots(b)!=book:
                        return self._week_form(u,True,"Bitte zuerst die Planverwaltung abschließen.")
                    names=[self._week_base["plan_name"]]+[v["plan"]["plan_name"] for v in book if v]
                    if draft["plan_name"].casefold() in {n.strip().casefold() for n in names}:
                        return self._week_form(u,True,"Bitte einen anderen Plannamen wählen.")
                    if None not in book:
                        return self._week_form(u,True,"Alle Pläne belegt. Bitte zuerst die Planverwaltung öffnen.")
                    self._pending_input=deepcopy(u)
                    self._pending_week=draft
                    return await self.async_step_weekstore()
                if action not in ("review","advanced"):
                    raise ValueError("Aktion")
                self._book=draft
                self._week_review=action=="review"
                # Raw alternate-mode fields have no place in a compiled plan.
                # Retain them only for the lifetime of this private flow.
                self._week_input=deepcopy(u) if self._week_review else None
                if action=="advanced":
                    return await self.async_step_planner()
                return await self.async_step_review()
            except (KeyError,ValueError,TypeError):
                error=True
        return self._week_form(u,error)

    async def async_step_weekstore(self,user_input=None):
        """Saving a library plan leaves all current control settings alone."""
        draft=deepcopy(self._pending_week)
        if user_input is None:
            return self._form("weekstore",{req("confirm",False):sel.BooleanSelector()},summary(draft))
        if not user_input.get("confirm"):
            return self._week_form(self._pending_input)
        from .room_config import room_config
        entry=self._rw_entry if hasattr(self,"_rw_entry") else self.config_entry
        if entry is not None and room_config(entry)!=self._original:
            return self.async_abort(reason="plan_changed")
        draft["plan_slots"]=slots(self._week_base)
        manage(draft,slots(self._week_base).index(None),"store",draft["plan_name"],now())
        result=deepcopy(self._original if self._quick else self._week_base)
        if not self._quick:
            compile_week(result)
            if ((result.get("schedule_control_enabled") and len(result["climates"])>1
                 and not result.get("sync_enabled")) or validate(result,
                    self.hass.config_entries.async_entries(DOMAIN),entry.entry_id if entry else None)):
                return self._form("weekstore",{req("confirm",False):sel.BooleanSelector()},
                                  summary(draft),True)
        result["plan_slots"]=slots(draft)
        if self._quick:
            return self._finish_room(result)
        return await self._after_schedule(result)

    def _week_form(self,u=None,error=False,info=""):
        values=u if u is not None else self._book
        fields={req("name",values.get("name" if u is not None else "plan_name","")):sel.TextSelector(),
                req("comfort",str(float(values["comfort" if u is not None else "schedule_comfort"]))):temps(),
                req("setback",str(float(values["setback" if u is not None else "schedule_setback"]))):temps()}
        fields[req("rw_mode",values.get("rw_mode",self._book["plan_mode"]))]=pick([
            ("week","Einzelne Wochentage"),("work","Arbeitswoche aus vier Profilen")])
        selected=values.get("rw_days",[]) if u is not None else list(map(str,values["work_days"]))
        fields[vol.Optional("rw_days",description={"suggested_value":selected})]=numbered(DAYS,True)
        for i in range(4):
            k=f"rw_p{i}"
            val=values.get(k,"") if u is not None else values["work_profiles"][i]
            fields[textval(k,val)]=sel.TextSelector()
        for key in DAY_FIELDS:
            fields[textval(key,values.get(key,""))]=sel.TextSelector()
        fields[req("rw_h03_next",values.get("rw_h03_next","review"))]=pick([
            ("review","Wochenvorschau und speichern"),
            ("new","Neuen Plan ohne Aktivierung ablegen"),
            ("advanced","Weitere Optionen und Planverwaltung"),
            ("back","Zurück zum Grundplan (Entwurf verwerfen)")])
        return self._form("weekedit",fields,info or ("Entwurf · Eingaben prüfen." if error else ""),error)


    async def async_step_planner(self,user_input=None):
        b=self._book
        running=visit(b,now())
        actions=[("review","Wochenvorschau und speichern"),("slots","Fünf Speicherplätze")]
        if running:
            actions+=[("extend","Rückkehr verschieben"),("return","Zum vorherigen Plan zurückkehren")]
        else:
            actions+=[("settings","Name, Temperaturen und Eingabeart"),
                      ("week","Individuelle Woche bearbeiten"),("work","Arbeitswoche einrichten")]
            if b["plan_mode"]=="week":
                actions.append(("copy","Tag auf andere Tage kopieren"))
        actions.append(("kind","Heizungsart je Gerät"))
        bad=False
        if user_input is not None:
            action=user_input["action"]
            try:
                if action not in dict(actions):
                    raise ValueError()
                if action=="review":
                    compile_week(b)
                if action=="week":
                    if b["plan_mode"]=="work":
                        compile_week(b)
                    b["plan_mode"]="week"
                    return await self.async_step_day()
                if action=="return":
                    return await self.async_step_finish_visit()
                if action=="kind":
                    self._device=0
                return await getattr(self,"async_step_"+action)()
            except (ValueError,TypeError):
                bad=True
        mode="Arbeitswoche" if b["plan_mode"]=="work" else "Individuelle Woche"
        method="Auswahlmenüs" if b["plan_input"]=="menu" else "Text"
        return self._form("planner",{req("action","review"):pick(actions)},
                          f"{mode} · {method}\n\n"+summary(b),bad)

    async def async_step_settings(self,user_input=None):
        b=self._book
        u=user_input
        if u is not None:
            try:
                c,s=float(u["comfort"]),float(u["setback"])
                if s>c:
                    raise ValueError()
                b.update(plan_name=title(u["name"]),schedule_comfort=c,schedule_setback=s,
                         plan_input=u["input"],trial_band=int(u["band"])/10)
                return await self.async_step_planner()
            except (ValueError,TypeError):
                pass
        return self._form("settings",{req("name",b["plan_name"]):sel.TextSelector(),
            req("comfort",str(float(b["schedule_comfort"]))):temps(),
            req("setback",str(float(b["schedule_setback"]))):temps(),
            req("input",b["plan_input"]):pick([("menu","Auswahlmenüs"),("text","Text")]),
            req("band",str(round(b.get("trial_band",.3)*10))):pick(
                (i,f"{i/10:.1f} °C".replace(".",",")) for i in range(11))},
            "Die Toleranz wird nur in der Analyse erprobt. Sie sendet keine Stellbefehle.",u is not None)

    async def async_step_kind(self,user_input=None):
        b=self._book
        eid=b["climates"][self._device]
        kinds=b.setdefault("heater_kinds",{})
        if user_input is not None:
            kinds[eid]=user_input["kind"]
            self._device+=1
            if self._device==len(b["climates"]):
                return await self.async_step_planner()
            return await self.async_step_kind()
        return self._form("kind",{req("kind",kinds.get(eid,"radiator")):pick([
            ("radiator","Heizkörper"),("floor","Fußbodenheizung"),("wall","Wandheizung"),
            ("fan","Gebläsekonvektor"),("other","Sonstige")])},eid+" · Nur Zuordnung, keine Änderung der Regelung.")

    async def async_step_work(self,user_input=None):
        b=self._book
        if user_input is not None:
            b.update(work_days=[int(x) for x in user_input["days"]],plan_mode="work")
            return await self.async_step_day()
        return self._form("work",{req("days",list(map(str,b["work_days"]))):numbered(DAYS,True)},
            "Morgens zählt der aktuelle Tag, abends der Folgetag. Die erzeugte Woche ersetzt beim Speichern die bisherigen Tageszeiten.")

    def _rows(self):
        b=self._book
        if b["plan_mode"]=="work":
            return PROFILES,b["work_profiles"]
        return DAYS,[b.get(k,"") for k in DAY_FIELDS]

    def _write(self,value):
        b=self._book
        if b["plan_mode"]=="work":
            b["work_profiles"][self._row]=value
        else:
            b[DAY_FIELDS[self._row]]=value

    async def async_step_day(self,user_input=None):
        names,rows=self._rows()
        b=self._book
        if user_input is not None:
            if user_input["row"]=="back":
                try:
                    compile_week(b)
                    return await self.async_step_planner()
                except ValueError:
                    return self._form("day",{req("row","0"):numbered(names)},
                                      "Zeiten prüfen, auch über Mitternacht.",True)
            self._row=int(user_input["row"])
            if b["plan_input"]=="text":
                return await self.async_step_literal()
            return await self.async_step_intervals()
        return self._form("day",{req("row","0"):pick([*enumerate(names),("back","Fertig – Wochenvorschau")])},
            "  \n".join(f"{n} · {r or 'leer'}" for n,r in zip(names,rows)))

    async def async_step_literal(self,user_input=None):
        names,rows=self._rows()
        if user_input is not None:
            val=user_input.get("times","").strip()
            if not val and rows[self._row]:
                self._new=""
                return await self.async_step_clear()
            try:
                from .schedule_config import normalize
                self._write(normalize({"schedule_comfort":21,"schedule_setback":17,"schedule_mon":val})[0]["schedule_mon"])
                return await self.async_step_day()
            except ValueError:
                pass
        return self._form("literal",{textval("times",rows[self._row]):sel.TextSelector()},
                          names[self._row]+" · z. B. 06:07-08:00, 16:00-22:00",user_input is not None)

    async def async_step_intervals(self,user_input=None):
        names,rows=self._rows()
        self._parts=[x.strip() for x in rows[self._row].split(",") if x.strip()]
        options=[("back","Zurück zur Auswahl")]
        if len(self._parts)<12:
            options.insert(0,("add","Weitere Heizzeit hinzufügen"))
        for i,v in enumerate(self._parts):
            options.extend([(f"e{i}",v+" bearbeiten"),(f"d{i}",v+" löschen")])
        if self._parts:
            options.append(("clear","Alle Heizzeiten hier löschen"))
        if user_input is not None:
            a=user_input["action"]
            if a=="back":
                return await self.async_step_day()
            if a=="clear" or a.startswith("d"):
                self._new="" if a=="clear" else ", ".join(v for i,v in enumerate(self._parts) if i!=int(a[1:]))
                return await self.async_step_clear()
            self._idx=len(self._parts) if a=="add" else int(a[1:])
            return await self.async_step_window()
        return self._form("intervals",{req("action",options[0][0]):pick(options)},
            names[self._row]+" · "+(rows[self._row] or "leer"))

    async def async_step_clear(self,user_input=None):
        if user_input is not None:
            if user_input.get("confirm"):
                self._write(self._new)
            return await self.async_step_day()
        n,r=self._rows()
        return self._form("clear",{req("confirm",False):sel.BooleanSelector()},
            n[self._row]+" · "+r[self._row]+" → "+(self._new or "leer"))

    async def async_step_window(self,user_input=None):
        v=self._parts[self._idx] if self._idx<len(self._parts) else "06:00-08:00"
        keys=("fh","fm","th","tm")
        if user_input is not None:
            t="{}:{}-{}:{}".format(*(user_input[k] for k in keys))
            from .weekly_schedule import HeatingWindow
            try:
                HeatingWindow(0,*t.split("-"))
                parts=self._parts.copy()
                parts[self._idx:self._idx+1]=[t]
                self._write(", ".join(parts))
                return await self.async_step_day()
            except ValueError:
                pass
        fields={}
        for i,(k,x) in enumerate(zip(keys,v.replace("-",":").split(":"))):
            values={f"{j:02d}" for j in (range(24) if i%2==0 else range(0,60,15))}
            values.add(x)
            fields[req(k,x)]=pick((s,s) for s in sorted(values))
        return self._form("window",fields,self._rows()[0][self._row],user_input is not None)

    async def async_step_copy(self,user_input=None):
        if user_input is not None:
            src=int(user_input["src"])
            targets=sorted({int(x) for x in user_input["dest"]}-{src})
            if targets:
                self._copy=(src,targets)
                return await self.async_step_replace()
        return self._form("copy",{req("src","0"):numbered(DAYS),req("dest",[]):numbered(DAYS,True)},
                          "Einmalige Kopie. Die Tage bleiben unabhängig.",user_input is not None)

    async def async_step_replace(self,user_input=None):
        src,targets=self._copy
        value=self._book.get(DAY_FIELDS[src],"")
        if user_input is not None:
            if user_input.get("confirm"):
                for i in targets:
                    self._book[DAY_FIELDS[i]]=value
            return await self.async_step_planner()
        note=DAYS[src]+" · "+(value or "leer")+" → "+", ".join(DAYS[i] for i in targets)
        return self._form("replace",{req("confirm",False):sel.BooleanSelector()},note)

    async def async_step_slots(self,user_input=None):
        b=self._book
        book=slots(b)
        if user_input is not None:
            self._slot=int(user_input["slot"])
            return await self.async_step_slot()
        labels=[f"{i+1} · "+(f"{v['plan']['plan_name']} · {datetime.fromisoformat(v['saved']).astimezone(BERLIN):%d.%m.%Y %H:%M}" if v else "frei") for i,v in enumerate(book)]
        return self._form("slots",{req("slot","0"):numbered(labels)},"Änderungen werden erst beim abschließenden Speichern übernommen.")

    async def async_step_slot(self,user_input=None):
        b=self._book
        slot=slots(b)[self._slot]
        options=[("back","Zurück"),("store","Grundplan hier sichern")]
        if slot:
            options.extend([("rename","Umbenennen"),("delete","Löschen")])
            if not visit(b,now()):
                options.extend([("load","Dauerhaft laden"),("temp","Befristet laden")])
        if user_input is not None:
            self._action=user_input["action"]
            if self._action=="back":
                return await self.async_step_planner()
            return await self.async_step_slot_confirm()
        return self._form("slot",{req("action","back"):pick(options)},summary(slot["plan"]) if slot else "Freier Platz")

    def _time_fields(self):
        return {vol.Optional("days"):sel.NumberSelector(sel.NumberSelectorConfig(min=1,max=366,step=1,mode="box")),
                vol.Optional("until"):sel.TextSelector()}

    async def async_step_slot_confirm(self,user_input=None):
        b=self._book
        i=self._slot
        slot=slots(b)[i]
        a=self._action
        fields={}
        old=slot["plan"]["plan_name"] if slot else "frei"
        action={"store":"Speichern / überschreiben","delete":"Löschen","rename":"Umbenennen",
                "load":"Grundplan ersetzen","temp":"Befristet laden"}[a]
        note=f"{action} · Platz {i+1} · {old}"
        if a in ("store","rename"):
            fields[req("name",b["plan_name"] if a=="store" else old)]=sel.TextSelector()
        if a=="temp":
            note+=" · Rückkehr zu "+b["plan_name"]+". Genau eine Dauer oder ein Ende angeben."
            fields.update(self._time_fields())
        fields[req("confirm",False)]=sel.BooleanSelector()
        if user_input is not None:
            if not user_input.get("confirm"):
                return await self.async_step_planner()
            try:
                instant=now()
                if a in ("load","temp"):
                    end=end_time(instant,user_input.get("days"),user_input.get("until")) if a=="temp" else None
                    load(b,i,instant,end)
                    self._new_visit=a=="temp"
                else:
                    manage(b,i,a,user_input.get("name"),instant,True)
                return await self.async_step_planner()
            except (TypeError,ValueError,OverflowError):
                pass
        return self._form("slot_confirm",fields,note,user_input is not None)

    async def async_step_extend(self,user_input=None):
        b=self._book
        v=visit(b,now())
        if not v:
            return await self.async_step_planner()
        if user_input is not None:
            try:
                end=end_time(now(),None,user_input["until"])
                if end<=v["end"]:
                    raise ValueError()
                v["end"]=end
                self._returning=False
                return await self.async_step_planner()
            except ValueError:
                pass
        return self._form("extend",{req("until",fmt(v["end"])):sel.TextSelector()},
                          "Neues späteres Ende · Rückkehr zu "+b["plan_name"],user_input is not None)

    async def async_step_finish_visit(self,user_input=None):
        b=self._book
        if user_input is not None:
            if user_input.get("confirm"):
                if getattr(self,"_new_visit",False) or b["plan_visit"]["start"]>now().timestamp():
                    b.pop("plan_visit",None)
                    self._new_visit=False
                else:
                    self._returning=True
                    b["plan_visit"]["end"]=min(b["plan_visit"]["end"],int(now().timestamp())+120)
            return await self.async_step_planner()
        return self._form("finish_visit",{req("confirm",False):sel.BooleanSelector()},
            "Zurück zu "+b["plan_name"]+" · laufende Ausnahme endet ca. zwei Minuten nach dem Speichern.")

    async def async_step_review(self,user_input=None):
        b=deepcopy(self._book)
        if user_input is not None:
            if not user_input.get("confirm"):
                if self._week_review:
                    self._week_review=False
                    return self._week_form(self._week_input,info="Entwurf · Änderungen noch nicht gespeichert.")
                return await self.async_step_planner()
            from .room_config import room_config
            entry=getattr(self,"_rw_entry",None) if hasattr(self,"_rw_entry") else self.config_entry
            if entry is not None and room_config(entry)!=self._original:
                return self.async_abort(reason="plan_changed")
            b["schedule_control_enabled"]=user_input.get("control") is True
            b["schedule_preview_enabled"]=user_input.get("preview",b.get("schedule_preview_enabled",False)) is True
            if b["schedule_control_enabled"] and not b["schedule_preview_enabled"]:
                return self._form("review",self._review_fields(),summary(b)+" · Zeitsteuerung benötigt die Vorschau.",True)
            instant=now()
            v=b.get("plan_visit")
            if getattr(self,"_new_visit",False):
                v["start"]=int(instant.timestamp())+120
                if v["end"]<=v["start"]+30:
                    b.pop("plan_visit")
                    self._new_visit=False
                    return self.async_abort(reason="period_elapsed")
            elif getattr(self,"_returning",False) and v:
                v["end"]=min(v["end"],int(instant.timestamp())+120)
            if not visit(b,instant):
                b.pop("plan_visit",None)
            if ((b["schedule_control_enabled"] and len(b["climates"])>1 and not b.get("sync_enabled"))
                    or validate(b,self.hass.config_entries.async_entries(DOMAIN),entry.entry_id if entry else None)):
                return self._form("review",self._review_fields(),summary(b),True)
            if self._quick:
                return self._finish_room(b)
            return await self._after_schedule(b)
        return self._form("review",self._review_fields(),summary(b))

    def _review_fields(self):
        return {req("preview",self._book.get("schedule_preview_enabled") is True):sel.BooleanSelector(),
                req("control",self._book.get("schedule_control_enabled") is True):sel.BooleanSelector(),
                req("confirm",False):sel.BooleanSelector()}
