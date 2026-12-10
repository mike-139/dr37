"""
DR-37 - gemeinsame Vorbereitung der Pruefreihen.

Jede Reihe bekommt ein eigenes temporaeres Datenverzeichnis und einen
eigenen Schluessel. Die Produktivdaten werden nie angefasst.
"""
import base64
import os
import sys
import tempfile
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WURZEL / "backend"))

_tmp = Path(tempfile.mkdtemp(prefix="dr37-test-"))
os.environ.setdefault("DR37_DATA", str(_tmp))
# Kein Hintergrund-Planer in den Reihen: er wuerde echte Adressen abrufen.
os.environ.setdefault("DR37_PLANER", "0")
os.environ.setdefault("DR37_ERLAUBE_PRIVATE_ZIELE", "1")
os.environ.setdefault("DR37_DB", f"sqlite:///{_tmp / 'dr37.db'}")
os.environ.setdefault("DR37_SECRET_KEY", base64.urlsafe_b64encode(os.urandom(32)).decode())


def ausfuehren(datei: str) -> None:
    """Reihe mit pytest ausfuehren und den Rueckgabewert weiterreichen."""
    import pytest
    raise SystemExit(pytest.main([datei, "-q", "-p", "no:cacheprovider"]))


def testschluessel(privat_pfad, pub_pfad) -> None:
    """Ed25519-Paar fuer Pruefreihen: PKCS8-PEM ohne Passphrase, oeffentlicher Teil base64url."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import (
        Encoding, NoEncryption, PrivateFormat, PublicFormat)
    k = Ed25519PrivateKey.generate()
    Path(privat_pfad).write_bytes(k.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    roh = k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    Path(pub_pfad).write_text(base64.urlsafe_b64encode(roh).decode().rstrip("=") + "\n")


def _scrypt_klein() -> None:
    """Die echten scrypt-Werte kosten je Pruefung rund 0,4 s und 128 MiB - in den Reihen klein."""
    import konto
    konto.SCRYPT_N, konto.SCRYPT_R, konto.SCRYPT_P = 2 ** 10, 8, 1


def _ohne_netz_fuer_systeminfo() -> None:
    """Die Reihen fragen nie beim echten Chrome-Dienst nach."""
    import systeminfo
    systeminfo._abrufen = lambda: "{}"


_scrypt_klein()
_ohne_netz_fuer_systeminfo()
