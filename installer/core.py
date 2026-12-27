"""Isolated package installer core. No Home Assistant API calls, no restart.
Caller must authenticate and explicitly approve an operation; this module has no
network listener. Only Raumwärme program files are managed.
"""
from __future__ import annotations
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import uuid
import zipfile

MAX_ZIP = 5 * 1024 * 1024
MAX_TOTAL = 20 * 1024 * 1024
MAX_FILES = 400
COMPONENT = "custom_components/raumwaerme/"
CARD = "www/raumwaerme.js"
REQUIRED = {CARD, COMPONENT + "__init__.py", COMPONENT + "manifest.json"}

class InstallError(ValueError):
    pass

def digest(data):
    return hashlib.sha256(data).hexdigest()

def managed(name):
    if name == CARD:
        return True
    if not name.startswith(COMPONENT):
        return False
    tail = name[len(COMPONENT):]
    return bool(re.fullmatch(r"[a-zA-Z0-9_/-]+\.(?:py|json|yaml|yml)",tail)) and "__pycache__" not in tail

def inspect_zip(data: bytes):
    if len(data) > MAX_ZIP:
        raise InstallError("ZIP zu groß")
    files = {}
    seen = set()
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            if len(infos)>MAX_FILES:
                raise InstallError("Zu viele Dateien")
            for info in infos:
                name = info.filename
                p = PurePosixPath(name.rstrip("/"))
                if not name or "\\" in name or p.is_absolute() or any(v in (".","..","") for v in name.rstrip("/").split("/")):
                    raise InstallError("Ungültiger ZIP-Pfad")
                if name in seen:
                    raise InstallError("Doppelter ZIP-Pfad")
                seen.add(name)
                mode = info.external_attr >> 16
                kind = stat.S_IFMT(mode)
                if kind not in (0, stat.S_IFREG, stat.S_IFDIR) or info.flag_bits & 1:
                    raise InstallError("Links, Spezialdateien und verschlüsselte ZIPs sind nicht zulässig")
                total += info.file_size
                if total>MAX_TOTAL:
                    raise InstallError("Entpacktes Paket zu groß")
                if info.is_dir():
                    continue
                if not managed(name):
                    if name.startswith(COMPONENT):
                        raise InstallError("Unbekannte Datei im Komponentenordner")
                    continue  # Tests, Dokumentation und Vorschauen sind nie Installationsdateien
                files[name]=z.read(info)
        if not REQUIRED.issubset(files):
            raise InstallError("Unvollständiges Raumwärme-Paket")
        manifest=json.loads(files[COMPONENT+"manifest.json"])
        if not isinstance(manifest,dict) or manifest.get("domain")!="raumwaerme" or not isinstance(manifest.get("version"),str):
            raise InstallError("Falsches Manifest")
        for name, value in files.items():
            if name.endswith(".py"):
                compile(value,name,"exec") # nur Syntaxprüfung, keine Ausführung
            elif name.endswith(".json"):
                json.loads(value)
        return manifest["version"],files
    except (zipfile.BadZipFile,RuntimeError,UnicodeError,TypeError,SyntaxError,KeyError,json.JSONDecodeError,OSError) as exc:
        raise InstallError("Beschädigtes oder ungültiges Programmpaket") from exc

def path_checked(root: Path, name: str, *, create=False) -> Path:
    if not managed(name):
        raise InstallError("Nicht verwalteter Pfad")
    cur=root
    for part in PurePosixPath(name).parts[:-1]:
        cur=cur/part
        if cur.is_symlink() or (cur.exists() and not cur.is_dir()):
            raise InstallError("Unsicherer Zielordner")
        if create:
            cur.mkdir(exist_ok=True)
    dest=root/name
    if dest.is_symlink() or (dest.exists() and not dest.is_file()):
        raise InstallError("Unsichere Zieldatei")
    return dest

