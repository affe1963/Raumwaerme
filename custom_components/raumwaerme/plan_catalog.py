"""Read-only proposal replacing positional browser merge with catalog revision/slot IDs.

No HA writes or access. Room binding comes from trusted caller, not from
unverified UI. Per-slot ID is stable only while occupied; real server
should mint persistent plan UUIDs on creation/deletion. No deletion here.
"""
import json,hashlib
from copy import deepcopy
from .plan_book import slots,workweek,title
from .schedule_config import normalize,FIELDS,DAY_FIELDS
FIELDS_SET=set(FIELDS)|{"plan_name"}

def revision(room):
    return hashlib.sha256(json.dumps(room,sort_keys=True,ensure_ascii=False,
                                     separators=(",",":"),allow_nan=False).encode()).hexdigest()

def view(plan):
    p=deepcopy(plan)
    if p.get("plan_mode")=="work":
        computed=normalize({**p,**workweek(p["work_days"],p["work_profiles"])})[0]
        if any(k in p for k in DAY_FIELDS):
            actual=normalize(p)[0]
            if any(actual[k]!=computed[k] for k in DAY_FIELDS):
                raise ValueError("Arbeitsprofil und gespeicherter Wochenplan widersprechen sich")
        else:
            raise ValueError("Arbeitsprofil ohne gespeicherten Wochenplan; erst prüfen")
    return dict(normalize(p)[0],plan_name=title(p.get("plan_name","Wochenplan")))

def catalog(room_id,room):
    if not isinstance(room_id,str) or not room_id:raise ValueError("Raum")
    book=slots(room)
    if not isinstance(book,list) or len(book)!=5:raise ValueError("Speicherformat")
    rows=[]
    for i,slot in enumerate(book):
        if slot is None:continue
        if not isinstance(slot,dict) or not isinstance(slot.get("plan"),dict):raise ValueError("Planformat")
        rows.append(dict(slot=i,identity=f"{room_id}:{i}",plan=view(slot["plan"])))
    return dict(room=room_id,revision=revision(room),rows=rows)

def merge(room_id,current,submitted,now):
    if not isinstance(submitted,dict) or set(submitted)!={"room","revision","rows"}:raise ValueError("Katalog")
    before=catalog(room_id,current)
    if submitted["room"]!=room_id or submitted["revision"]!=before["revision"]:raise ValueError("Raum oder Revision geändert")
    rows=submitted["rows"]
    if not isinstance(rows,list) or not len(before["rows"])<=len(rows)<=5:raise ValueError("Anzahl")
    old={x["slot"]:x for x in before["rows"]}
    book=slots(current);result=deepcopy(current)
    seen=set();names=set();changed=False
    for row in rows:
        if not isinstance(row,dict) or set(row)!={"slot","identity","plan"} or not isinstance(row["plan"],dict) or set(row["plan"])!=FIELDS_SET or not isinstance(row["plan"]["plan_name"],str):
            raise ValueError("Planfelder")
        slot=row["slot"];clean=view(row["plan"])
        name=clean["plan_name"].casefold()
        if name in names:raise ValueError("Doppelter Name; getrennt prüfen")
        names.add(name)
        if slot is None:
            if row["identity"] is not None:raise ValueError("Neue Identität")
            try:i=book.index(None)
            except ValueError:raise ValueError("Fünf Plätze belegt")
            book[i]={"plan":{"plan_mode":"week","plan_input":"menu",**clean},"saved":now.isoformat()}
            changed=True;continue
        if type(slot) is not int or slot not in old or slot in seen or row["identity"]!=old[slot]["identity"]:
            raise ValueError("Planidentität")
        seen.add(slot)
        prior=old[slot]["plan"]
        if prior==clean:continue
        if book[slot]["plan"].get("plan_mode")=="work" and any(clean[k]!=prior[k] for k in DAY_FIELDS):
            raise ValueError("Arbeitsprofil nur als neue Einzelwoche kopieren")
        book[slot]["plan"].update(clean);book[slot]["saved"]=now.isoformat();changed=True
    if seen!=set(old):raise ValueError("Ein bestehender Speicherplatz fehlt")
    if changed:result["plan_slots"]=book
    # Return draft and freshly allocated identities. Caller must revalidate the
    # revision atomically at actual commit; this is intentionally not a commit.
    return result,catalog(room_id,result)
