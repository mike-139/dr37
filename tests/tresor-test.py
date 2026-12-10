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




def test_neues_format_hat_praefix_und_anderen_schluessel():
    import tresor
    g = tresor.verschluesseln("abc")
    assert g.startswith("v2:")
    # Mit dem frueheren Verfahren (SHA-256 statt HKDF) laesst es sich nicht lesen
    from cryptography.fernet import InvalidToken
    with pytest.raises(InvalidToken):
        tresor._fernet_alt().decrypt(g[3:].encode())


def test_altes_format_bleibt_lesbar():
    import tresor
    alt = tresor._fernet_alt().encrypt("altes-passwort".encode()).decode()
    assert not alt.startswith("v2:")
    assert tresor.entschluesseln(alt) == "altes-passwort"


def test_manipuliertes_praefix():
    import tresor
    g = tresor.verschluesseln("abc")
    with pytest.raises(tresor.TresorFehler):
        tresor.entschluesseln("v2:" + g[3:][:-4] + "AAAA")
    with pytest.raises(tresor.TresorFehler):
        tresor.entschluesseln(g[3:])      # v2-Token ohne Praefix = altes Verfahren, falscher Schluessel


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
