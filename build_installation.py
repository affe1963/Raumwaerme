from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib
root=Path(__file__).resolve().parent
paths=[]
for line in (root/"DATEI-HASHES.txt").read_text().splitlines():
    digest,name=line.split("  ",1)
    f=root/name
    assert hashlib.sha256(f.read_bytes()).hexdigest()==digest, name
    paths.append(name)
assert len(paths)==58
out=root.parent/"Raumwaerme_Dev024_Installation_RC01.zip"
with ZipFile(out,"w",ZIP_DEFLATED) as z:
    for name in paths+["DATEI-HASHES.txt","README.md"]:
        z.write(root/name,name)
with ZipFile(out) as z: assert z.testzip() is None
print(out, "Prüfkandidat – nicht installieren")
