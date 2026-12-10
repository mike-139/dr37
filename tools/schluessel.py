"""
DR-37 - private Schluesseldateien des Herausgebers schuetzen.

Genutzt von tools/release-signieren.py:

    ~/.dr37/release-privat.pem   signiert Update-Pakete (Code als root auf der Installation)

Er liegt von Anfang an verschluesselt auf der Platte. PKCS8 mit BestAvailableEncryption allein nimmt PBKDF2 mit nur
2048 Durchlaeufen; eine menschliche Passphrase faellt damit auf einer
Grafikkarte schnell. Deshalb wird nicht die Passphrase selbst, sondern
eine daraus mit scrypt abgeleitete als Behaelterpasswort verwendet:

    abgeleitet = base64url( scrypt(passphrase, salt, N=2^14, r=8, p=5) )

Die Parameter stehen in einer Kommentarzeile vor dem PEM-Block, damit der
Schluessel auch ohne dieses Werkzeug zu retten ist:

    # DR-37 scrypt n=16384 r=8 p=5 salt=<hex>
    -----BEGIN ENCRYPTED PRIVATE KEY-----

Schutz gilt der ruhenden Datei (gestohlenes Notebook, abgeflossene
Sicherung), nicht gegen Schadsoftware, die waehrend des Signierens
mitlaeuft.
"""
import base64
import getpass
import hashlib
import os
import secrets
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 5
SCRYPT_MAXMEM = 256 * 1024 * 1024
KOPF_VORSATZ = "# DR-37 scrypt "

# Laenge statt Zeichenklassen: mehrere zufaellige Woerter.
MIN_LEN = 12


def ist_verschluesselt(roh: bytes) -> bool:
    return b"ENCRYPTED PRIVATE KEY" in roh


def _kopfzeile_lesen(roh: bytes) -> dict:
    erste = roh.split(b"\n", 1)[0].decode("ascii", "replace")
    if not erste.startswith(KOPF_VORSATZ):
        return {}
    werte = {}
    for stueck in erste[len(KOPF_VORSATZ):].split():
        if "=" in stueck:
            name, wert = stueck.split("=", 1)
            werte[name] = wert
    return werte


def _ableiten(passphrase: bytes, salt: bytes, n: int, r: int, p: int) -> bytes:
    return base64.urlsafe_b64encode(hashlib.scrypt(
        passphrase, salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM, dklen=32))


def _kopf_pruefen(kopf: dict, pfad=None):
    """Verstaendliche Meldung statt Rueckverfolgung, wenn die Kopfzeile beschaedigt ist."""
    wo = f"\n    {pfad}" if pfad else ""
    for name in ("n", "r", "p", "salt"):
        if name not in kopf:
            sys.exit(f"Die Kopfzeile der Schluesseldatei ist unvollstaendig - '{name}' fehlt.{wo}\n"
                     f"Erwartet: {KOPF_VORSATZ}n=16384 r=8 p=5 salt=<32 Hexzeichen>\n"
                     f"Ist sie verloren, hilft die Papiersicherung (--sicherung).")
    try:
        n, r, p = int(kopf["n"]), int(kopf["r"]), int(kopf["p"])
    except ValueError:
        sys.exit(f"Die Kopfzeile enthaelt keine Zahlen fuer n, r, p.{wo}")
    if n < 2 ** 10 or n > 2 ** 20 or n & (n - 1):
        sys.exit(f"Unbrauchbares n in der Kopfzeile: {n}.{wo}")
    if not (1 <= r <= 64) or not (1 <= p <= 64):
        sys.exit(f"Unbrauchbares r/p in der Kopfzeile: r={r}, p={p}.{wo}")
    try:
        salt = bytes.fromhex(kopf["salt"])
    except ValueError:
        sys.exit(f"Das Salz in der Kopfzeile ist keine Hexzahl.{wo}")
    if not 8 <= len(salt) <= 64:
        sys.exit(f"Das Salz in der Kopfzeile hat eine unbrauchbare Laenge.{wo}")
    return salt, n, r, p


def behaelter_passwort(roh: bytes, passphrase: bytes, pfad=None) -> bytes:
    kopf = _kopfzeile_lesen(roh)
    if not kopf:
        return passphrase
    salt, n, r, p = _kopf_pruefen(kopf, pfad)
    return _ableiten(passphrase, salt, n, r, p)


def _tastatur_da() -> bool:
    """
    Sitzt jemand an einer Tastatur? Unter Windows meldet isatty() auch fuer
    NUL wahr; GetConsoleMode gelingt nur an einer echten Konsole.
    """
    if os.name != "nt":
        return sys.stdin.isatty()
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        modus = wintypes.DWORD()
        return bool(k32.GetConsoleMode(k32.GetStdHandle(-10), ctypes.byref(modus)))
    except Exception:  # noqa: BLE001
        return sys.stdin.isatty()


