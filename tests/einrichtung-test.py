"""DR-37 - Shops und Artikel erst nach Proxy und HTTPS-Pflicht; zweiter Faktor optional."""
import pytest
from fastapi.testclient import TestClient

import hilfe

HTTPS = {"X-Forwarded-Proto": "https"}
SHOP = {"name": "S", "basis_url": "https://s.example.org", "agb_bestaetigt": True}


@pytest.fixture()
def c():
    import einstellungen
    import konto
    import main
    import models
    models.anlegen()
    einstellungen.schreiben("zugang_proxy", [])
    einstellungen.schreiben("https_pflicht", False)
    konto.zuruecksetzen()
    konto.anlegen("mike", "richtig-langes-passwort")
    konto.drossel_leeren()
    # Erster Zugriff wie im echten Leben: http im LAN, noch kein Proxy eingetragen
    with TestClient(main.app) as client:
        assert client.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"}
                           ).json()["schritt"] == "fertig"
        yield client
    einstellungen.schreiben("zugang_proxy", [])
    einstellungen.schreiben("https_pflicht", False)


def _proxy(c):
    assert c.put("/api/einstellungen/zugang", json={"proxy": ["127.0.0.2"]}).status_code == 200
    # TestClient meldet sich als Rechner "testclient" (keine IP) - direkt eintragen
    import zugang
    import einstellungen
    einstellungen.schreiben(zugang.PROXY, ["testclient"])
    # ab jetzt ueber https://, wie nach dem Einrichten in NPM
    c.base_url = "https://testserver"
    c.headers.update(HTTPS)


def _https(c):
    r = c.put("/api/einstellungen/zugang", json={"https_pflicht": True})
    assert r.status_code == 200, r.text


def _totp(c):
    import totp
    d = c.post("/api/konto/totp/start").json()
    assert c.post("/api/konto/totp/bestaetigen",
                  json={"vorgang": d["vorgang"], "code": totp.code(d["geheimnis"])}).status_code == 200


def test_anfangs_gesperrt(c):
    e = c.get("/api/einrichtung").json()
    assert e == {"proxy": False, "https": False, "totp": False, "fertig": False}
    r = c.post("/api/shops", json=SHOP)
    assert r.status_code == 403 and "Einrichtung" in r.json()["detail"]


def test_schritt_fuer_schritt(c):
    _proxy(c)
    assert c.get("/api/einrichtung").json()["proxy"] is True
    assert c.post("/api/shops", json=SHOP).status_code == 403
    _https(c)
    e = c.get("/api/einrichtung").json()
    assert e["https"] is True and e["fertig"] is True and e["totp"] is False
    sid = c.post("/api/shops", json=SHOP).json()["id"]
    r = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p", "name": "A"})
    assert r.status_code == 200, r.text


def test_zweiter_faktor_ist_optional(c):
    """Ohne TOTP fertig; mit TOTP bleibt es fertig und wird angezeigt."""
    _proxy(c)
    _https(c)
    assert c.get("/api/einrichtung").json()["fertig"] is True
    _totp(c)
    e = c.get("/api/einrichtung").json()
    assert e["totp"] is True and e["fertig"] is True


def test_ohne_https_pflicht_gesperrt(c):
    _proxy(c)
    _totp(c)
    assert c.post("/api/artikel", json={"shop_id": 1, "url": "https://s.example.org/p",
                                        "name": "A"}).status_code == 403
    assert c.put("/api/shops/1", json=SHOP).status_code == 403
    assert c.post("/api/artikel/1/reaktivieren", json={}).status_code == 403


def test_lesen_und_loeschen_bleiben_moeglich(c):
    assert c.get("/api/shops").status_code == 200
    assert c.get("/api/artikel").status_code == 200
    assert c.delete("/api/shops/999999").status_code == 404


def test_einrichtung_nur_angemeldet():
    import main
    with TestClient(main.app) as anonym:
        assert anonym.get("/api/einrichtung").status_code == 401


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
