"""DR-37 - Kaufteil: Sperren, Limits, Ablauf und Meldungen (ohne echten Browser)."""
from decimal import Decimal

import pytest

import hilfe

SEITEN = hilfe.WURZEL / "tests" / "seiten"
ENDE = {"aktion": "kaufen", "selektor": "#k", "fenster": 0, "rahmen": [], "text": "Bestellen"}


@pytest.fixture()
def umgebung(monkeypatch):
    """Shop mit Kauf-Rezept, ein Artikel; lauf_starten wird nachgebildet."""
    import anmeldung_fuer_tests as a
    import melden
    import models
    import rezepte
    from sqlalchemy import text
    gesendet = []
    monkeypatch.setattr(melden, "senden", lambda t, sprache="de", nur=None: gesendet.append(t) or {"x": True})
    with a.client() as c:
        with models.sitzung() as s:
            for tab in ("kauf", "rezept", "artikel", "ereignis"):
                s.execute(text(f"DELETE FROM {tab}"))
            s.commit()
        import einstellungen
        einstellungen.schreiben("notaus", False)
        einstellungen.schreiben("kauf_tageslimit", None)
        sid = c.post("/api/shops", json={"name": "Beispielshop", "basis_url": "https://s.example.org",
                                         "agb_bestaetigt": True}).json()["id"]
        rid = rezepte.anlegen(sid, "Kauf", [{"aktion": "start", "url": "https://s.example.org/p"}, ENDE])
        aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                           "name": "Cap", "stueckzahl_limit": 2}).json()["id"]
        laeufe = []

        def lauf(r, kaufen, url=None, fertig=None, nach_klick=None):
            laeufe.append((r, kaufen, url))
            if lauf.klickt:
                nach_klick({"status": "laeuft", "url": url})
                fertig({"status": "ok", "url": "https://s.example.org/danke", "meldung": None})
            else:
                fertig({"status": "fehler", "url": url, "meldung": "Knopf fehlt"})
        lauf.klickt = True
        monkeypatch.setattr(rezepte, "lauf_starten", lauf)
        yield c, sid, rid, aid, gesendet, laeufe, lauf


def _kaeufe():
    import kauf
    import models
    from sqlalchemy import select
    with models.sitzung() as s:
        return [(k.status, k.ausloeser, k.url) for k in s.scalars(select(kauf.Kauf).order_by(kauf.Kauf.id))]


