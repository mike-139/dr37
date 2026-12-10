#!/usr/bin/env python3
"""
DR-37 - Update-Paket bauen und signieren.

Laeuft nur auf dem Rechner des Herausgebers. Dort liegt der private
Release-Schluessel (~/.dr37/release-privat.pem, verschluesselt), sonst
nirgends. Einmalig anlegen: python tools/release-signieren.py --init

  python build_release.py [zielordner]
      dr37_v<VERSION>.zip und .zip.sig bauen (fragt einmal die Passphrase)
  python build_release.py --unsigniert [zielordner]
      nur zum Ausprobieren; eine Installation mit release_key.pub nimmt es nicht an

Ins Paket kommt nur, was git verwaltet - nie tools/, nie Schluessel.
Signiert wird der SHA-256 des Pakets als Hexzeichenkette (Ed25519),
genau so, wie backend/release_sig.py ihn prueft.
"""
import base64
import hashlib
import os
import sys
import zipfile
from pathlib import Path
from typing import Optional


WURZEL = Path(__file__).resolve().parent

# Was zum Betrieb gehoert. Dieselben Namen verwaltet update_watcher.py.
VERZEICHNISSE = ["backend", "frontend", "rezepte"]
DATEIEN = ["setup.sh", "update_watcher.py", "README.md", "LICENSE"]

# Nie ins Paket: Laufzeitreste und alles, was nach Geheimnis aussieht.
_AUSGESCHLOSSEN_TEILE = {"__pycache__", ".pytest_cache"}
_AUSGESCHLOSSEN_ENDUNGEN = (".pyc", ".pyo", ".key", ".db", ".db-wal", ".db-shm")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _werkzeug():
    sys.path.insert(0, str(WURZEL / "tools"))
    import schluessel
    return schluessel


PRIVAT = Path(os.environ.get("DR37_SCHLUESSEL_HOME", Path.home() / ".dr37")) / "release-privat.pem"
UMGEBUNG = "DR37_RELEASE_PASSPHRASE"


def signieren(paket: bytes, privat: Path) -> str:
    k = _werkzeug().laden(Path(privat), UMGEBUNG, "fuer den Signaturschluessel")
    return _b64(k.sign(hashlib.sha256(paket).hexdigest().encode("ascii")))


def _gehoert_rein(pfad: Path) -> bool:
    if any(t in _AUSGESCHLOSSEN_TEILE for t in pfad.parts):
        return False
    return not pfad.name.endswith(_AUSGESCHLOSSEN_ENDUNGEN)


def eingecheckt(wurzel: Path) -> list[str]:
    """
    Nur was git verwaltet. Ein im Arbeitsbaum liegengebliebener privater
    Schluessel oder eine Notiz wandert so nie ins Paket.
    """
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(wurzel), "ls-files", "-z"],
                           capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit(f"{wurzel} ist kein git-Arbeitsbaum - Paket wird nicht gebaut.")
    return sorted(x for x in r.stdout.decode().split("\0") if x)


def bauen(ziel: Path, privat: Optional[Path], version: Optional[str] = None,
          wurzel: Path = WURZEL) -> tuple[Path, Optional[Path]]:
    """
    Baut das Paket. `version` ueberschreibt backend/VERSION im Paket, ohne
    die Datei im Quellbaum anzufassen.
    """
    version = (version or (wurzel / "backend/VERSION").read_text().strip())
    ziel = Path(ziel)
    ziel.mkdir(parents=True, exist_ok=True)
    zipdatei = ziel / f"dr37_v{version}.zip"

    with zipfile.ZipFile(zipdatei, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in eingecheckt(wurzel):
            if rel == "backend/VERSION" or not _gehoert_rein(Path(rel)):
                continue
            if rel in DATEIEN or rel.split("/", 1)[0] in VERZEICHNISSE:
                datei = wurzel / rel
                if datei.is_file():
                    zf.write(datei, rel)
        zf.writestr("backend/VERSION", version + "\n")

    sig = None
    if privat:
        sig = ziel / (zipdatei.name + ".sig")
        sig.write_text(signieren(zipdatei.read_bytes(), privat) + "\n", encoding="ascii")
    return zipdatei, sig


def main(argv: list[str]) -> int:
    unsigniert = "--unsigniert" in argv
    rest = [x for x in argv if x != "--unsigniert"]
    if any(x.startswith("-") for x in rest):
        print(__doc__)
        return 2
    ziel = Path(rest[0]) if rest else WURZEL / "dist"
    if not unsigniert and not PRIVAT.is_file():
        print(f"Kein Signaturschluessel unter {PRIVAT}.\n"
              f"Einmalig anlegen: python tools/release-signieren.py --init")
        return 1
    zipdatei, sig = bauen(ziel, None if unsigniert else PRIVAT)
    print(zipdatei)
    if sig:
        print(sig)
    print("SHA-256:", hashlib.sha256(zipdatei.read_bytes()).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
