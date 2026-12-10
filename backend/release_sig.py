"""
DR-37 - Signatur der Update-Pakete.

Ein Update-Paket wird vom Watcher als root ausgepackt. Ein untergeschobenes
Paket waere damit Codeausfuehrung als root. Deshalb wird vor dem Auspacken
geprueft, ob es vom Herausgeber stammt: Ed25519 ueber den SHA-256 des Pakets.
Signiert wird mit build_release.py auf dem Signierrechner.

Fehlt release_key.pub, wird abgewiesen (fail closed). Ein selbst gebauter
Stand ohne Schluessel braucht die ausdrueckliche Freigabe durch root:
die Datei state/allow_unsigned. Liegt der Schluessel vor, ist die
Signatur immer Pflicht, auch mit Freigabe.

Wird vom Watcher mit dem System-Python geladen (python3-cryptography),
darf also nichts aus dem venv importieren.
"""
import base64
import hashlib
from pathlib import Path
from typing import Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PUB_DATEI = Path(__file__).resolve().parent / "release_key.pub"


class SignaturFehler(ValueError):
    """Ein Paket, das nicht angenommen werden darf."""


def zwang() -> bool:
    return PUB_DATEI.is_file()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def pruefsumme(daten: bytes) -> str:
    return hashlib.sha256(daten).hexdigest()


def pruefen(paket: bytes, signatur: Optional[str], unsigniert_erlaubt: bool = False) -> None:
    """Wirft SignaturFehler, wenn das Paket nicht vom Herausgeber stammt."""
    if not zwang():
        if unsigniert_erlaubt:
            return
        raise SignaturFehler(
            "Auf diesem System ist kein Signaturschluessel (release_key.pub) "
            "hinterlegt. Ohne ihn wird kein Paket eingespielt. Fuer einen selbst "
            "gebauten Stand kann root das ausdruecklich erlauben: "
            "touch /opt/dr37/state/allow_unsigned")
    try:
        pub = Ed25519PublicKey.from_public_bytes(
            _unb64(PUB_DATEI.read_text(encoding="ascii").strip()))
    except Exception:  # noqa: BLE001
        raise SignaturFehler(
            "Der ausgelieferte Signaturschluessel ist unlesbar. Ohne ihn kann "
            "kein Update geprueft und deshalb keines eingespielt werden.")

    signatur = (signatur or "").strip()
    if not signatur:
        raise SignaturFehler(
            "Zu diesem Paket fehlt die Signatur (Datei mit der Endung .sig).")
    try:
        roh = _unb64(signatur)
    except Exception:  # noqa: BLE001
        raise SignaturFehler("Die Signatur ist beschaedigt.")
    try:
        pub.verify(roh, pruefsumme(paket).encode("ascii"))
    except InvalidSignature:
        raise SignaturFehler(
            "Die Signatur passt nicht zu diesem Paket. Es wurde veraendert "
            "oder stammt nicht vom Herausgeber.")
    except Exception:  # noqa: BLE001
        raise SignaturFehler("Die Signatur laesst sich nicht pruefen.")
