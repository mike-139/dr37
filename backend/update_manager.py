"""
DR-37 - Update hochladen, pruefen, zum Einspielen freigeben.

Das Backend laeuft unprivilegiert. Es prueft das Paket (Signatur, Aufbau,
Schluessel, Fassung), legt es im Eingang data/update/ ab und setzt dort
den Auftrag. Einspielen tut der Watcher als root - und prueft dort alles
noch einmal, denn nur was auf der privilegierten Seite geprueft wird, ist
geprueft. Diese Pruefung hier ist die Rueckmeldung fuer den Menschen davor.

Eingang:  data/update/    (gehoert dr37)  incoming.zip, incoming.sig, status.json
Ausgang:  state/          (gehoert root)  status.json des Watchers
"""
import json
import os
import shutil
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

import config
import konto
import release_sig
from utctime import utcnow

CODE = Path(__file__).resolve().parent.parent

PFLICHT = ["backend/main.py", "backend/VERSION", "backend/requirements.txt",
           "frontend/index.html", "update_watcher.py"]
GESCHUETZTE_SCHLUESSEL = ["backend/release_key.pub"]

MAX_ZIP = 50 * 1024 * 1024
MAX_ENTPACKT = 200 * 1024 * 1024
MAX_SIG = 4096


def _eingang() -> Path:
    return config.laden().data_dir / "update"


def _ausgang() -> Path:
    # Ohne Angabe: das Installationsverzeichnis, in dem auch der Code liegt.
    return Path(os.environ.get("DR37_BASE", str(CODE))) / "state"


def installierte_version() -> str:
    return config.laden().version


# ---------------------------------------------------------------------
# Fassungen
# ---------------------------------------------------------------------
def version_tupel(text: str) -> tuple:
    """'0.10.2' -> (0, 10, 2). Zusatz wie '-dev' faellt weg, gilt also als gleich."""
    teile = []
    for stueck in (text or "").strip().split("."):
        ziffern = ""
        for z in stueck:
            if not z.isdigit():
                break
            ziffern += z
        teile.append(int(ziffern) if ziffern else -1)
    return tuple(teile)


def ist_neuer(entfernt: str, installiert: str) -> bool:
    if not entfernt or not installiert:
        return False
    return version_tupel(entfernt) > version_tupel(installiert)


# ---------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------
def _lesen(p: Path) -> Optional[dict]:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def status() -> dict:
    """Der juengere der beiden Stände: Auftrag im Eingang oder Meldung des Watchers."""
    ein, aus = _eingang() / "status.json", _ausgang() / "status.json"
    kandidaten = [p for p in (ein, aus) if p.is_file()]
    if not kandidaten:
        return {"state": "idle"}
    neuester = max(kandidaten, key=lambda p: p.stat().st_mtime)
    return _lesen(neuester) or {"state": "idle"}


def _schreiben(daten: dict) -> None:
    _eingang().mkdir(parents=True, exist_ok=True)
    ziel = _eingang() / "status.json"
    tmp = ziel.with_suffix(".tmp")
    tmp.write_text(json.dumps(daten), encoding="utf-8")
    tmp.replace(ziel)


