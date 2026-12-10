#!/usr/bin/env python3
"""
DR-37 - Update-Pakete signieren. Nur fuer den Herausgeber, auf seinem
eigenen Rechner. Gehoert nicht auf den Server und nicht ins Paket.

    python tools/release-signieren.py --init
    python tools/release-signieren.py dist/dr37_v0.1.0.zip
    python tools/release-signieren.py --pruefen dist/dr37_v0.1.0.zip
    python tools/release-signieren.py --sicherung
    python tools/release-signieren.py --sicherung-pruefen sicherung.txt
    python tools/release-signieren.py --schluessel-pruefen
    python tools/release-signieren.py --verschluesseln

Wer mit diesem Schluessel signieren kann, fuehrt Code als root auf jeder Installation aus
(der Watcher packt das Paket als root aus). Privat unter
~/.dr37/release-privat.pem (verschluesselt), oeffentlich in
backend/release_key.pub. Signiert wird der SHA-256 des Pakets als
Hexzeichenkette (Ed25519), genau wie backend/release_sig.py prueft.

build_release.py baut und signiert in einem Schritt; dieses Werkzeug ist
fuer --init, die Sicherung und das Nachsignieren.
"""
import argparse
import base64
import hashlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
except ImportError:
    sys.exit("Es fehlt die Bibliothek 'cryptography'.\n    pip install cryptography")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import schluessel  # noqa: E402

HOME = Path(os.environ.get("DR37_SCHLUESSEL_HOME", Path.home() / ".dr37"))
PRIVAT = HOME / "release-privat.pem"
# Ueber diese Variable reicht build_release.py die einmal erfragte
# Passphrase weiter. Nicht von Hand setzen.
UMGEBUNG = "DR37_RELEASE_PASSPHRASE"
ZWECK = "fuer den Signaturschluessel"

PROJEKT = Path(__file__).resolve().parent.parent
OEFFENTLICH = PROJEKT / "backend" / "release_key.pub"


