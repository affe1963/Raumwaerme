"""HA dashboard module registry. Only S4Y module URLs are managed."""
import json
import os
import re
from urllib.parse import urlsplit
if __package__:
    from .core import InstallError, digest, CARD, FAV, COMPONENT
else:
    from core import InstallError, digest, CARD, FAV, COMPONENT

BASE = {"raumwaerme": "/local/raumwaerme.js", "favoriten": "/local/s4y-favoriten.js"}
LIST = "lovelace/resources"
INFO = "lovelace/info"

def request(command, **fields):
    if command not in (INFO, LIST, LIST+"/create", LIST+"/update", LIST+"/delete"):
        raise InstallError("Unzulässige Anfrage")
    try:
        from websockets.sync.client import connect
        with connect("ws://supervisor/core/websocket", proxy=None, open_timeout=6,
                     close_timeout=2, max_size=2097152) as ws:
            def receive():
                return json.loads(ws.recv(timeout=8))
            if receive()["type"] != "auth_required":
                raise ValueError()
            ws.send(json.dumps(dict(type="auth", access_token=os.environ["SUPERVISOR_TOKEN"])))
            if receive()["type"] != "auth_ok":
                raise ValueError()
            ws.send(json.dumps(dict(type=command, id=1, **fields)))
            reply=receive()
            if reply["type"]!="result" or reply["id"]!=1 or reply["success"] is not True:
                raise InstallError("HA verweigert Ressourcenverwaltung. Adminrechte und Speichermodus prüfen. YAML bleibt unverändert.")
            return reply["result"]
    except InstallError:
        raise
    except Exception:
        raise InstallError("HA-WebSocket nicht verfügbar. App-Berechtigung und Verbindung prüfen.") from None

class Registry:
    def __init__(self, call=request):
        self.call=call

    def read(self, family):
        info=self.call(INFO)
        if not isinstance(info,dict) or info.get("resource_mode")!="storage":
            raise InstallError("HA-Ressourcen nur im bestätigten Speichermodus verfügbar. YAML oder unbekannter Modus gesperrt.")
        items=self.call(LIST)
        if not isinstance(items,list):
            raise InstallError("Ressourcenliste fehlt")
        found=[]
        for item in items:
            if not isinstance(item,dict) or not isinstance(item.get("url"),str) or not item.get("id"):
                raise InstallError("Ressourcen ohne ID. Nur HA-Speichermodus unterstützt.")
            url=item["url"]
            if urlsplit(url).path==BASE[family]:
                if item.get("type")!="module" or not url.startswith(BASE[family]):
                    raise InstallError("Abweichende Ressource mit gleichem Pfad prüfen")
                found.append(dict(id=item["id"],url=url))
        if len(found)>1:
            raise InstallError("Mehrere Einträge für "+BASE[family]+". Bitte vorab klären.")
        return found[0] if found else None

    def plan(self, family, files):
        base=BASE[family]
        js=files[FAV if family=="favoriten" else CARD]
        target=base+"?v="+digest(js)[:16]
        if family=="raumwaerme":
            src=files[COMPONENT+"__init__.py"].decode()
            if "add_extra_js_url(" in src:
                matches=re.findall(r"""add_extra_js_url\(\s*hass,\s*["'](/local/raumwaerme\.js\?v=[\w.-]+)["']""",src)
                if len(matches)!=1:
                    raise InstallError("Automatische Moduladresse der Integration unklar")
                target=matches[0]
        before=self.read(family)
        action="anlegen" if not before else "unverändert" if before["url"]==target else "aktualisieren"
        return dict(before=before,url=target,action=action)

    def apply(self, family, plan, save):
        old=plan["before"]
        if self.read(family)!=old:
            raise InstallError("Ressource wurde zwischenzeitlich geändert")
        if old is None:
            result=self.call(LIST+"/create",res_type="module",url=plan["url"])
            if not isinstance(result,dict) or not result.get("id"):
                raise InstallError("Neue Ressourcen-ID fehlt")
            plan["created"]=result["id"]
            save()
        elif old["url"]!=plan["url"]:
            self.call(LIST+"/update",resource_id=old["id"],res_type="module",url=plan["url"])
        if self.read(family)!=dict(id=old["id"] if old else plan["created"],url=plan["url"]):
            raise InstallError("Modulregistrierung nicht bestätigt")

    def revert(self,family,plan,mark_pending):
        old=plan["before"]
        now=self.read(family)
        if now==old:
            return
        expected=old["id"] if old else plan.get("created")
        if not expected or now!=dict(id=expected,url=plan["url"]):
            raise InstallError("Ressource abweichend oder ID unbekannt. Manuell prüfen.")
        mark_pending()
        if old:
            self.call(LIST+"/update",resource_id=expected,res_type="module",url=old["url"])
        else:
            self.call(LIST+"/delete",resource_id=expected)
        if self.read(family)!=old:
            raise InstallError("Wiederherstellung der Ressource nicht bestätigt")
