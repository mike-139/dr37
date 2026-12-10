"""
DR-37 - Tresor fuer Zugangsdaten.

Fernet (AES-128-CBC mit HMAC-SHA256): verschluesselt und erkennt jede
Veraenderung. Ohne Klartext-Rueckfall - fehlt der Schluessel, wird nichts gespeichert.

Der Schluessel kommt aus DR37_SECRET_KEY (gesetzt ueber
/etc/dr37/backend.env). Er wird bei jedem Aufruf neu gelesen, damit ein
Schluesselwechsel ohne Neustart des Moduls wirkt.
"""
import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken


class TresorFehler(Exception):
    """Schluessel fehlt, ist falsch, oder der Wert wurde veraendert."""


def _fernet() -> Fernet:
    roh = os.environ.get("DR37_SECRET_KEY", "")
    if not roh:
        raise TresorFehler("kein Schluessel gesetzt")
    # Beliebig langer Text -> genau 32 Byte, wie Fernet sie verlangt.
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(roh.encode()).digest()))


def bereit() -> bool:
    return bool(os.environ.get("DR37_SECRET_KEY", ""))


def verschluesseln(klartext: str) -> str:
    return _fernet().encrypt(klartext.encode("utf-8")).decode("ascii")


def entschluesseln(geheim: str) -> str:
    try:
        return _fernet().decrypt(geheim.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as e:
        raise TresorFehler("Wert nicht lesbar") from e