def atomic_write(path: Path, data: bytes):
    fd,tmp=tempfile.mkstemp(prefix=".raumwaerme-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            os.chmod(tmp,stat.S_IMODE(path.stat().st_mode))
        else:
            os.chmod(tmp,0o644 if path.suffix in (".py",".js",".json",".yaml",".yml") and path.name!="journal.json" else 0o600)
        os.replace(tmp,path)
        dirfd=os.open(path.parent,os.O_RDONLY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

class Installer:
    def __init__(self, config: Path, data: Path):
        self.config=Path(config).resolve(strict=True)
        self.data=Path(data).resolve(strict=True)
        if self.config==self.data or self.config in self.data.parents or self.data in self.config.parents:
            raise InstallError("Sicherungen müssen in einem getrennten Datenordner liegen")
        self.journal=self.data/"journal.json"

    @contextmanager
    def lock(self):
        with (self.data/".lock").open("a") as stream:
            fcntl.flock(stream,fcntl.LOCK_EX)
            yield

    def _read(self,name):
        dest=path_checked(self.config,name)
        return dest.read_bytes() if dest.exists() else None

    def _state(self):
        return json.loads(self.journal.read_text()) if self.journal.exists() else None

    def _save(self,state):
        atomic_write(self.journal,json.dumps(state,indent=2).encode())

    def status(self):
        """Read-only status after app restart; never restores implicitly."""
        with self.lock():
            state = self._state()
            status = state.get("status") if isinstance(state,dict) else None
            if state is not None and status not in ("pending","installed","rolled_back"):
                raise InstallError("Installationsjournal prüfen")
            raw = self._read(COMPONENT+"manifest.json")
            version = None
            if raw is not None:
                try:
                    meta=json.loads(raw)
                    if not isinstance(meta,dict) or meta.get("domain")!="raumwaerme":
                        raise ValueError
                    version=meta.get("version")
                    version_key(version)
                except ValueError as exc:
                    raise InstallError("Vorhandenes Manifest prüfen") from exc
            return {"version":version,"recovery_required":status=="pending",
                    "rollback_available":status in ("pending","installed")}

    def preview(self,data):
        version,files=inspect_zip(data)
        component=self.config/COMPONENT
        if component.is_symlink() or (component.exists() and not component.is_dir()):
            raise InstallError("Unsicherer Komponentenordner")
        if component.exists():
            for candidate in component.rglob("*"):
                name=candidate.relative_to(self.config).as_posix()
                if candidate.is_symlink():
                    raise InstallError("Link im vorhandenen Komponentenordner")
                if candidate.is_file() and managed(name) and name not in files:
                    raise InstallError("Vorhandene Programmdatei fehlt im Paket: "+name)
        before={name:self._read(name) for name in files}
        installed,operation=compare_manifest(before[COMPONENT+"manifest.json"],version)
        return {"operation":operation,"installed":installed,"sha256":digest(data),"version":version,"files":sorted(files),
                "changes":{n:"neu" if before[n] is None else "unverändert" if before[n]==files[n] else "ersetzen" for n in files},
                "before":{n:None if v is None else digest(v) for n,v in before.items()}}

    def install(self,data,approved_preview):
        with self.lock():
            prior=self._state()
            if prior and prior["status"]=="pending":
                raise InstallError("Unterbrochene Installation zuerst wiederherstellen")
            current=self.preview(data)
            if current!=approved_preview:
                raise InstallError("Paket oder Programmdateien seit Prüfung verändert")
            _,files=inspect_zip(data)
            changes=[n for n in files if current["changes"][n]!="unverändert"]
            if not changes:
                return {"status":"unchanged"}
            batch=uuid.uuid4().hex
            backup=self.data/batch
            backup.mkdir()
            rows={}
            for i,n in enumerate(changes):
                prev=self._read(n)
                fname=f"{i}.bak"
                if prev is not None:
                    atomic_write(backup/fname,prev)
                rows[n]={"backup":fname if prev is not None else None,"before":current["before"][n],"after":digest(files[n])}
            state={"status":"pending","batch":batch,"rows":rows}
            self._save(state)  # all backups on disk before any changes
            try:
                for n in changes:
                    atomic_write(path_checked(self.config,n,create=True),files[n])
                if any(digest(self._read(n))!=row["after"] for n,row in rows.items()):
                    raise InstallError("Installationsprüfung fehlgeschlagen")
                state["status"]="installed"
                self._save(state)
            except Exception:
                self._restore(state)
                raise
            return {"status":"installed","version":current["version"],"files":changes}

    def _restore(self,state):
        backup=self.data/state["batch"]
        # Verify all expected hashes before writes; refuse external edits.
        for n,row in state["rows"].items():
            current=self._read(n)
            value=None if current is None else digest(current)
            if value not in (row["after"],row["before"]):
                raise InstallError("Datei außerhalb des Installers geändert; Wiederherstellung gestoppt")
            if row["backup"] is not None and digest((backup/row["backup"]).read_bytes())!=row["before"]:
                raise InstallError("Sicherung beschädigt")
        for n,row in state["rows"].items():
            dest=path_checked(self.config,n,create=True)
            if row["backup"] is None:
                dest.unlink(missing_ok=True)
            else:
                atomic_write(dest,(backup/row["backup"]).read_bytes())
        state["status"]="rolled_back"
        self._save(state)
        return {"status":"rolled_back"}

    def rollback(self):
        with self.lock():
            state=self._state()
            if not state or state["status"] not in ("installed","pending"):
                raise InstallError("Keine wiederherstellbare Änderung")
            return self._restore(state)


def version_key(value):
    """Only compare the numeric and development releases used by this project."""
    match = re.fullmatch(r"(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?:\.dev(\d{1,6}))?", value, re.ASCII) if isinstance(value,str) else None
    if not match:
        raise InstallError("Versionsformat nicht unterstützt")
    major, minor, patch, dev = match.groups()
    return int(major), int(minor), int(patch), int(dev) if dev else 1000000


def compare_manifest(previous, version):
    new = version_key(version)
    if previous is None:
        return None, "Erstinstallation"
    try:
        meta = json.loads(previous)
        if meta["domain"] != "raumwaerme":
            raise InstallError("Fremde Komponente")
        old = meta["version"]
    except (ValueError, KeyError, TypeError) as err:
        raise InstallError("Vorhandenes Manifest prüfen") from err
    prior = version_key(old)
    if new < prior:
        raise InstallError("Älteres Paket gesperrt. Wiederherstellung verwenden.")
    return old, "Update" if new > prior else "Gleiche Version"
