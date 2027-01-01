"""One book per room. Temperatures in Celsius, UTC timestamps in minutes."""
from dataclasses import dataclass, asdict
from statistics import median
from .prevention import valid


@dataclass(frozen=True)
class Reading:
    minute: float
    indoor: float
    outdoor: float
    humidity: float
    wall: float
    outdoor_mean: float | None = None

    def __post_init__(self):
        if not (valid(self.minute,0,1e12) and valid(self.indoor,0,45)
                and valid(self.outdoor,-60,60) and valid(self.humidity,1,100)
                and valid(self.wall,-25,55)
                and (self.outdoor_mean is None or valid(self.outdoor_mean,-60,60))):
            raise ValueError("Invalid reference")

    @property
    def drop(self):
        return self.indoor-self.wall


class Book:
    def __init__(self, rows=()):
        self.rows = {}
        self.cache = {}
        for row in rows:
            self.put(row["name"],Reading(**row["reading"]),confirmed=True)

    def export(self):
        return [{"name":name,"reading":asdict(r)} for (name,_),r in self.rows.items()]

    def put(self,name,r,*,confirmed=False,fresh=True):
        if not isinstance(name,str) or not name.strip() or not fresh:
            raise ValueError("Name or fresh measurements missing")
        if not confirmed and (r.drop<0 or r.wall<r.outdoor or r.drop>15):
            raise ValueError("Confirm unusual measurement")
        key = name.strip()
        self.rows[key,r.minute] = r
        self.cache.pop(key,None)

    def delete(self,name,minute):
        del self.rows[name,minute]
        self.cache.pop(name,None)

    def curve(self,name):
        if name not in self.cache:
            by_gap = {}
            rows = [r for (n,_),r in self.rows.items() if n==name]
            averaged = bool(rows) and all(r.outdoor_mean is not None for r in rows)
            for r in rows:
                gap = r.indoor-(r.outdoor_mean if averaged else r.outdoor)
                if gap>=5 and 0<=r.drop<=gap:
                    by_gap.setdefault(gap,[]).append(r.drop/gap)
            self.cache[name] = averaged,sorted((g,median(v)) for g,v in by_gap.items())
        return self.cache[name]

    def estimate(self,name,inside,outside,mean=None):
        averaged,curve = self.curve(name)
        base = mean if averaged else outside
        if not curve or not valid(base,-60,60) or not valid(inside,0,45):
            return None
        gap = inside-base
        if gap<5:
            return None
        low,high = curve[0][0],curve[-1][0]
        if high-low<3:
            return inside-gap*median(f for _,f in curve),"provisional"
        if not low<=gap<=high:
            return inside-gap*(curve[0 if gap<low else -1][1]),"extrapolated"
        for (x,a),(y,b) in zip(curve,curve[1:]):
            if x<=gap<=y:
                return inside-gap*(a+(b-a)*(gap-x)/(y-x)),"interpolated"

    def coldest(self,inside,outside,*,direct=None,offset=None,mean=None):
        direct = direct or {}
        points = []
        for name in sorted(set(direct)|{n for n,_ in self.rows}):
            value = direct.get(name)
            if valid(value,-25,55):
                points.append((value,name,"measured"))
            else:
                result = self.estimate(name,inside,outside,mean)
                if result:
                    points.append((result[0],name,result[1]))
        if valid(offset,0,15) and valid(inside,0,45) and (
            not points or any(p[2] in ("provisional","extrapolated") for p in points)):
            points.append((inside-offset,"Reserve","fixed"))
        return min(points,default=None)
