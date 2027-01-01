"""One thermal model per room. UTC seconds for durations, no device writes."""
from collections import deque
from math import isfinite
from statistics import median

M = 60
AGE = 30*86400
STEP = .5
LIMITS = {"rise": (0,1.5), "delay": (1,60), "cool": (.03,3)}


def number(x):
    return type(x) in (float,int) and isfinite(x)


class Comfort:
    def __init__(self):
        self.data = {k:deque(maxlen=32) for k in LIMITS}
        self.dirty = False
        self.hold_until = 0
        self.reset()

    def reset(self):
        self.last = self.peak = self.off = self.on = None
        self.trace = deque(maxlen=50)
        self.slope = None
        self.last_report = None
        self.cool_done = False

    def snapshot(self, signature):
        return {"room":signature, "values":{k:list(v) for k,v in self.data.items()}}

    def restore(self, raw, signature, now):
        if not isinstance(raw,dict) or raw.get("room") != signature:
            return
        for key in LIMITS:
            for t,out,value in raw["values"][key][-32:]:
                if (number(t) and 0<=now-t<=AGE and (out is None or number(out) and -50<=out<=60)
                    and (not self.data[key] or t>self.data[key][-1][0])):
                    self.record(key,t,out,value)
        self.dirty=False

    def record(self,key,t,out,value):
        lo,hi=LIMITS[key]
        if number(value) and lo<=value<=hi:
            self.data[key].append((t,out,round(value,4)))
            self.dirty=True

    def typical(self,key,now,out):
        vals=[v for t,o,v in self.data[key] if 0<=now-t<=AGE and
              ((o is None and out is None) or (o is not None and out is not None and abs(out-o)<=5))]
        return (median(vals[-12:]) if len(vals)>=3 else None),len(vals)

    def pause(self, message):
        self.reset()
        return dict(reason=message,request=None)

    def observe(self,now,plan,room,stamp,allowed,devices,out):
        if not number(out) or not -50<=out<=60:
            out=None
        target=plan.get("schedule_target")
        if not allowed:
            self.hold_until=now+15*M
            return self.pause("Fenster offen oder Kontakt unklar")
        if (plan.get("schedule_status")!="preview" or plan.get("schedule_phase")!="comfort"
                or not number(target) or not 10<=target<=30):
            return self.pause("Außerhalb der Komfortphase")
        if (not number(room) or not 5<=room<=35 or not number(stamp) or not 0<=now-stamp<=10*M):
            return self.pause("Externer Raumwert fehlt oder ist veraltet")
        if not devices or any(d.get("error") or not d.get("activity_fresh", True) or d.get("action") not in ("idle","heating")
                or not number(d.get("actual")) or d.get("actual_error")
                or not number(d.get("heat_target")) for d in devices):
            return self.pause("Thermostatdaten unvollständig")
        if any(abs(d["actual"]-room)>=6 for d in devices):
            return self.pause("Große Temperaturdifferenz · Messstellen prüfen")
        if len({d["heat_target"] for d in devices})!=1 or devices[0]["heat_target"] not in (target,target-STEP):
            return self.pause("Anderer Gerätesollwert")
        if now<self.hold_until:
            return self.pause("Erholung nach Messstörung oder Lüften")
        key=(target,plan.get("schedule_name"),plan.get("schedule_next"))
        active=any(d["action"]=="heating" for d in devices)
        old=self.last
        if old and (not 0<now-old[0]<=180 or old[1]!=key or stamp<self.last_report or stamp-self.last_report>10*M):
            self.reset()
            old=None
        if old and (abs(room-old[2])>=.7 or any(0<=stamp-t<=600 and v-room>=.7 for t,v in self.trace)):
            self.hold_until=now+15*M
            return self.pause("Temperatursprung · Lüftung möglich")
        new=stamp!=self.last_report
        self.last_report=stamp
        self.last=(now,key,room,active)
        if not old and not active:
            # Partial intervals after startup never become training examples.
            self.peak=(now,room)
            self.cool_done=True
        if old and active!=old[3]:
            self.trace.clear()
            self.slope=None
            self.cool_done=False
            self.peak=None
            self.off=None
            self.on=None
            if active:
                self.on=[now,room]
            else:
                self.off=(now,room)
                self.peak=(now,room)
        if new:
            self.trace.append((stamp,room))
        while self.trace and now-self.trace[0][0]>20*M:
            self.trace.popleft()
        if active and self.on and new:
            self.on[1]=min(self.on[1],room)
            if room>=self.on[1]+.099 and stamp>self.on[0]:
                self.record("delay",now,out,(stamp-self.on[0])/M)
                self.on=None
        if not active and self.peak and new and stamp>=self.peak[0]:
            if room>self.peak[1]:
                self.peak=(stamp,room)
                self.trace.clear()
                self.trace.append((stamp,room))
                self.slope=None
            elapsed=(stamp-self.peak[0])/M
            fall=self.peak[1]-room
            if not self.cool_done and elapsed>=10 and fall>=.199 and len(self.trace)>=3:
                self.record("cool",now,out,60*fall/elapsed)
                self.record("rise",now,out,self.peak[1]-self.off[1])
                self.cool_done=True
        # Theil-Sen slope on independent reports, ignoring short separations.
        slopes=[(b-a)*3600/(u-t) for t,a in self.trace for u,b in self.trace if u-t>=5*M]
        self.slope=median(slopes) if len(slopes)>=3 else None
        rise,nr=self.typical("rise",now,out)
        delay,nd=self.typical("delay",now,out)
        cooling,nc=self.typical("cool",now,out)
        info=dict(target=target,rise=rise,delay=delay,cooling=cooling,
                  samples=[nr,nd,nc],slope=round(self.slope,3) if self.slope is not None else None,
                  request=None,reason="Temperatur halten")
        reduced=devices[0]["heat_target"]==target-STEP
        if not old or len(self.trace)<3 or now-stamp>5*M:
            info["reason"]="Warte auf aktuelle Messreihe"
            return info
        if not reduced and active:
            lead=min(.2,rise or 0)
            if active and self.slope is not None and self.slope>=0 and room>=target-lead:
                info.update(request=target-STEP,reason="Nachwärme berücksichtigen")
            return info
        # Restore the planned value at the lower boundary even with sparse trends.
        if reduced and room<=target-.3:
            info.update(request=target,reason="Untere Komfortgrenze erreicht")
            return info
        if active or not self.peak or self.slope is None or self.slope>=-.02:
            info["reason"]="Warte auf fallende Raumtemperatur"
            return info
        rate=min(3,-self.slope)
        if cooling is not None:
            rate=.7*rate+.3*cooling
        total=(self.peak[1]-(target-.3))*60/rate
        if total<=0:
            return info
        # Initially use half of the projected cooling interval. With sufficient
        # evidence, aim for the room setpoint when renewed heating takes effect.
        wait=total/2 if delay is None else max(0,(self.peak[1]-target)*60/rate-delay)
        elapsed=(now-self.peak[0])/M
        info.update(peak=self.peak[1],cool_minutes=round(total,1),wait_minutes=round(wait,1),
                    remaining=round(max(0,wait-elapsed),1))
        if not reduced:
            info["reason"]="Abkühlung · Plansollwert bereits gesetzt"
        elif elapsed>=wait and room<=target+.1:
            info.update(request=target,reason="Vorausschauend nachheizen")
        else:
            info["reason"]="Abkühlung beobachten"
        return info
