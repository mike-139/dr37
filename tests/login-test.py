"""DR-37 - Anmeldung: Passwort, zweiter Faktor, Drosselung."""
import pytest
from fastapi.testclient import TestClient

import hilfe


@pytest.fixture()
def c():
    import konto
    import main
    import models
    models.anlegen()
    konto.zuruecksetzen()
    konto.anlegen("mike", "richtig-langes-passwort")
    konto.drossel_leeren()
    with TestClient(main.app) as client:
        yield client


def _anmelden(c):
    r = c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"})
    assert r.status_code == 200, r.text
    return r.json()


def _einrichten(c):
    """Anmelden ohne zweiten Faktor, dann TOTP in den Einstellungen einrichten."""
    import totp
    assert _anmelden(c)["schritt"] == "fertig"
    d = c.post("/api/konto/totp/start").json()
    assert d["qr_svg"].startswith("<svg") and d["geheimnis"]
    r2 = c.post("/api/konto/totp/bestaetigen",
                json={"vorgang": d["vorgang"], "code": totp.code(d["geheimnis"])})
    assert r2.status_code == 200, r2.text
    return d["geheimnis"], r2.json()["rettungscodes"]


def test_anmeldung_ohne_zweiten_faktor(c):
    assert _anmelden(c)["schritt"] == "fertig"
    d = c.get("/api/ich").json()
    assert d["benutzer"] == "mike" and d["totp"] is False


def test_totp_einrichtung_mit_falschem_code(c):
    _anmelden(c)
    d = c.post("/api/konto/totp/start").json()
    r = c.post("/api/konto/totp/bestaetigen", json={"vorgang": d["vorgang"], "code": "000000"})
    assert r.status_code == 400
    assert c.get("/api/ich").json()["totp"] is False


def test_totp_start_nur_angemeldet(c):
    assert c.post("/api/konto/totp/start").status_code == 401


def test_totp_abschalten_braucht_passwort_und_code(c):
    import totp
    geheimnis, _ = _einrichten(c)
    assert c.get("/api/ich").json()["totp"] is True
    r = c.post("/api/konto/totp/aus", json={"passwort": "falsch", "code": totp.code(geheimnis, versatz=1)})
    assert r.status_code == 400
    r = c.post("/api/konto/totp/aus", json={"passwort": "richtig-langes-passwort",
                                            "code": totp.code(geheimnis, versatz=1)})
    assert r.status_code == 200
    assert c.get("/api/ich").json()["totp"] is False


def test_ohne_anmeldung_401(c):
    assert c.get("/api/ich").status_code == 401


def test_status_ohne_anmeldung_erlaubt(c):
    assert c.get("/api/status").status_code == 200


def test_totp_pflicht(c):
    geheimnis, _ = _einrichten(c)
    c.cookies.clear()
    r = c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"})
    assert r.json()["schritt"] == "code"
    assert "dr37_sitzung" not in c.cookies
    assert c.get("/api/ich").status_code == 401


def test_anmeldung_mit_code(c):
    import totp
    geheimnis, _ = _einrichten(c)
    c.cookies.clear()
    vorgang = c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"}).json()["vorgang"]
    # derselbe Code wie bei der Einrichtung darf nicht noch einmal gelten
    r = c.post("/api/login/code", json={"vorgang": vorgang, "code": totp.code(geheimnis, versatz=1)})
    assert r.status_code == 200
    assert c.get("/api/ich").json()["benutzer"] == "mike"


def test_falsches_passwort_gedrosselt(c):
    for _ in range(5):
        assert c.post("/api/login", json={"benutzer": "mike", "passwort": "falsch"}).status_code == 401
    r = c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"})
    assert r.status_code == 429


def test_rettungscode_einmalig(c):
    _, codes = _einrichten(c)
    assert len(codes) == 10
    c.cookies.clear()
    v = c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"}).json()["vorgang"]
    assert c.post("/api/login/code", json={"vorgang": v, "code": codes[0]}).status_code == 200
    c.cookies.clear()
    v = c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"}).json()["vorgang"]
    assert c.post("/api/login/code", json={"vorgang": v, "code": codes[0]}).status_code == 401


