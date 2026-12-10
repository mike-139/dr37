"""DR-37 - Planer: Intervall mit Versatz, Messung speichern, Quellen-Gesundheit."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

import hilfe

SEITEN = hilfe.WURZEL / "tests" / "seiten"


@pytest.fixture()
def artikel_id():
    import anmeldung_fuer_tests as a
    with a.client() as c:
        import models
        from sqlalchemy import text
        with models.sitzung() as s:
            s.execute(text("DELETE FROM artikel"))
            s.commit()
        sid = c.post("/api/shops", json={"name": "S", "basis_url": "https://s.example.org",
                                         "agb_bestaetigt": True}).json()["id"]
        yield c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                           "name": "A"}).json()["id"]


def _holen(html=None, fehler=None):
    import abruf
    return lambda url, art: abruf.Abrufergebnis(200 if html else 0, html, fehler)


def test_intervall_mit_versatz():
    import planer
    from utctime import utcnow
    jetzt = utcnow()
    for zufall in (0.8, 1.0, 1.2):
        n = planer.naechster_lauf(SimpleNamespace(intervall_s=300), jetzt, zufall=lambda a, b: zufall)
        assert timedelta(seconds=240) <= n - jetzt <= timedelta(seconds=360)
    n = planer.naechster_lauf(SimpleNamespace(intervall_s=60), jetzt, zufall=lambda a, b: 0.8)
    assert n - jetzt >= timedelta(seconds=60)


def test_messung_gespeichert_mit_zeitzone(artikel_id):
    import planer
    html = (SEITEN / "vorbestellung.html").read_text()
    vorher, jetzt = planer.pruefe_artikel(artikel_id, holen=_holen(html))
    assert vorher is None
    assert jetzt.zeit.tzinfo is not None
    assert jetzt.verfuegbar is False and jetzt.vollstaendig is True


def test_gesundheit_ok(artikel_id):
    import artikel
    import models
    import planer
    planer.pruefe_artikel(artikel_id, holen=_holen((SEITEN / "lieferbar.html").read_text()))
    with models.sitzung() as s:
        assert s.get(artikel.Artikel, artikel_id).gesundheit == "ok"


def test_abruf_fehler_gesundheit(artikel_id):
    import artikel
    import models
    import planer
    _, m = planer.pruefe_artikel(artikel_id, holen=_holen(fehler="HTTP 503"))
    assert m.abruf_ok is False and m.vollstaendig is False
    with models.sitzung() as s:
        assert s.get(artikel.Artikel, artikel_id).gesundheit == "abruf_fehler"


def test_leere_seite_ist_kein_treffer(artikel_id):
    import artikel
    import models
    import planer
    _, m = planer.pruefe_artikel(artikel_id, holen=_holen((SEITEN / "leer.html").read_text()))
    assert m.vollstaendig is False
    with models.sitzung() as s:
        assert s.get(artikel.Artikel, artikel_id).gesundheit == "signal_fehlt"


def test_vorherige_messung_wird_geliefert(artikel_id):
    import planer
    html = (SEITEN / "vorbestellung.html").read_text()
    planer.pruefe_artikel(artikel_id, holen=_holen(html))
    vorher, _ = planer.pruefe_artikel(artikel_id, holen=_holen(html))
    assert vorher is not None and vorher.verfuegbar is False


def test_faellige_shops():
    import planer
    from utctime import utcnow
    jetzt = utcnow()
    plan = {1: jetzt - timedelta(seconds=1), 2: jetzt + timedelta(seconds=30)}
    assert planer.faellig(plan, [1, 2, 3], jetzt) == [1, 3]


def test_neuer_artikel_wird_sofort_geprueft():
    """Nicht erst im naechsten Shop-Takt (bis zu 6 Minuten)."""
    import anmeldung_fuer_tests
    import planer
    from datetime import timedelta
    from utctime import utcnow
    with anmeldung_fuer_tests.client() as c:
        sid = c.post("/api/shops", json={"name": "S", "basis_url": "https://s.example.org",
                                         "agb_bestaetigt": True}).json()["id"]
        planer._plan[sid] = utcnow() + timedelta(minutes=5)
        aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                           "name": "A"}).json()["id"]
        assert planer.faellig(planer._plan, [sid], utcnow()) == [sid]
        planer._plan[sid] = utcnow() + timedelta(minutes=5)
        r = c.put(f"/api/artikel/{aid}", json={"shop_id": sid, "url": "https://s.example.org/q",
                                               "name": "A"})
        assert r.status_code == 200
        assert planer.faellig(planer._plan, [sid], utcnow()) == [sid]


def test_shopsystem_wird_beim_ersten_artikel_erkannt():
    import anmeldung_fuer_tests
    import abruf
    import models
    import planer
    import shops
    seiten = hilfe.WURZEL / "tests" / "seiten"
    with anmeldung_fuer_tests.client() as c:
        sid = c.post("/api/shops", json={"name": "S", "basis_url": "https://s.example.org",
                                         "agb_bestaetigt": True}).json()["id"]
        aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                           "name": "A"}).json()["id"]
        _, m = planer.pruefe_artikel(aid, holen=lambda u, art: abruf.Abrufergebnis(
            200, (seiten / "marktplatz-lieferbar.html").read_text(encoding="utf-8"), None))
        assert m.vollstaendig and m.verfuegbar is True
        with models.sitzung() as s:
            assert s.get(shops.Shop, sid).system == "001"
        assert c.get("/api/shops").json()[-1]["system"] == "001"

        sid2 = c.post("/api/shops", json={"name": "T", "basis_url": "https://t.example.org",
                                          "agb_bestaetigt": True}).json()["id"]
        aid2 = c.post("/api/artikel", json={"shop_id": sid2, "url": "https://t.example.org/p",
                                            "name": "B"}).json()["id"]
        planer.pruefe_artikel(aid2, holen=lambda u, art: abruf.Abrufergebnis(
            200, (seiten / "leer.html").read_text(encoding="utf-8"), None))
        with models.sitzung() as s:
            assert s.get(shops.Shop, sid2).system == ""        # keins erkannt
            assert s.get(shops.Shop, sid2).seitendaten is False
        assert c.get(f"/api/shops/{sid2}").json()["seitendaten"] is False


def test_seitendaten_am_shop_vermerkt():
    import anmeldung_fuer_tests
    import abruf
    import models
    import planer
    import shops
    seiten = hilfe.WURZEL / "tests" / "seiten"
    with anmeldung_fuer_tests.client() as c:
        sid = c.post("/api/shops", json={"name": "S", "basis_url": "https://s.example.org",
                                         "agb_bestaetigt": True}).json()["id"]
        aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                           "name": "A"}).json()["id"]
        planer.pruefe_artikel(aid, holen=lambda u, art: abruf.Abrufergebnis(
            200, (seiten / "lieferbar.html").read_text(encoding="utf-8"), None))
        with models.sitzung() as s:
            sh = s.get(shops.Shop, sid)
            assert sh.system == "" and sh.seitendaten is True
        assert c.get(f"/api/shops/{sid}").json()["seitendaten"] is True
        c.delete(f"/api/artikel/{aid}")          # Testversion: Artikelgrenze nicht aufbrauchen


def test_festes_system_wird_nicht_ueberschrieben():
    import anmeldung_fuer_tests
    import abruf
    import models
    import planer
    import shops
    seiten = hilfe.WURZEL / "tests" / "seiten"
    with anmeldung_fuer_tests.client() as c:
        d = {"name": "S", "basis_url": "https://s.example.org", "agb_bestaetigt": True,
             "system_wahl": "keins"}
        sid = c.post("/api/shops", json=d).json()["id"]
        aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                           "name": "A"}).json()["id"]
        planer.pruefe_artikel(aid, holen=lambda u, art: abruf.Abrufergebnis(
            200, (seiten / "marktplatz-lieferbar.html").read_text(encoding="utf-8"), None))
        with models.sitzung() as s:
            assert s.get(shops.Shop, sid).system == ""


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
