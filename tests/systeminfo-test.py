"""DR-37 - Versionsanzeige und Hinweis auf veralteten Chromium."""
import json

import pytest

import hilfe  # noqa: F401
import systeminfo


@pytest.fixture(autouse=True)
def sauber(monkeypatch):
    systeminfo.cache_leeren()
    monkeypatch.setattr(systeminfo, "_abrufen", None)
    yield
    systeminfo.cache_leeren()


def test_beide_antwortformen():
    neu = json.dumps({"timestamp": "x", "channels": {"Stable": {"channel": "Stable", "version": "160.0.8195.19"}}})
    kurz = json.dumps({"Stable": "160.0.8195.19", "Beta": "161.0.1.0"})
    assert systeminfo.stable_aus_antwort(neu) == "160.0.8195.19"
    assert systeminfo.stable_aus_antwort(kurz) == "160.0.8195.19"


@pytest.mark.parametrize("schlecht", ["{}", '{"Stable": 5}', '{"Stable": "abc"}', '{"channels": {}}'])
def test_unerwartete_antwort(schlecht):
    assert systeminfo.stable_aus_antwort(schlecht) is None


def test_vergleich():
    assert systeminfo.veraltet("159.0.8154.6", "160.0.8195.19")
    assert systeminfo.veraltet("160.0.8100.1", "160.0.8195.19")
    assert not systeminfo.veraltet("160.0.8195.19", "160.0.8195.19")
    assert not systeminfo.veraltet("161.0.1.0", "160.0.8195.19")
    assert not systeminfo.veraltet(None, "160.0.8195.19")
    assert not systeminfo.veraltet("159.0.1.0", None)


def test_ohne_netz_kein_hinweis_und_kein_fehler(monkeypatch):
    def kaputt():
        raise OSError("kein Netz")
    monkeypatch.setattr(systeminfo, "_abrufen", kaputt)
    assert systeminfo.chrome_stable() is None
    assert systeminfo.stand()["chromium_veraltet"] is False


def test_cache_einen_tag(monkeypatch):
    zaehler = []

    def abruf():
        zaehler.append(1)
        return json.dumps({"Stable": "160.0.8195.19"})
    monkeypatch.setattr(systeminfo, "_abrufen", abruf)
    assert systeminfo.chrome_stable(jetzt=1000.0) == "160.0.8195.19"
    assert systeminfo.chrome_stable(jetzt=1000.0 + 3600) == "160.0.8195.19"
    assert len(zaehler) == 1
    systeminfo.chrome_stable(jetzt=1000.0 + 25 * 3600)
    assert len(zaehler) == 2


def test_versionen_werden_gefunden():
    assert systeminfo.playwright_version()
    assert systeminfo.version_tupel(systeminfo.chromium_version())


def test_endpunkt_braucht_anmeldung_und_liefert_hinweis(monkeypatch):
    from fastapi.testclient import TestClient
    import anmeldung_fuer_tests as a
    import main
    with TestClient(main.app) as roh:
        assert roh.get("/api/system").status_code == 401
    monkeypatch.setattr(systeminfo, "_abrufen", lambda: json.dumps({"Stable": "999.0.0.1"}))
    with a.client() as c:
        d = c.get("/api/system").json()
    assert d["chromium_veraltet"] is True and d["chrome_stable"] == "999.0.0.1"
    assert d["dr37"] and d["playwright"]


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
