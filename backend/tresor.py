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
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# Neue Werte: Praefix "v2:" und ein per HKDF abgeleiteter Schluessel.
# Aeltere Werte (ohne Praefix, Schluessel = SHA-256) bleiben lesbar und
# werden beim naechsten Speichern im neuen Format abgelegt.
V2 = "v2:"
_INFO = b"dr37-tresor-v2"


class TresorFehler(Exception):
    """Schluessel fehlt, ist falsch, oder der Wert wurde veraendert."""


def _roh() -> str:
    roh = os.environ.get("DR37_SECRET_KEY", "")
    if not roh:
        raise TresorFehler("kein Schluessel gesetzt")
    return roh


def _fernet() -> Fernet:
    """Neues Format: beliebig langer Text -> 32 Byte per HKDF-SHA256."""
    schluessel = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO).derive(_roh().encode())
    return Fernet(base64.urlsafe_b64encode(schluessel))


def _fernet_alt() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(_roh().encode()).digest()))


def bereit() -> bool:
    return bool(os.environ.get("DR37_SECRET_KEY", ""))


def verschluesseln(klartext: str) -> str:
    return V2 + _fernet().encrypt(klartext.encode("utf-8")).decode("ascii")


def entschluesseln(geheim: str) -> str:
    try:
        if geheim.startswith(V2):
            return _fernet().decrypt(geheim[len(V2):].encode("ascii")).decode("utf-8")
        return _fernet_alt().decrypt(geheim.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as e:
        raise TresorFehler("Wert nicht lesbar") from e