def test_abmelden(c):
    _einrichten(c)
    assert c.post("/api/logout").status_code == 200
    assert c.get("/api/ich").status_code == 401


def test_totp_geheimnis_verschluesselt():
    import konto
    import models
    from sqlalchemy import text
    with models.sitzung() as s:
        wert = s.execute(text("SELECT totp_geheim FROM konto")).scalar()
    assert wert is None or not wert.isupper()  # base32-Klartext waere nur Grossbuchstaben


def _proxy_setzen(monkeypatch, adresse):
    import zugang
    monkeypatch.setattr(zugang, "proxies", lambda: {adresse})


class _Anfrage:
    def __init__(self, peer, xff):
        from types import SimpleNamespace
        self.client = SimpleNamespace(host=peer)
        self.headers = {"x-forwarded-for": xff} if xff is not None else {}


def test_xff_von_rechts_gelesen(monkeypatch):
    """Der Proxy haengt an; der erste Eintrag stammt vom Aufrufer und zaehlt nicht."""
    import konto
    _proxy_setzen(monkeypatch, "192.0.2.1")
    assert konto._quelle(_Anfrage("192.0.2.1", "10.0.0.9, 203.0.113.5")) == "203.0.113.5"
    assert konto._quelle(_Anfrage("192.0.2.1", "10.0.0.9, 203.0.113.5, 192.0.2.1")) == "203.0.113.5"
    assert konto._quelle(_Anfrage("192.0.2.1", None)) == "192.0.2.1"
    # Nicht vom Proxy: Kopfzeile wird ignoriert
    assert konto._quelle(_Anfrage("198.51.100.7", "1.2.3.4")) == "198.51.100.7"


def test_wechselnde_xff_umgehen_drossel_nicht(monkeypatch):
    import konto
    _proxy_setzen(monkeypatch, "192.0.2.1")
    konto.drossel_leeren()
    quellen = {konto._quelle(_Anfrage("192.0.2.1", f"10.0.0.{i}, 203.0.113.5")) for i in range(10)}
    assert quellen == {"203.0.113.5"}


def test_jede_route_ausser_anmeldung_braucht_sitzung():
    """Neue Router ohne Anmeldepflicht fallen hier auf."""
    import re
    from fastapi.testclient import TestClient
    import main
    import models
    models.anlegen()
    offen = {"/api/status", "/api/login", "/api/login/code", "/api/logout"}
    geprueft = 0
    with TestClient(main.app) as c:
        for pfad, methoden in main.app.openapi()["paths"].items():
            if not pfad.startswith("/api/") or pfad in offen:
                continue
            url = re.sub(r"\{[^}]+\}", "1", pfad)
            for m in methoden:
                r = c.request(m.upper(), url)
                assert r.status_code == 401, f"{m.upper()} {pfad} -> {r.status_code}"
                geprueft += 1
    assert geprueft > 20


def test_aktiver_zweiter_faktor_nicht_ueberschreibbar(c):
    """Mit einem gestohlenen Sitzungscookie darf niemand das Geheimnis austauschen."""
    import totp
    _einrichten(c)
    assert c.post("/api/konto/totp/start").status_code == 409
    assert c.post("/api/konto/totp/bestaetigen",
                  json={"vorgang": "x", "code": totp.code("JBSWY3DPEHPK3PXP")}).status_code == 409


def test_vorher_begonnene_einrichtung_ersetzt_aktiven_faktor_nicht(c):
    import totp
    _anmelden(c)
    alt = c.post("/api/konto/totp/start").json()
    geheimnis, _ = _einrichten_ohne_anmeldung(c)
    r = c.post("/api/konto/totp/bestaetigen",
               json={"vorgang": alt["vorgang"], "code": totp.code(alt["geheimnis"])})
    assert r.status_code == 409


def _einrichten_ohne_anmeldung(c):
    import totp
    d = c.post("/api/konto/totp/start").json()
    r = c.post("/api/konto/totp/bestaetigen", json={"vorgang": d["vorgang"], "code": totp.code(d["geheimnis"])})
    assert r.status_code == 200
    return d["geheimnis"], r.json()["rettungscodes"]


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
