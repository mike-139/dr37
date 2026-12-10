"""DR-37 - Endpunkte, die die Oberflaeche braucht: Verlauf, Sprache, Artikel ohne Grenze, QR."""
import pytest

import hilfe

SEITEN = hilfe.WURZEL / "tests" / "seiten"


@pytest.fixture()
def c():
    import anmeldung_fuer_tests as a
    with a.client() as client:
        yield client


def test_verlauf_je_artikel(c):
    import abruf
    import planer
    import models
    from sqlalchemy import text
    with models.sitzung() as s:
        s.execute(text("DELETE FROM artikel"))
        s.commit()
    sid = c.post("/api/shops", json={"name": "S", "basis_url": "https://s.example.org",
                                     "agb_bestaetigt": True}).json()["id"]
    aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p", "name": "A"}).json()["id"]
    for datei in ("vorbestellung.html", "lieferbar.html"):
        html = (SEITEN / datei).read_text()
        planer.pruefe_artikel(aid, holen=lambda u, a: abruf.Abrufergebnis(200, html, None))
    v = c.get(f"/api/artikel/{aid}/verlauf").json()
    assert [x["verfuegbar"] for x in v] == [False, True]
    assert v[0]["preis"] == "220.99" and v[0]["zeit"].endswith("+00:00")


def test_sprache_lesen_und_setzen(c):
    assert c.put("/api/einstellungen/allgemein", json={"sprache": "en"}).status_code == 200
    assert c.get("/api/einstellungen/allgemein").json()["sprache"] == "en"
    assert c.put("/api/einstellungen/allgemein", json={"sprache": "fr"}).status_code == 422


def test_keine_lizenz_keine_artikelgrenze(c):
    assert c.get("/api/lizenz").status_code in (404, 405)
    sid = c.post("/api/shops", json={"name": "Grenzenlos", "basis_url": "https://g.example.org",
                                     "agb_bestaetigt": True}).json()["id"]
    ids = [c.post("/api/artikel", json={"shop_id": sid, "url": f"https://g.example.org/{i}",
                                        "name": f"A{i}"}).status_code for i in range(7)]
    assert ids == [200] * 7


def test_einrichtung_liefert_qr():
    import konto
    import main
    import models
    from fastapi.testclient import TestClient
    models.anlegen()
    konto.zuruecksetzen()
    konto.anlegen("mike", "richtig-langes-passwort")
    konto.drossel_leeren()
    with TestClient(main.app) as c:
        c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"})
        d = c.post("/api/konto/totp/start").json()
    assert d["qr_svg"].startswith("<svg") and "</svg>" in d["qr_svg"]


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