# ---------------------------------------------------------------------
# Pruefen und ablegen
# ---------------------------------------------------------------------
def _sicher_auspacken(zf: zipfile.ZipFile, ziel: Path) -> None:
    ziel = ziel.resolve()
    summe = 0
    for info in zf.infolist():
        dest = (ziel / info.filename).resolve()
        if not str(dest).startswith(str(ziel) + os.sep):
            raise ValueError(f"Unzulaessiger Pfad im Paket: {info.filename}")
        if info.is_dir():
            continue
        summe += info.file_size
        if summe > MAX_ENTPACKT:
            raise ValueError("Das entpackte Paket ist zu gross.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as q, open(dest, "wb") as z:
            shutil.copyfileobj(q, z)


def _pruefe_schluessel(root: Path) -> None:
    for rel in GESCHUETZTE_SCHLUESSEL:
        hier, dort = CODE / rel, root / rel
        if not hier.is_file() or not dort.is_file():
            continue
        if hier.read_bytes().strip() != dort.read_bytes().strip():
            raise ValueError(
                f"Das Paket bringt einen anderen {Path(rel).name} mit als den "
                f"hier hinterlegten. Ein Update darf die Vertrauensbasis nicht "
                f"austauschen.")


def pruefen_und_ablegen(daten: bytes, signatur: str, dateiname: str) -> dict:
    if len(daten) > MAX_ZIP:
        raise ValueError("Das Paket ist groesser als 50 MB.")
    if status().get("state") in ("triggered", "running"):
        raise ValueError("Es laeuft bereits ein Update.")

    # Signatur zuerst. Was nicht vom Herausgeber stammt, wird nicht ausgepackt.
    try:
        release_sig.pruefen(daten, signatur,
                            unsigniert_erlaubt=(_ausgang() / "allow_unsigned").is_file())
    except release_sig.SignaturFehler as exc:
        raise ValueError(str(exc))

    eingang = _eingang()
    probe = eingang / "_probe"
    shutil.rmtree(probe, ignore_errors=True)
    probe.mkdir(parents=True)
    try:
        try:
            import io
            with zipfile.ZipFile(io.BytesIO(daten)) as zf:
                _sicher_auspacken(zf, probe)
        except zipfile.BadZipFile:
            raise ValueError("Die Datei ist keine gueltige ZIP-Datei.")
        fehlt = [p for p in PFLICHT if not (probe / p).exists()]
        if fehlt:
            raise ValueError("Kein DR-37-Paket. Es fehlen: " + ", ".join(fehlt))
        _pruefe_schluessel(probe)
        neu = (probe / "backend/VERSION").read_text(encoding="utf-8").strip()
    finally:
        shutil.rmtree(probe, ignore_errors=True)

    aktuell = installierte_version()
    if version_tupel(neu) < version_tupel(aktuell):
        raise ValueError(
            f"Das Paket ist Fassung {neu}, installiert ist {aktuell}. Ein "
            f"aelteres Paket kann geschlossene Luecken zurueckbringen. Gewollt? "
            f"Dann auf dem Server als root einmalig 'touch "
            f"{_ausgang() / 'allow_downgrade'}' und das Paket dort ablegen.")

    (eingang / "incoming.zip").write_bytes(daten)
    sig = eingang / "incoming.sig"
    sig.unlink(missing_ok=True)
    if signatur:
        sig.write_text(signatur.strip(), encoding="ascii")

    st = {"state": "uploaded", "filename": dateiname,
          "sha256": release_sig.pruefsumme(daten), "signed": bool(signatur),
          "new_version": neu, "current_version": aktuell,
          "uploaded_at": utcnow().isoformat()}
    _schreiben(st)
    return st


def einspielen() -> dict:
    st = status()
    if st.get("state") != "uploaded" or not (_eingang() / "incoming.zip").is_file():
        raise ValueError("Kein geprueftes Paket vorhanden. Bitte zuerst hochladen.")
    st["state"] = "triggered"
    st["triggered_at"] = utcnow().isoformat()
    _schreiben(st)
    return st


def abbrechen() -> dict:
    if status().get("state") != "uploaded":
        raise ValueError("Es wartet kein Paket.")
    (_eingang() / "incoming.zip").unlink(missing_ok=True)
    (_eingang() / "incoming.sig").unlink(missing_ok=True)
    st = {"state": "idle"}
    _schreiben(st)
    return st


# ---------------------------------------------------------------------
# Routen
# ---------------------------------------------------------------------
router = APIRouter(dependencies=[Depends(konto.angemeldet)])


def _fehler(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/api/update/status")
def status_lesen():
    return {**status(), "installed_version": installierte_version()}


@router.post("/api/update/upload")
async def hochladen(paket: UploadFile = File(...), signatur: UploadFile = File(None)):
    daten = await paket.read(MAX_ZIP + 1)
    sig = ""
    if signatur is not None:
        sig = (await signatur.read(MAX_SIG)).decode("ascii", errors="replace")
    return _fehler(pruefen_und_ablegen, daten, sig, paket.filename or "paket.zip")


@router.post("/api/update/einspielen")
def einspielen_route(request: Request):
    konto.protokoll("Update eingespielt", konto._quelle(request))
    return _fehler(einspielen)


@router.post("/api/update/abbrechen")
def abbrechen_route():
    return _fehler(abbrechen)