def _eingabe(text: str) -> str:
    if not _tastatur_da():
        sys.exit("Hier wird eine Passphrase gebraucht, aber es sitzt niemand an der "
                 "Tastatur (kein Terminal). In Git Bash ggf. 'winpty' voranstellen "
                 "oder PowerShell nehmen.")
    return getpass.getpass(text)


def passphrase_fragen(zweck: str, bestaetigen: bool = False) -> bytes:
    while True:
        eins = _eingabe(f"Passphrase {zweck}: ").encode("utf-8")
        if not bestaetigen:
            return eins
        if len(eins) < MIN_LEN:
            print(f"Zu kurz. Mindestens {MIN_LEN} Zeichen - besser mehrere zufaellige Woerter.")
            continue
        if _eingabe("Noch einmal: ").encode("utf-8") != eins:
            print("Die beiden Eingaben sind nicht gleich.")
            continue
        return eins


def passphrase_holen(umgebung: str, zweck: str) -> bytes:
    """
    Erst die Umgebung, dann die Tastatur. Die Umgebungsvariable ist der Weg,
    auf dem build_release.py die einmal erfragte Passphrase weiterreicht -
    nicht zum Setzen von Hand (sonst steht sie in der Shell-Historie).
    """
    aus_umgebung = os.environ.get(umgebung)
    if aus_umgebung:
        return aus_umgebung.encode("utf-8")
    return passphrase_fragen(zweck)


def schluessel_schreiben(ziel: Path, pem: bytes, ersetzen: bool = False):
    """
    Mit 0600 von Anfang an anlegen (O_EXCL: nie ueberschreiben). Beim
    Ersetzen ueber eine Nebendatei, die erst danach umbenannt wird.
    """
    ziel = Path(ziel)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(ziel.parent, 0o700)
    except OSError:
        pass                                    # unter Windows wirkungslos
    if ersetzen:
        neben = ziel.with_name(ziel.name + ".neu")
        neben.unlink(missing_ok=True)
        fd = os.open(neben, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(pem)
        os.replace(neben, ziel)
        return
    fd = os.open(ziel, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)


def laden(pfad: Path, umgebung: str, zweck: str):
    """Privaten Schluessel lesen, verschluesselt oder nicht."""
    roh = Path(pfad).read_bytes()
    if not ist_verschluesselt(roh):
        return serialization.load_pem_private_key(roh, password=None)
    pw = behaelter_passwort(roh, passphrase_holen(umgebung, zweck), pfad)
    try:
        return serialization.load_pem_private_key(roh, password=pw)
    except ValueError:
        sys.exit("Die Passphrase passt nicht zu dieser Schluesseldatei.")


def als_pem(privat, passphrase: bytes = None) -> bytes:
    """PKCS8-PEM, mit Passphrase samt Kommentarzeile und frischem Salz."""
    if not passphrase:
        return privat.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
    salt = secrets.token_bytes(16)
    abgeleitet = _ableiten(passphrase, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    pem = privat.private_bytes(serialization.Encoding.PEM,
                               serialization.PrivateFormat.PKCS8,
                               serialization.BestAvailableEncryption(abgeleitet))
    kopf = (f"{KOPF_VORSATZ}n={SCRYPT_N} r={SCRYPT_R} p={SCRYPT_P} "
            f"salt={salt.hex()}\n").encode("ascii")
    return kopf + pem


def verschluesseln(pfad: Path, umgebung: str, zweck: str, name: str):
    """
    Passphrase setzen oder wechseln: erst laden, neue zweimal fragen, in
    eine Nebendatei schreiben, Gegenprobe, dann erst umbenennen.
    """
    pfad = Path(pfad)
    if not pfad.is_file():
        sys.exit(f"Keine Schluesseldatei unter {pfad}.")
    stand = "bereits verschluesselt" if ist_verschluesselt(pfad.read_bytes()) else "UNVERSCHLUESSELT"
    print(f"{name} - Datei {pfad} ({stand}).")
    print("Vorher sichern. Ist die Passphrase weg, ist der Schluessel weg.\n")
    privat = laden(pfad, umgebung, f"({zweck}, die BISHERIGE)")
    neu = passphrase_fragen(f"({zweck}, die NEUE)", bestaetigen=True)
    schluessel_schreiben(pfad, als_pem(privat, neu), ersetzen=True)
    roh = pfad.read_bytes()
    try:
        serialization.load_pem_private_key(roh, password=behaelter_passwort(roh, neu, pfad))
    except ValueError:
        sys.exit("Die neu geschriebene Datei laesst sich nicht oeffnen. Sicherung einspielen.")
    print(f"\n{name} ist jetzt mit der neuen Passphrase verschluesselt.")
    print("Die Passphrase gehoert dorthin, wo auch der Schluessel gesichert ist.")
