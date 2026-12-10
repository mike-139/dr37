"""DR-37 - Artikel: Limit der Testversion, Kaufmodus gesperrt, Stueckzahl."""
import pytest

import hilfe


@pytest.fixture()
def c():
    import anmeldung_fuer_tests as a
    with a.client() as client:
        import models
        from sqlalchemy import text
        with models.sitzung() as s:
            s.execute(text("DELETE FROM artikel"))
            s.commit()
        sid = client.post("/api/shops", json={
            "name": "Shop", "basis_url": "https://shop.example.org", "agb_bestaetigt": True}).json()["id"]
        client.shop_id = sid
        yield client


def _artikel(c, **extra):
    d = {"shop_id": c.shop_id, "url": "https://shop.example.org/p/1", "name": "Artikel",
         "modus": "melden", "stueckzahl_limit": 1}
    d.update(extra)
    return d


def test_anlegen_und_lesen(c):
    r = c.post("/api/artikel", json=_artikel(c, preisgrenze="199.90"))
    assert r.status_code == 200
    a = r.json()
    assert a["status"] == "aktiv" and a["gekauft"] == 0 and a["preisgrenze"] == "199.90"


def test_keine_artikelgrenze(c):
    for i in range(8):
        assert c.post("/api/artikel", json=_artikel(c, url=f"https://shop.example.org/p/{i}")).status_code == 200


def test_modus_kaufen_ohne_rezept_409(c):
    assert c.post("/api/artikel", json=_artikel(c, modus="kaufen")).status_code == 409


def test_reaktivieren_setzt_aktiv_und_zaehler(c):
    import models
    from sqlalchemy import text
    aid = c.post("/api/artikel", json=_artikel(c)).json()["id"]
    with models.sitzung() as s:
        s.execute(text(f"UPDATE artikel SET status='erledigt', gekauft=1 WHERE id={aid}"))
        s.commit()
    r = c.post(f"/api/artikel/{aid}/reaktivieren", json={"stueckzahl": 3})
    assert r.status_code == 200
    assert r.json()["status"] == "aktiv" and r.json()["gekauft"] == 0 and r.json()["stueckzahl_limit"] == 3


def test_unbekannter_shop_404(c):
    assert c.post("/api/artikel", json=_artikel(c, shop_id=9999)).status_code == 404


def test_ungueltige_werte(c):
    assert c.post("/api/artikel", json=_artikel(c, url="ftp://x")).status_code == 422
    assert c.post("/api/artikel", json=_artikel(c, stueckzahl_limit=0)).status_code == 422
    assert c.post("/api/artikel", json=_artikel(c, preisgrenze="-5")).status_code == 422


def test_shop_loeschen_entfernt_artikel(c):
    aid = c.post("/api/artikel", json=_artikel(c)).json()["id"]
    c.delete(f"/api/shops/{c.shop_id}")
    assert c.get(f"/api/artikel/{aid}").status_code == 404


def test_verfuegbarkeit_melden_feld(c):
    d = c.post("/api/artikel", json=_artikel(c)).json()
    assert d["melden_verfuegbar"] is True
    r = c.put(f"/api/artikel/{d['id']}", json=_artikel(c, melden_verfuegbar=False))
    assert r.status_code == 200 and r.json()["melden_verfuegbar"] is False
    assert c.get(f"/api/artikel/{d['id']}").json()["melden_verfuegbar"] is False

if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
