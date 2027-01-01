"""Experimental HA ingress UI. Fail closed if admin identity is unavailable.
Admin-only S4Y package management. No automatic restart. Tests use ephemeral dirs.
"""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import hmac
import json
import secrets
import time
from urllib.parse import urlsplit
try:
    from .core import Installer, InstallError, MAX_ZIP
except ImportError:
    from core import Installer, InstallError, MAX_ZIP

PAGE = r"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>S4Y – Installationsassistent</title>
<style>body{overflow-wrap:anywhere;font:16px system-ui;max-width:700px;margin:20px auto;padding:0 12px;color:#213345}
button,input{box-sizing:border-box;font:inherit;margin:8px 0;padding:12px;max-width:100%}button{border:1px solid #90a7ba;border-radius:8px;background:#e6f4fa}
button:disabled{opacity:.5}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f5f7;padding:12px;border-radius:8px}section{border-bottom:1px solid #ddd;padding-bottom:12px}</style>
</head><body><h1>S4Y – Installation</h1><p>Entwicklungsstand. Verwende nur ein vertrauenswürdiges Raumwärme- oder Favoriten-Paket. Die Prüfung allein ändert nichts. Vor jeder Installation bitte HA-Backup erstellen.</p>
<section><label for="zip">ZIP-Datei von diesem Gerät auswählen</label><br><input id="zip" type="file" accept=".zip,application/zip"><br>
<button id="preview" disabled>Paket prüfen</button><button id="install" disabled>Installieren / aktualisieren</button>
<p id="startup" role="status">Installationsstatus wird geprüft …</p><pre id="result" role="status">Noch kein Paket geprüft.</pre></section>
<section><button id="rollback" disabled>Raumwärme zurücksetzen</button> <button id="fav" disabled>Favoriten zurücksetzen</button><p>Persönliche Einstellungen bleiben unverändert. Ein notwendiger Neustart von Home Assistant erfolgt separat nach Prüfung.</p></section>
<script nonce="__NONCE__">
const q=id=>document.getElementById(id), token="__TOKEN__";
let ticket=null,generation=0,ready=false,busy=false,recover=false,canRollback=false,canFav=false;
const output=q("result"),install=q("install");
function buttons(){q("preview").disabled=!ready||busy||recover;install.disabled=!ready||busy||recover||!ticket;q("rollback").disabled=!ready||busy||!canRollback;q("fav").disabled=!ready||busy||!canFav;}
async function readStatus(){
 ready=false;buttons();try{const response=await fetch("./status",{cache:"no-store"});const data=await response.json();if(!response.ok)throw Error(data.error||"Status nicht verfügbar");
 recover=data.recovery_required;canRollback=data.rollback_available;canFav=data.fav_rollback;ready=true;
 q("startup").textContent="Raumwärme "+(data.version||"–")+" · Favoriten "+(data.fav_version||"–")+(recover?" · Installation unterbrochen. Zuerst wiederherstellen, nicht neu starten.":"");
 }catch(e){q("startup").textContent="Statusprüfung fehlgeschlagen: "+e.message;}finally{buttons();}
}
async function submit(path,body,contentType){
 const response=await fetch("./"+path,{method:"POST",
 headers:{"X-Raumwaerme-Token":token,"Content-Type":contentType},body});
 const data=await response.json();if(!response.ok)throw Error(data.error||"Aktion nicht bestätigt");
 return data;
}
q("zip").onchange=()=>{generation++;ticket=null;buttons();output.textContent="Neue Auswahl. Bitte prüfen."};
q("preview").onclick=async()=>{if(!ready||busy||recover)return;const chosen=++generation;busy=true;ticket=null;buttons();try{
 const file=q("zip").files[0];if(!file)throw Error("Bitte ZIP-Datei auswählen.");
 const result=await submit("preview",file,"application/zip");
 if(chosen!==generation)return;ticket=result.ticket;const p=result.preview;output.textContent=(p.package==="favoriten"?"S4Y Favoriten":"Raumwärme")+" · "+result.preview.operation+" · "+(result.preview.installed||"—")+" → "+result.preview.version+"\nSHA-256: "+result.preview.sha256+"\n"+("JS-Modul "+p.resource.action+"\n"+(p.resource.before?.url||"–")+" → "+p.resource.url+"\n")+Object.entries(p.changes).filter(([k,v])=>v!=="unverändert").map(([k,v])=>v+": "+k).join("\n");
}catch(e){if(chosen===generation)output.textContent=e.message;}finally{busy=false;buttons();}};
install.onclick=async()=>{if(!ready||busy||recover||!ticket || !confirm("Geprüftes Paket einschließlich Dashboard-Modul installieren? Bestehende Programmdateien werden gesichert. Nur ein vertrauenswürdiges Paket verwenden."))return;
 busy=true;buttons();try{const result=await submit("install",JSON.stringify({ticket}),"application/json");
 output.textContent=result.status==="unchanged"?"Keine Änderung notwendig.":"Dateien und Dashboard-Modul geprüft. Bei Bedarf HA separat neu starten. Dashboard anschließend vollständig neu laden.";
 }catch(e){output.textContent=e.message;}finally{ticket=null;busy=false;await readStatus();}};
q("rollback").onclick=()=>restore("raumwaerme");
q("fav").onclick=()=>restore("favoriten");
async function restore(family){if(!ready||busy||!(family==="favoriten"?canFav:canRollback)||!confirm((family==="favoriten"?"Favoriten":"Raumwärme")+" auf den vorherigen Stand zurücksetzen? Bei Erstinstallation werden neue Dateien und neu registrierte Module entfernt."))return;
 busy=true;ticket=null;buttons();
 try{await submit("rollback",JSON.stringify({package:family}),"application/json");output.textContent="Vorherige Programmdateien wiederhergestellt. Kein automatischer Neustart.";}
 catch(e){output.textContent=e.message;}finally{busy=false;await readStatus();}
};
readStatus();
</script></body></html>"""

def allowed_identity(peer, headers, trusted="172.30.32.2"):
    user=headers.get("X-Remote-User-Id","")
    groups=set(headers.get("X-Remote-User-Groups","").split(","))
    return user if peer==trusted and user and "system-admin" in groups else None

def make_handler(installer, trusted="172.30.32.2"):
    secret=secrets.token_bytes(32)
    previews={}
    def csrf(user):
        return hmac.digest(secret,user.encode(),"sha256").hex()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def response(self,status,payload,content_type="application/json",nonce=None):
            data=payload if isinstance(payload,bytes) else json.dumps(payload,ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type",content_type+"; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'none'; script-src "+("'nonce-"+nonce+"'" if nonce else "'none'")+"; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'")
            self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
        def identity(self):
            return allowed_identity(self.client_address[0],self.headers,trusted)
        def do_GET(self):
            user=self.identity()
            if not user:return self.response(403,{"error":"Administrator-Anmeldung erforderlich"})
            path=urlsplit(self.path).path
            if path=="/status":
                try:return self.response(200,installer.status())
                except (ValueError,OSError) as exc:return self.response(400,{"error":str(exc) if isinstance(exc,InstallError) else "Statusprüfung fehlgeschlagen"})
            if path!="/":return self.response(404,{"error":"Nicht gefunden"})
            nonce=secrets.token_urlsafe(24)
            return self.response(200,PAGE.replace("__NONCE__",nonce).replace("__TOKEN__",csrf(user)).encode(),"text/html",nonce)
        def do_POST(self):
            user=self.identity()
            if not user or not hmac.compare_digest(self.headers.get("X-Raumwaerme-Token",""),csrf(user)):
                return self.response(403,{"error":"Administrator-Anmeldung und Seitenprüfung erforderlich"})
            try:
                path=urlsplit(self.path).path
                size=int(self.headers.get("Content-Length","-1"))
                maxsize=MAX_ZIP if path=="/preview" else 4096
                if size<0 or size>maxsize:raise InstallError("Ungültige Uploadgröße")
                raw=self.rfile.read(size)
                if len(raw)!=size:raise InstallError("Upload unvollständig")
                now=time.monotonic()
                for k,v in list(previews.items()):
                    if now-v[0]>900:del previews[k]
                if path=="/preview":
                    if len(previews)>=8 and user not in previews:raise InstallError("Zu viele gleichzeitige Prüfungen")
                    p=installer.preview(raw);ticket=secrets.token_hex(24)
                    previews[user]=(now,ticket,raw,p)
                    return self.response(200,{"preview":p,"ticket":ticket})
                if path=="/install":
                    entry=previews.get(user)
                    p=json.loads(raw)
                    if not entry or not isinstance(p,dict) or not isinstance(p.get("ticket"),str) or not hmac.compare_digest(entry[1],p["ticket"]):
                        raise InstallError("Bitte Paket erneut prüfen")
                    del previews[user]
                    return self.response(200,installer.install(entry[2],entry[3]))
                if path=="/rollback":
                    body=json.loads(raw)
                    if not isinstance(body,dict) or (installer.registry and "package" not in body):
                        raise InstallError("Paket wählen")
                    return self.response(200,installer.rollback(body.get("package","raumwaerme")))
                return self.response(404,{"error":"Nicht gefunden"})
            except (InstallError,ValueError,OSError) as exc:
                return self.response(400,{"error":str(exc) if isinstance(exc,InstallError) else "Prüfung oder Dateioperation fehlgeschlagen"})
    return Handler

if __name__=="__main__":
    from resources import Registry
    HTTPServer(("0.0.0.0",8099),make_handler(Installer(Path("/homeassistant"),Path("/data"),Registry()))).serve_forever()