def test_kaufen_von_hand_braucht_bestaetigung(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    assert c.post(f"/api/artikel/{aid}/kaufen", json={}).status_code == 422
    assert laeufe == []


def test_kaufen_von_hand_ablauf_und_meldungen(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    r = c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    assert r.status_code == 200, r.text
    assert laeufe == [(rid, True, "https://s.example.org/p")]
    assert [t.art for t in gesendet] == ["kauf_ausgeloest", "kauf_beendet"]
    assert all(t.shop == "Beispielshop" and t.name == "Cap" for t in gesendet)
    assert gesendet[1].url == "https://s.example.org/danke"
    assert _kaeufe() == [("beendet", "hand", "https://s.example.org/danke")]
    assert c.get(f"/api/artikel/{aid}").json()["gekauft"] == 1


def test_stueckzahl_erreicht_setzt_erledigt_und_sperrt(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    a = c.get(f"/api/artikel/{aid}").json()
    assert a["gekauft"] == 2 and a["status"] == "erledigt"
    r = c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    assert r.status_code == 409
    assert len(laeufe) == 2


def test_fehler_vor_dem_klick_zaehlt_nicht(umgebung):
    c, sid, rid, aid, gesendet, laeufe, lauf = umgebung
    lauf.klickt = False
    c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    assert [t.art for t in gesendet] == ["kauf_fehler"]
    assert "Knopf fehlt" in gesendet[0].grund
    assert _kaeufe()[0][0] == "fehler"
    assert c.get(f"/api/artikel/{aid}").json()["gekauft"] == 0


def test_notaus_sperrt(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    assert c.put("/api/einstellungen/kauf", json={"notaus": True, "tageslimit_art": "keins"}).status_code == 200
    r = c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    assert r.status_code == 409 and "Notaus" in r.json()["detail"]
    k = [x for x in c.get("/api/artikel").json() if x["id"] == aid][0]["kaufen"]
    assert k["moeglich"] is False and "Notaus" in k["grund"]
    assert laeufe == []


def test_ohne_kauf_rezept_gesperrt(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    c.delete(f"/api/rezepte/{rid}")
    k = [x for x in c.get("/api/artikel").json() if x["id"] == aid][0]["kaufen"]
    assert k["moeglich"] is False and "Rezept" in k["grund"]
    a = c.get(f"/api/artikel/{aid}").json()
    daten = {x: a[x] for x in ("shop_id", "url", "name")}
    assert c.put(f"/api/artikel/{aid}", json={**daten, "modus": "kaufen"}).status_code == 409


def test_tageslimit_anzahl(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    c.put("/api/einstellungen/kauf", json={"notaus": False, "tageslimit_art": "anzahl", "tageslimit_wert": "1"})
    c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    r = c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    assert r.status_code == 409 and "Tageslimit" in r.json()["detail"]


def test_tageslimit_euro(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    import abruf
    import planer
    html = (SEITEN / "lieferbar.html").read_text()
    planer.durchlauf_artikel(aid, holen=lambda u, a: abruf.Abrufergebnis(200, html, None))
    preis = Decimal(c.get(f"/api/artikel/{aid}/verlauf").json()[0]["preis"])
    c.put("/api/einstellungen/kauf", json={"notaus": False, "tageslimit_art": "euro",
                                           "tageslimit_wert": str(preis * 2 - Decimal("0.01"))})
    assert c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True}).status_code == 200
    r = c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    assert r.status_code == 409 and "Tageslimit" in r.json()["detail"]


def test_einstellungen_kauf_pruefen(umgebung):
    c = umgebung[0]
    assert c.put("/api/einstellungen/kauf", json={"notaus": False, "tageslimit_art": "euro"}).status_code == 422
    assert c.put("/api/einstellungen/kauf", json={"notaus": False, "tageslimit_art": "quatsch"}).status_code == 422
    c.put("/api/einstellungen/kauf", json={"notaus": False, "tageslimit_art": "anzahl", "tageslimit_wert": "3"})
    assert c.get("/api/einstellungen/kauf").json() == {"notaus": False, "tageslimit_art": "anzahl",
                                                        "tageslimit_wert": "3"}


def test_treffer_im_modus_kaufen_loest_kauf_aus(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    import abruf
    import ereignisse  # noqa: F401
    import planer
    a = c.get(f"/api/artikel/{aid}").json()
    assert c.put(f"/api/artikel/{aid}", json={"shop_id": sid, "url": a["url"], "name": "Cap",
                                              "modus": "kaufen", "stueckzahl_limit": 2}).status_code == 200
    for datei in ("vorbestellung.html", "lieferbar.html"):
        html = (SEITEN / datei).read_text()
        planer.durchlauf_artikel(aid, holen=lambda u, x, h=html: abruf.Abrufergebnis(200, h, None))
    assert [t.art for t in gesendet] == ["wieder_verfuegbar", "kauf_ausgeloest", "kauf_beendet"]
    assert _kaeufe()[0][1] == "automatik"


def test_kein_kauf_ueber_der_preisgrenze(umgebung):
    """Wieder verfuegbar, aber teurer als die Preisgrenze: nur melden, nicht kaufen."""
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    import abruf
    import ereignisse  # noqa: F401
    import planer
    a = c.get(f"/api/artikel/{aid}").json()
    c.put(f"/api/artikel/{aid}", json={"shop_id": sid, "url": a["url"], "name": "Cap", "modus": "kaufen",
                                       "preisgrenze": "1.00"})
    for datei in ("vorbestellung.html", "lieferbar.html"):
        html = (SEITEN / datei).read_text()
        planer.durchlauf_artikel(aid, holen=lambda u, x, h=html: abruf.Abrufergebnis(200, h, None))
    assert [t.art for t in gesendet] == ["wieder_verfuegbar"] and laeufe == []


def test_kauf_unter_der_preisgrenze(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    import abruf
    import ereignisse  # noqa: F401
    import planer
    a = c.get(f"/api/artikel/{aid}").json()
    c.put(f"/api/artikel/{aid}", json={"shop_id": sid, "url": a["url"], "name": "Cap", "modus": "kaufen",
                                       "preisgrenze": "100000"})
    for datei in ("vorbestellung.html", "lieferbar.html"):
        html = (SEITEN / datei).read_text()
        planer.durchlauf_artikel(aid, holen=lambda u, x, h=html: abruf.Abrufergebnis(200, h, None))
    assert len(laeufe) == 1


def test_treffer_bei_notaus_meldet_sperre(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    import abruf
    import ereignisse  # noqa: F401
    import planer
    a = c.get(f"/api/artikel/{aid}").json()
    c.put(f"/api/artikel/{aid}", json={"shop_id": sid, "url": a["url"], "name": "Cap", "modus": "kaufen"})
    c.put("/api/einstellungen/kauf", json={"notaus": True, "tageslimit_art": "keins"})
    for datei in ("vorbestellung.html", "lieferbar.html"):
        html = (SEITEN / datei).read_text()
        planer.durchlauf_artikel(aid, holen=lambda u, x, h=html: abruf.Abrufergebnis(200, h, None))
    assert [t.art for t in gesendet] == ["wieder_verfuegbar", "kauf_fehler"]
    assert "Notaus" in gesendet[1].grund and laeufe == []


def _messen(aid, datei):
    import abruf
    import planer
    html = (SEITEN / datei).read_text()
    planer.durchlauf_artikel(aid, holen=lambda u, x: abruf.Abrufergebnis(200, html, None))


def test_erste_messung_kauft_nicht_selbst(umgebung):
    """Neuer Artikel, schon lieferbar: nicht automatisch kaufen, die Oberflaeche fragt nach."""
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    import ereignisse  # noqa: F401
    neu = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/q", "name": "Neu",
                                       "modus": "kaufen"}).json()["id"]
    assert c.get(f"/api/artikel/{neu}/kriterien").json()["gemessen"] is False
    _messen(neu, "lieferbar.html")
    assert laeufe == []
    k = c.get(f"/api/artikel/{neu}/kriterien").json()
    assert k["gemessen"] is True and k["erfuellt"] is True and k["verfuegbar"] is True


def test_kriterien_nicht_erfuellt_ueber_grenze_oder_ausverkauft(umgebung):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    a = c.get(f"/api/artikel/{aid}").json()
    c.put(f"/api/artikel/{aid}", json={"shop_id": sid, "url": a["url"], "name": "Cap", "preisgrenze": "1.00"})
    _messen(aid, "lieferbar.html")
    assert c.get(f"/api/artikel/{aid}/kriterien").json()["erfuellt"] is False
    c.put(f"/api/artikel/{aid}", json={"shop_id": sid, "url": a["url"], "name": "Cap"})
    _messen(aid, "vorbestellung.html")
    assert c.get(f"/api/artikel/{aid}/kriterien").json()["erfuellt"] is False


def test_warenkorb_von_hand(umgebung, monkeypatch):
    c, sid, rid, aid, gesendet, laeufe, _ = umgebung
    import rezepte
    rezepte.anlegen(sid, "W", [{"aktion": "start", "url": "https://s.example.org/p"},
                               {"aktion": "warenkorb", "url": "https://s.example.org/wk"}])
    gestartet = []
    monkeypatch.setattr(rezepte, "lauf_starten", lambda r, kaufen, url=None, fertig=None, nach_klick=None:
                        gestartet.append(url) or fertig({"status": "ok", "warenkorb_url": "https://s.example.org/wk"}))
    assert c.post(f"/api/artikel/{aid}/warenkorb", json={}).status_code == 422
    assert c.post(f"/api/artikel/{aid}/warenkorb", json={"bestaetigt": True}).status_code == 200
    assert gestartet == ["https://s.example.org/p"]
    assert [t.art for t in gesendet] == ["im_warenkorb"] and gesendet[0].shop == "Beispielshop"


def test_meldetexte_mit_shop():
    import melden
    import regeln
    from utctime import utcnow
    t = regeln.Treffer(art="kauf_ausgeloest", artikel_id=1, name="Cap", url="https://s.example.org/p",
                       preis=None, verfuegbar=True, zeit=utcnow(), arten=["kauf_ausgeloest"], shop="Beispielshop")
    titel, text = melden.formulieren(t, "de")
    assert titel == "Beispielshop: Cap – Kauf ausgelöst"
    assert "App" in text and "https://s.example.org/p" in text
    for art in ("kauf_beendet", "kauf_fehler"):
        t.art = art
        titel, _ = melden.formulieren(t, "en")
        assert titel.startswith("Beispielshop: Cap")


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
