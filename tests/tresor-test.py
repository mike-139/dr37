"""DR-37 - Tresor: verschluesselt, manipulationssicher, ohne Klartext-Rueckfall."""
import base64
import os

import pytest

import hilfe


def test_hin_und_zurueck():
    import tresor
    geheim = tresor.verschluesseln("s3cr3t-Passwort")
    assert "s3cr3t" not in geheim
    assert tresor.entschluesseln(geheim) == "s3cr3t-Passwort"


def test_manipulation_erkannt():
    import tresor
    geheim = tresor.verschluesseln("abc")
    kaputt = geheim[:-5] + ("A" if geheim[-5] != "A" else "B") + geheim[-4:]
    with pytest.raises(tresor.TresorFehler):
        tresor.entschluesseln(kaputt)


def test_falscher_schluessel(monkeypatch):
    import tresor
    geheim = tresor.verschluesseln("abc")
    monkeypatch.setenv("DR37_SECRET_KEY", base64.urlsafe_b64encode(os.urandom(32)).decode())
    with pytest.raises(tresor.TresorFehler):
        tresor.entschluesseln(geheim)


def test_ohne_schluessel_kein_klartext(monkeypatch):
    import tresor
    monkeypatch.setenv("DR37_SECRET_KEY", "")
    assert tresor.bereit() is False
    with pytest.raises(tresor.TresorFehler):
        tresor.verschluesseln("abc")


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
