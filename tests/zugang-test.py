"""DR-37 - Zugang: eingetragener Proxy, HTTPS nur ueber ihn, HTTPS-Pflicht."""
import pytest
from fastapi.testclient import TestClient

import hilfe

PROXY = "10.0.0.5"
HTTPS = {"X-Forwarded-Proto": "https"}


@pytest.fixture(autouse=True)
def sauber():
    import einstellungen
    import main  # noqa: F401
    import models
    models.anlegen()
    einstellungen.schreiben("zugang_proxy", [])
    einstellungen.schreiben("https_pflicht", False)
    yield
    einstellungen.schreiben("zugang_proxy", [])
    einstellungen.schreiben("https_pflicht", False)


def _proxy(*adressen):
    import einstellungen
    einstellungen.schreiben("zugang_proxy", list(adressen))


def _pflicht():
    import einstellungen
    einstellungen.schreiben("https_pflicht", True)


def _c(host, https=False):
    import main
    return TestClient(main.app, client=(host, 5000),
                      base_url="https://testserver" if https else "http://testserver")


def test_ohne_einstellung_im_lan_erreichbar():
    with _c("192.168.1.99") as c:
        assert c.get("/api/status").status_code == 200


def test_https_behauptung_nur_vom_proxy():
    _proxy(PROXY)
    with _c("192.168.1.99") as fremd:
        assert fremd.get("/api/status", headers=HTTPS).status_code == 403
    with _c(PROXY) as p:
        assert p.get("/api/status", headers=HTTPS).status_code == 200


def test_pflicht_weist_unverschluesseltes_ab():
    _proxy(PROXY)
    _pflicht()
    with _c("192.168.1.99") as lan:
        assert lan.get("/").status_code == 403
        assert lan.get("/api/status").status_code == 403
    with _c(PROXY) as p:
        assert p.get("/api/status").status_code == 403          # Proxy, aber http
        assert p.get("/api/status", headers=HTTPS).status_code == 200


def test_pflicht_laesst_lokalen_gesundheitscheck_durch():
    _proxy(PROXY)
    _pflicht()
    with _c("127.0.0.1") as lokal:
        assert lokal.get("/api/status").status_code == 200
        assert lokal.get("/api/ich").status_code == 403         # nur /api/status


def test_proto_von_rechts():
    """Haengt der Proxy an, zaehlt sein eigener (letzter) Eintrag."""
    import zugang
    from types import SimpleNamespace
    _proxy(PROXY)
    a = SimpleNamespace(client=SimpleNamespace(host=PROXY), url=SimpleNamespace(scheme="http"),
                        headers={"x-forwarded-proto": "https, http"})
    assert zugang.ist_https(a) is False


def test_drossel_liest_proxy_aus_einstellung():
    import konto
    from types import SimpleNamespace
    _proxy(PROXY)
    a = SimpleNamespace(client=SimpleNamespace(host=PROXY), headers={"x-forwarded-for": "1.1.1.1, 203.0.113.7"})
    assert konto._quelle(a) == "203.0.113.7"
    _proxy()
    assert konto._quelle(a) == PROXY


def _angemeldet(c, **kw):
    import konto
    konto.zuruecksetzen()
    konto.anlegen("mike", "richtig-langes-passwort")
    konto.drossel_leeren()
    r = c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"}, **kw)
    assert r.status_code == 200, r.text


def test_einstellung_lesen_und_setzen():
    with _c("192.168.1.20") as c:
        _angemeldet(c)
        d = c.get("/api/einstellungen/zugang").json()
        assert d["proxy"] == [] and d["https_pflicht"] is False
        assert d["anfrage_von"] == "192.168.1.20" and d["anfrage_https"] is False
        r = c.put("/api/einstellungen/zugang", json={"proxy": ["10.0.0.5", " 10.0.0.6 "]})
        assert r.status_code == 200 and r.json()["proxy"] == ["10.0.0.5", "10.0.0.6"]
        assert c.put("/api/einstellungen/zugang", json={"proxy": ["kein-ip"]}).status_code == 400


def test_pflicht_nur_aus_https_anfrage():
    """Sonst sperrt man sich mit einem falsch eingetragenen Proxy selbst aus."""
    _proxy(PROXY)
    with _c("192.168.1.20") as lan:
        _angemeldet(lan)
        r = lan.put("/api/einstellungen/zugang", json={"https_pflicht": True})
        assert r.status_code == 400
    with _c(PROXY, https=True) as p:
        _angemeldet(p, headers=HTTPS)
        r = p.put("/api/einstellungen/zugang", json={"https_pflicht": True}, headers=HTTPS)
        assert r.status_code == 200 and r.json()["https_pflicht"] is True


def test_cookie_secure_bei_https():
    _proxy(PROXY)
    with _c(PROXY) as p:
        import konto
        konto.zuruecksetzen()
        konto.anlegen("mike", "richtig-langes-passwort")
        konto.drossel_leeren()
        r = p.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"},
                   headers=HTTPS)
        assert "secure" in r.headers["set-cookie"].lower()


def test_notausgang_kommandozeile(monkeypatch, capsys):
    import sys
    import einstellungen
    import werkzeug
    _proxy(PROXY)
    _pflicht()
    monkeypatch.setattr(sys, "argv", ["werkzeug.py", "https-aus"])
    assert werkzeug.main() == 0
    assert einstellungen.lesen("https_pflicht") is False


def test_proxy_aendern_bei_pflicht_sperrt_nicht_aus():
    """Mit HTTPS-Pflicht darf der eigene Proxy nicht aus der Liste fallen."""
    import einstellungen
    _proxy(PROXY)
    with _c(PROXY, https=True) as p:
        _angemeldet(p, headers=HTTPS)
        assert p.put("/api/einstellungen/zugang", json={"https_pflicht": True},
                     headers=HTTPS).status_code == 200
        for falsch in (["10.0.0.9"], []):
            r = p.put("/api/einstellungen/zugang", json={"proxy": falsch}, headers=HTTPS)
            assert r.status_code == 400, falsch
        assert einstellungen.lesen("zugang_proxy") == [PROXY]
        # zusaetzlicher Proxy ist in Ordnung
        r = p.put("/api/einstellungen/zugang", json={"proxy": [PROXY, "10.0.0.9"]}, headers=HTTPS)
        assert r.status_code == 200
        assert p.get("/api/status", headers=HTTPS).status_code == 200


def test_abgewiesene_aenderung_schreibt_nichts():
    import einstellungen
    _proxy(PROXY)
    with _c("192.168.1.20") as lan:
        _angemeldet(lan)
        r = lan.put("/api/einstellungen/zugang", json={"proxy": ["10.0.0.9"], "https_pflicht": True})
        assert r.status_code == 400
    assert einstellungen.lesen("zugang_proxy") == [PROXY]
    assert einstellungen.lesen("https_pflicht") is False


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
