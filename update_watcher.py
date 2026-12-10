#!/usr/bin/env python3
"""
DR-37 - Update-Watcher.

Laeuft als root mit dem System-Python (braucht python3-cryptography),
getrennt vom Backend. Wartet auf einen Auftrag im Eingang data/update/
und spielt das dort abgelegte Paket ein:

  1. Paket und Signatur in das nur fuer root beschreibbare state/work holen
     (ohne Verknuepfungen zu folgen) - ab da nur noch mit dieser Kopie
  2. Signatur pruefen, sicher auspacken, Aufbau, Schluessel, Fassung pruefen
  3. bisherigen Stand sichern
  4. Code austauschen; Daten und Schluessel bleiben unberuehrt
  5. Abhaengigkeiten installieren, Backend neu starten
  6. pruefen, ob das Backend mit der neuen Fassung antwortet
  7. sonst: Sicherung zurueckspielen, neu starten, erneut pruefen

Ein aelteres Paket wird nur eingespielt, wenn root vorher einmalig
state/allow_downgrade angelegt hat. Ohne backend/release_key.pub wird
gar nichts eingespielt, ausser root hat state/allow_unsigned angelegt.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

BASE = Path(os.environ.get("DR37_BASE", "/opt/dr37"))
DATA_DIR = BASE / "data"
UPDATE_DIR = DATA_DIR / "update"            # Eingang, gehoert dr37
STATE_DIR = BASE / "state"                  # Ausgang, nur root schreibt
INCOMING_ZIP = UPDATE_DIR / "incoming.zip"
INCOMING_SIG = UPDATE_DIR / "incoming.sig"
STATUS_EINGANG = UPDATE_DIR / "status.json"
STATUS_AUSGANG = STATE_DIR / "status.json"
DOWNGRADE_OK = STATE_DIR / "allow_downgrade"
ALLOW_UNSIGNED = STATE_DIR / "allow_unsigned"
SAFE_DIR = STATE_DIR / "work"
BACKUP_DIR = BASE / "update_backups"
KEEP_BACKUPS = 3

SERVICE = "dr37-backend"
WATCHER_SERVICE = "dr37-watcher"
VENV_PIP = BASE / "venv" / "bin" / "pip"
VENV_PYTHON = BASE / "venv" / "bin" / "python"
HEALTH_URL = os.environ.get("DR37_HEALTH_URL", "http://127.0.0.1:8090/api/status")
HEALTH_TIMEOUT = 120
HEALTH_INTERVALL = 3
POLL_SECONDS = 10

# Was ein Update austauscht. Alles andere (data/, venv/, browser/, state/,
# Sicherungen) bleibt, wie es ist.
MANAGED_DIRS = ["backend", "frontend", "rezepte"]
MANAGED_FILES = ["setup.sh", "README.md", "LICENSE"]
SELF_FILE = "update_watcher.py"
PFLICHT = ["backend/main.py", "backend/VERSION", "backend/requirements.txt",
           "frontend/index.html", SELF_FILE]

# Entscheiden, wem die Installation vertraut. Ein Paket darf sie nicht
# austauschen; bringt es sie nicht mit, bleiben die vorhandenen erhalten.
GESCHUETZTE_SCHLUESSEL = ["backend/release_key.pub"]


class PaketAbgewiesen(RuntimeError):
    """Ein Paket, das nicht eingespielt werden darf."""


def log(msg: str) -> None:
    print(f"[dr37-watcher] {msg}", flush=True)


def run(cmd: list, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


# ---------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------
def _lesen(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def auftrag_liegt_vor() -> bool:
    if STATUS_EINGANG.is_symlink():
        return False
    return _lesen(STATUS_EINGANG).get("state") == "triggered"


def write_status(st: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_AUSGANG.with_suffix(".tmp")
    tmp.write_text(json.dumps(st), encoding="utf-8")
    tmp.replace(STATUS_AUSGANG)


def schritt(st: dict, schluessel: str, **werte) -> None:
    st.setdefault("log", []).append(
        {"t": datetime.now().strftime("%H:%M:%S"), "k": schluessel, **werte})
    log(f"{schluessel} {werte if werte else ''}".strip())
    write_status(st)


# ---------------------------------------------------------------------
# Pruefen
# ---------------------------------------------------------------------
def ins_sichere_holen(quelle: Path, ziel: Path) -> None:
    """Kopiert aus dem Eingang, ohne einer Verknuepfung zu folgen."""
    try:
        fd = os.open(quelle, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise PaketAbgewiesen(f"{quelle.name} nicht lesbar ({exc}); "
                              f"Verknuepfungen werden nicht verfolgt.")
    with os.fdopen(fd, "rb") as q, open(ziel, "wb") as z:
        shutil.copyfileobj(q, z)


def _release_sig():
    """release_sig aus dem installierten Stand, frisch geladen."""
    spec = importlib.util.spec_from_file_location(
        "dr37_release_sig", BASE / "backend" / "release_sig.py")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def pruefe_signatur(paket: Path, signatur: Path) -> None:
    # Ohne release_key.pub nur mit ausdruecklicher Freigabe durch root.
    unsigniert_erlaubt = ALLOW_UNSIGNED.is_file()
    if unsigniert_erlaubt and not (BASE / "backend" / "release_key.pub").is_file():
        log("Kein release_key.pub, state/allow_unsigned liegt vor - Paket wird "
            "ungeprueft eingespielt (selbst gebauter Stand)")
    try:
        rs = _release_sig()
    except Exception as exc:  # noqa: BLE001
        raise PaketAbgewiesen(
            f"Die Signatur kann nicht geprueft werden ({exc}). "
            f"Benoetigt: apt install -y python3-cryptography")
    text = signatur.read_text(encoding="ascii", errors="replace") if signatur.is_file() else ""
    try:
        rs.pruefen(paket.read_bytes(), text, unsigniert_erlaubt=unsigniert_erlaubt)
    except rs.SignaturFehler as exc:
        raise PaketAbgewiesen(str(exc))


def sicher_auspacken(zf: zipfile.ZipFile, ziel: Path) -> None:
    ziel = ziel.resolve()
    for info in zf.infolist():
        dest = (ziel / info.filename).resolve()
        if not str(dest).startswith(str(ziel) + os.sep):
            raise PaketAbgewiesen(f"Pfad ausserhalb des Arbeitsverzeichnisses: {info.filename}")
    zf.extractall(ziel)


def paket_wurzel(entpackt: Path) -> Path:
    eintraege = [e for e in entpackt.iterdir() if e.name != "__MACOSX"]
    if len(eintraege) == 1 and eintraege[0].is_dir() and (eintraege[0] / "backend").is_dir():
        return eintraege[0]
    return entpackt


def pruefe_aufbau(root: Path) -> None:
    fehlt = [p for p in PFLICHT if not (root / p).exists()]
    if fehlt:
        raise PaketAbgewiesen("Kein DR-37-Paket. Es fehlen: " + ", ".join(fehlt))


def pruefe_schluessel(root: Path) -> None:
    for rel in GESCHUETZTE_SCHLUESSEL:
        hier, dort = BASE / rel, root / rel
        if hier.is_file() and dort.is_file() and \
                hier.read_bytes().strip() != dort.read_bytes().strip():
            raise PaketAbgewiesen(
                f"Das Paket bringt einen anderen {Path(rel).name} mit. Ein Update "
                f"darf die Vertrauensbasis nicht austauschen.")


def version_tupel(text: str) -> tuple:
    teile = []
    for stueck in (text or "").strip().split("."):
        ziffern = ""
        for z in stueck:
            if not z.isdigit():
                break
            ziffern += z
        teile.append(int(ziffern) if ziffern else -1)
    return tuple(teile)


def installierte_version() -> str:
    try:
        return (BASE / "backend" / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def pruefe_kein_rueckschritt(neu: str) -> None:
    aktuell = installierte_version()
    if not aktuell or version_tupel(neu) >= version_tupel(aktuell):
        return
    if DOWNGRADE_OK.exists():
        DOWNGRADE_OK.unlink(missing_ok=True)   # gilt genau einmal
        log(f"Rueckschritt {aktuell} -> {neu} ausdruecklich freigegeben")
        return
    raise PaketAbgewiesen(
        f"Rueckschritt abgelehnt: Paket {neu}, installiert {aktuell}. "
        f"Gewollt? Als root 'touch {DOWNGRADE_OK}' und erneut ausloesen.")


# ---------------------------------------------------------------------
# Gesundheit
# ---------------------------------------------------------------------
def laufende_version() -> Optional[str]:
    """Fassung, die das Backend meldet; None, wenn es nicht antwortet."""
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=5) as r:
            if r.status != 200:
                return None
            return str(json.loads(r.read().decode()).get("version", "")).strip() or None
    except Exception:  # noqa: BLE001
        return None


def warte_auf(version: str) -> bool:
    frist = time.monotonic() + HEALTH_TIMEOUT
    while time.monotonic() < frist:
        if laufende_version() == version:
            return True
        time.sleep(HEALTH_INTERVALL)
    return False


# ---------------------------------------------------------------------
# Sichern, austauschen, zurueckspielen
# ---------------------------------------------------------------------
def sichern(tag: str) -> Path:
    ziel = BACKUP_DIR / tag
    ziel.mkdir(parents=True, exist_ok=True)
    for name in MANAGED_DIRS:
        if (BASE / name).is_dir():
            shutil.copytree(BASE / name, ziel / name, dirs_exist_ok=True)
    for name in MANAGED_FILES + [SELF_FILE]:
        if (BASE / name).is_file():
            shutil.copy2(BASE / name, ziel / name)
    alte = sorted((p for p in BACKUP_DIR.iterdir() if p.is_dir()),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    for p in alte[KEEP_BACKUPS:]:
        shutil.rmtree(p, ignore_errors=True)
    return ziel


def _bewahren() -> dict:
    return {rel: (BASE / rel).read_bytes() for rel in GESCHUETZTE_SCHLUESSEL
            if (BASE / rel).is_file()}


def _zurueckschreiben(bewahrt: dict) -> None:
    for rel, inhalt in bewahrt.items():
        ziel = BASE / rel
        if not ziel.is_file():
            ziel.parent.mkdir(parents=True, exist_ok=True)
            ziel.write_bytes(inhalt)


def _rechte() -> None:
    # Code gehoert root, nur data/ gehoert dr37 (siehe setup.sh).
    for name in MANAGED_DIRS + MANAGED_FILES + [SELF_FILE]:
        if (BASE / name).exists():
            run(["chown", "-R", "root:root", str(BASE / name)], timeout=60)
    for name in MANAGED_FILES + [SELF_FILE]:
        f = BASE / name
        if f.is_file() and f.suffix in (".sh", ".py"):
            f.chmod(0o755)


def austauschen(quelle: Path) -> bool:
    """Tauscht den Code gegen den aus `quelle`. Gibt zurueck, ob der Watcher sich geaendert hat."""
    bewahrt = _bewahren()
    for name in MANAGED_DIRS:
        if (quelle / name).is_dir():
            shutil.rmtree(BASE / name, ignore_errors=True)
            shutil.copytree(quelle / name, BASE / name)
    _zurueckschreiben(bewahrt)
    for name in MANAGED_FILES:
        if (quelle / name).is_file():
            shutil.copy2(quelle / name, BASE / name)
    selbst = False
    neu = quelle / SELF_FILE
    if neu.is_file():
        alt = (BASE / SELF_FILE).read_bytes() if (BASE / SELF_FILE).is_file() else b""
        if neu.read_bytes() != alt:
            shutil.copy2(neu, BASE / SELF_FILE)
            selbst = True
    _rechte()
    return selbst


def _abhaengigkeiten_und_start() -> None:
    res = run([str(VENV_PIP), "install", "-q", "-r",
               str(BASE / "backend" / "requirements.txt")], timeout=1200)
    if res.returncode != 0:
        raise RuntimeError(f"pip fehlgeschlagen: {res.stderr[-800:]}")
    # Eine neue Playwright-Fassung braucht ihren eigenen Chromium
    # (PLAYWRIGHT_BROWSERS_PATH setzt die Unit).
    res = run([str(VENV_PYTHON), "-m", "playwright", "install", "chromium"], timeout=1200)
    if res.returncode != 0:
        raise RuntimeError(f"Browser-Installation fehlgeschlagen: {res.stderr[-800:]}")
    res = run(["systemctl", "restart", SERVICE], timeout=120)
    if res.returncode != 0:
        raise RuntimeError(f"Neustart fehlgeschlagen: {res.stderr[-800:]}")


def aufraeumen() -> None:
    shutil.rmtree(SAFE_DIR, ignore_errors=True)
    INCOMING_ZIP.unlink(missing_ok=True)
    INCOMING_SIG.unlink(missing_ok=True)


# ---------------------------------------------------------------------
# Ablauf
# ---------------------------------------------------------------------
def do_update() -> dict:
    alt = installierte_version()
    st = {"state": "running", "current_version": alt,
          "started_at": datetime.now(timezone.utc).isoformat(), "log": []}
    write_status(st)
    # Auftrag verbraucht; unlink entfernt eine Verknuepfung, nicht ihr Ziel.
    try:
        STATUS_EINGANG.unlink()
    except OSError:
        pass

    sicherung = None
    selbst = False
    try:
        if not os.path.lexists(INCOMING_ZIP):
            raise PaketAbgewiesen("incoming.zip fehlt")

        # Zuerst in Sicherheit bringen; ab hier nur noch diese Kopie.
        shutil.rmtree(SAFE_DIR, ignore_errors=True)
        SAFE_DIR.mkdir(parents=True)
        os.chmod(SAFE_DIR, 0o700)
        zip_kopie, sig_kopie = SAFE_DIR / "paket.zip", SAFE_DIR / "paket.sig"
        ins_sichere_holen(INCOMING_ZIP, zip_kopie)
        if os.path.lexists(INCOMING_SIG):
            ins_sichere_holen(INCOMING_SIG, sig_kopie)

        schritt(st, "upd.log.check_sig")
        pruefe_signatur(zip_kopie, sig_kopie)

        schritt(st, "upd.log.unpack")
        arbeit = SAFE_DIR / "entpackt"
        arbeit.mkdir()
        try:
            with zipfile.ZipFile(zip_kopie) as zf:
                sicher_auspacken(zf, arbeit)
        except zipfile.BadZipFile:
            raise PaketAbgewiesen("Keine gueltige ZIP-Datei")
        root = paket_wurzel(arbeit)
        pruefe_aufbau(root)
        pruefe_schluessel(root)
        neu = (root / "backend" / "VERSION").read_text(encoding="utf-8").strip()
        schritt(st, "upd.log.new_version", version=neu)
        pruefe_kein_rueckschritt(neu)

        tag = datetime.now().strftime("%Y%m%d-%H%M%S")
        schritt(st, "upd.log.backup", ordner=tag)
        sicherung = sichern(tag)

        schritt(st, "upd.log.swap")
        selbst = austauschen(root)

        schritt(st, "upd.log.restart")
        _abhaengigkeiten_und_start()

        schritt(st, "upd.log.health")
        if not warte_auf(neu):
            raise RuntimeError("Das Backend meldet sich nach dem Neustart nicht "
                               f"mit Fassung {neu}.")

        st["state"] = "success"
        st["new_version"] = neu
        schritt(st, "upd.log.success")

    except Exception as exc:  # noqa: BLE001
        schritt(st, "upd.log.error", fehler=str(exc))
        st["state"] = "error"
        if sicherung is not None:
            schritt(st, "upd.log.rollback")
            try:
                austauschen(sicherung)
                _abhaengigkeiten_und_start()
                if warte_auf(alt):
                    st["state"] = "rolled_back"
                    schritt(st, "upd.log.rollback_ok")
                else:
                    schritt(st, "upd.log.rollback_no_health")
            except Exception as rexc:  # noqa: BLE001
                schritt(st, "upd.log.rollback_failed", fehler=str(rexc))
            selbst = False

    st["finished_at"] = datetime.now(timezone.utc).isoformat()
    write_status(st)
    # Vor einem moeglichen Neustart des Watchers aufraeumen - danach laeuft nichts mehr.
    aufraeumen()
    if selbst:
        run(["systemctl", "restart", WATCHER_SERVICE], timeout=30)
    return st


def main() -> None:
    if os.geteuid() != 0:
        print("Muss als root laufen", file=sys.stderr)
        sys.exit(1)
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log(f"gestartet, beobachtet {STATUS_EINGANG}")
    while True:
        try:
            if auftrag_liegt_vor():
                log("Update angefordert")
                do_update()
        except Exception as exc:  # noqa: BLE001
            log(f"Fehler: {exc}")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