def _b64(roh: bytes) -> str:
    return base64.urlsafe_b64encode(roh).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def pruefsumme(pfad: Path) -> str:
    h = hashlib.sha256()
    with open(pfad, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def init():
    if PRIVAT.is_file():
        sys.exit(f"Es gibt bereits einen privaten Signaturschluessel:\n    {PRIVAT}\n"
                 f"Er wird nicht ueberschrieben.")
    if OEFFENTLICH.is_file():
        sys.exit(f"Es gibt bereits einen ausgelieferten oeffentlichen Signaturschluessel:\n"
                 f"    {OEFFENTLICH}\n"
                 f"Er wird nicht ueberschrieben - signierte Pakete liessen sich sonst\n"
                 f"nirgends mehr einspielen.")
    privat = Ed25519PrivateKey.generate()
    print(f"Der Schluessel wird mit einer Passphrase geschuetzt "
          f"(mehrere zufaellige Woerter, mindestens {schluessel.MIN_LEN} Zeichen).")
    pw = schluessel.passphrase_fragen(ZWECK, bestaetigen=True)
    schluessel.schluessel_schreiben(PRIVAT, schluessel.als_pem(privat, pw))
    roh = privat.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    OEFFENTLICH.parent.mkdir(parents=True, exist_ok=True)
    with open(OEFFENTLICH, "w", encoding="ascii", newline="\n") as fh:
        fh.write(_b64(roh) + "\n")
    print(f"""
Signaturschluessel erzeugt.

  Privat:      {PRIVAT}
  Oeffentlich: {OEFFENTLICH}   (ins Repository einchecken)

Diesen Schluessel sichern:
Passwortmanager, Papier (--sicherung), verschluesselt ausser Haus. Nicht auf
dem DR-37-Server, nicht im Homelab-Backup, nie in ein Git-Repository.""")


def signieren(pfad: Path):
    pfad = Path(pfad)
    if not pfad.is_file():
        sys.exit(f"Datei nicht gefunden: {pfad}")
    if not PRIVAT.is_file():
        sys.exit(f"Kein privater Signaturschluessel unter {PRIVAT}.\n"
                 f"Erst erzeugen:  python tools/release-signieren.py --init")
    privat = schluessel.laden(PRIVAT, UMGEBUNG, ZWECK)
    summe = pruefsumme(pfad)
    sig = _b64(privat.sign(summe.encode("ascii")))
    sig_datei = pfad.with_name(pfad.name + ".sig")
    with open(sig_datei, "w", encoding="ascii", newline="\n") as fh:
        fh.write(sig + "\n")
    with open(pfad.with_name(pfad.name + ".sha256"), "w", encoding="ascii", newline="\n") as fh:
        fh.write(f"{summe}  {pfad.name}\n")
    print(f"  Paket:    {pfad.name}\n  SHA-256:  {summe}\n  Signatur: {sig_datei.name}")


def pruefen(pfad: Path):
    pfad = Path(pfad)
    sig_datei = pfad.with_name(pfad.name + ".sig")
    if not pfad.is_file() or not sig_datei.is_file():
        sys.exit(f"Paket oder Signatur fehlt: {pfad}, {sig_datei}")
    if not OEFFENTLICH.is_file():
        sys.exit(f"Kein oeffentlicher Signaturschluessel unter {OEFFENTLICH}.")
    pub = Ed25519PublicKey.from_public_bytes(_unb64(OEFFENTLICH.read_text(encoding="ascii").strip()))
    summe = pruefsumme(pfad)
    try:
        pub.verify(_unb64(sig_datei.read_text(encoding="ascii").strip()), summe.encode("ascii"))
    except (InvalidSignature, ValueError):
        sys.exit("Die Signatur passt NICHT zu diesem Paket.")
    print(f"  {pfad.name}\n  SHA-256: {summe}\n  Signatur passt zum ausgelieferten oeffentlichen Schluessel.")


def sicherung():
    """Druckfreundlich und ENTSCHLUESSELT - der Zettel gehoert in den Safe."""
    if not PRIVAT.is_file():
        sys.exit(f"Kein privater Signaturschluessel unter {PRIVAT}.")
    roh = schluessel.als_pem(schluessel.laden(PRIVAT, UMGEBUNG, ZWECK)).decode("ascii")
    print("=" * 68)
    print("DR-37 - PRIVATER SIGNATURSCHLUESSEL")
    print("Erstellt am", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    print("Wer diesen Schluessel hat, kann Pakete signieren, die als root ausgepackt werden.")
    print("=" * 68)
    print()
    print(roh.rstrip())
    print()
    print(f"Pruefsumme (SHA-256, erste 16 Zeichen): {hashlib.sha256(roh.encode('ascii')).hexdigest()[:16]}")
    print("Das Terminalfenster danach schliessen.")
    print("=" * 68)


def sicherung_pruefen(pfad: str):
    """Passt eine Papier- oder Dateisicherung zum ausgelieferten release_key.pub?"""
    text = Path(pfad).read_text(encoding="utf-8", errors="replace")
    a, e = text.find("-----BEGIN PRIVATE KEY-----"), text.find("-----END PRIVATE KEY-----")
    if a < 0 or e < 0:
        sys.exit("In der Datei steht kein privater Schluessel (-----BEGIN PRIVATE KEY-----).")
    pem = text[a:e + len("-----END PRIVATE KEY-----")] + "\n"
    try:
        privat = serialization.load_pem_private_key(pem.encode("ascii"), password=None)
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"Der Schluessel laesst sich nicht lesen: {exc}")
    if not OEFFENTLICH.is_file():
        sys.exit(f"Kein oeffentlicher Signaturschluessel unter {OEFFENTLICH} zum Vergleich.")
    pub = Ed25519PublicKey.from_public_bytes(_unb64(OEFFENTLICH.read_text(encoding="ascii").strip()))
    probe = b"probe"
    try:
        pub.verify(privat.sign(probe), probe)
    except InvalidSignature:
        sys.exit("Die Sicherung passt NICHT zum ausgelieferten oeffentlichen Signaturschluessel.")
    print("Die Sicherung ist vollstaendig und passt zum ausgelieferten oeffentlichen Signaturschluessel.")


def main():
    p = argparse.ArgumentParser(description="DR-37 Update-Pakete signieren.",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("paket", nargs="?", help="ZIP-Datei, die signiert wird")
    p.add_argument("--init", action="store_true", help="Schluesselpaar erzeugen (einmalig)")
    p.add_argument("--pruefen", metavar="ZIP", help="vorhandene Signatur gegenpruefen")
    p.add_argument("--sicherung", action="store_true", help="privaten Schluessel druckfreundlich ausgeben")
    p.add_argument("--sicherung-pruefen", metavar="DATEI", dest="sicherung_pruefen",
                   help="Sicherung gegen den oeffentlichen Schluessel pruefen")
    p.add_argument("--schluessel-pruefen", action="store_true", dest="schluessel_pruefen",
                   help="nur pruefen, ob sich der Schluessel mit der Passphrase oeffnen laesst")
    p.add_argument("--verschluesseln", action="store_true", help="Passphrase setzen oder wechseln")
    a = p.parse_args()
    if a.init:
        return init()
    if a.verschluesseln:
        return schluessel.verschluesseln(PRIVAT, UMGEBUNG, ZWECK, "Der Signaturschluessel")
    if a.schluessel_pruefen:
        schluessel.laden(PRIVAT, UMGEBUNG, ZWECK)
        return print("Der Signaturschluessel laesst sich oeffnen.")
    if a.sicherung:
        return sicherung()
    if a.sicherung_pruefen:
        return sicherung_pruefen(a.sicherung_pruefen)
    if a.pruefen:
        return pruefen(Path(a.pruefen))
    if a.paket:
        return signieren(Path(a.paket))
    p.print_help()
    sys.exit(1)


if __name__ == "__main__":
    main()
