"""DR-37 - Ablauf nach einer Messung: Regeln pruefen, melden, protokollieren."""
import json

import pytest

import hilfe

SEITEN = hilfe.WURZEL / "tests" / "seiten"


@pytest.fixture()
def umgebung(monkeypatch):
    import anmeldung_fuer_tests as a
    import melden
    gesendet = []
    monkeypatch.setattr(melden, "senden", lambda t, sprache="de": gesendet.append(t.art) or {"x": True})
    with a.client() as c:
        import models
        from sqlalchemy import text
        with models.sitzung() as s:
            s.execute(text("DELETE FROM artikel"))
            s.execute(text("DELETE FROM ereignis"))
            s.commit()
        sid = c.post("/api/shops", json={"name": "S", "basis_url": "https://s.example.org",
                                         "agb_bestaetigt": True}).json()["id"]
        aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                          "name": "A"}).json()["id"]
        yield c, aid, gesendet


def _lauf(aid, datei):
    import abruf
    import planer
    html = (SEITEN / datei).read_text()
    planer.durchlauf_artikel(aid, holen=lambda u, a: abruf.Abrufergebnis(200, html, None))


def test_treffer_wird_gemeldet_und_protokolliert(umgebung):
    c, aid, gesendet = umgebung
    import ereignisse  # noqa: F401  verdrahtet sich mit dem Planer
    _lauf(aid, "vorbestellung.html")
    assert gesendet == []
    _lauf(aid, "lieferbar.html")
    assert gesendet == ["wieder_verfuegbar"]
    p = c.get("/api/protokoll").json()
    assert p[0]["art"] == "wieder_verfuegbar" and p[0]["artikel_id"] == aid
    assert p[0]["ergebnis"] == {"x": True}


def test_warenkorb_modus_braucht_rezept(umgebung):
    c, aid, _ = umgebung
    a = c.get(f"/api/artikel/{aid}").json()
    daten = {k: a[k] for k in ("shop_id", "url", "name")}
    assert c.put(f"/api/artikel/{aid}", json={**daten, "modus": "warenkorb"}).status_code == 409
    import rezepte
    rezepte.anlegen(a["shop_id"], "W", [{"aktion": "start", "url": a["url"]},
                                        {"aktion": "warenkorb", "url": "https://s.example.org/wk"}])
    assert c.put(f"/api/artikel/{aid}", json={**daten, "modus": "warenkorb"}).status_code == 200


def test_warenkorb_wird_gefuellt_und_gemeldet(umgebung, monkeypatch):
    c, aid, gesendet = umgebung
    import ereignisse  # noqa: F401
    import rezepte
    a = c.get(f"/api/artikel/{aid}").json()
    rid = rezepte.anlegen(a["shop_id"], "W", [{"aktion": "start", "url": a["url"]},
                                              {"aktion": "warenkorb", "url": "https://s.example.org/wk"}])
    c.put(f"/api/artikel/{aid}", json={"shop_id": a["shop_id"], "url": a["url"], "name": "A",
                                       "modus": "warenkorb"})
    gestartet = []

    def lauf(r, kaufen, url=None, fertig=None):
        gestartet.append((r, kaufen, url))
        fertig({"status": "ok", "warenkorb_url": "https://s.example.org/wk", "meldung": None})
    monkeypatch.setattr(rezepte, "lauf_starten", lauf)
    _lauf(aid, "vorbestellung.html")
    _lauf(aid, "lieferbar.html")
    assert gestartet == [(rid, False, a["url"])]
    assert gesendet == ["wieder_verfuegbar", "im_warenkorb"]
    assert [e[0] for e in _ereignisse()] == ["wieder_verfuegbar", "im_warenkorb"]


def test_warenkorb_fehler_wird_gemeldet(umgebung, monkeypatch):
    c, aid, gesendet = umgebung
    import ereignisse  # noqa: F401
    import rezepte
    a = c.get(f"/api/artikel/{aid}").json()
    rezepte.anlegen(a["shop_id"], "W", [{"aktion": "start", "url": a["url"]},
                                        {"aktion": "warenkorb", "url": "https://s.example.org/wk"}])
    c.put(f"/api/artikel/{aid}", json={"shop_id": a["shop_id"], "url": a["url"], "name": "A",
                                       "modus": "warenkorb"})
    monkeypatch.setattr(rezepte, "lauf_starten", lambda r, kaufen, url=None, fertig=None:
                        fertig({"status": "fehler", "meldung": "Knopf fehlt", "warenkorb_url": None}))
    _lauf(aid, "vorbestellung.html")
    _lauf(aid, "lieferbar.html")
    assert gesendet == ["wieder_verfuegbar", "warenkorb_fehler"]


def test_meldetexte_warenkorb():
    import melden
    import regeln
    from utctime import utcnow
    t = regeln.Treffer(art="im_warenkorb", artikel_id=1, name="Cap", url="https://s.example.org/wk",
                       preis=None, verfuegbar=True, zeit=utcnow(), arten=["im_warenkorb"])
    titel, text = melden.formulieren(t, "de")
    assert titel == "Cap liegt im Warenkorb" and "https://s.example.org/wk" in text
    t.art, t.arten = "warenkorb_fehler", ["warenkorb_fehler"]
    titel, _ = melden.formulieren(t, "en")
    assert "Cap" in titel


def test_protokoll_nur_angemeldet():
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app) as anonym:
        assert anonym.get("/api/protokoll").status_code == 401


def _ereignisse():
    import ereignisse
    import models
    from sqlalchemy import select
    with models.sitzung() as s:
        return [(e.art, e.zustellung, e.versuche, json.loads(e.ergebnis))
                for e in s.scalars(select(ereignisse.Ereignis).order_by(ereignisse.Ereignis.id))]


def _faellig_machen():
    import ereignisse
    import models
    from sqlalchemy import update
    from datetime import timedelta
    from utctime import utcnow
    with models.sitzung() as s:
        s.execute(update(ereignisse.Ereignis).values(naechster_versuch=utcnow() - timedelta(seconds=1)))
        s.commit()


def test_fehlgeschlagener_kanal_wird_nachgeholt(umgebung, monkeypatch):
    c, aid, _ = umgebung
    import ereignisse
    import melden
    aufrufe = []

    def senden(t, sprache="de", nur=None):
        aufrufe.append(nur)
        return {"pushover": False, "ntfy": True} if nur is None else {k: True for k in nur}

    monkeypatch.setattr(melden, "senden", senden)
    _lauf(aid, "vorbestellung.html")
    _lauf(aid, "lieferbar.html")
    assert _ereignisse() == [("wieder_verfuegbar", "offen", 1, {"pushover": False, "ntfy": True})]
    ereignisse.nachsenden()          # noch nicht faellig
    assert aufrufe == [None]
    _faellig_machen()
    ereignisse.nachsenden()
    assert aufrufe == [None, {"pushover"}]
    assert _ereignisse() == [("wieder_verfuegbar", "ok", 2, {"pushover": True, "ntfy": True})]


def test_abbruch_vor_dem_versand_wird_nachgeholt(umgebung, monkeypatch):
    """Dienst wird mitten im Versand beendet: der Treffer ist schon vermerkt und geht spaeter raus."""
    c, aid, _ = umgebung
    import ereignisse
    import melden

    class Abbruch(BaseException):
        pass

    def stirbt(t, sprache="de", nur=None):
        raise Abbruch()

    monkeypatch.setattr(melden, "senden", stirbt)
    _lauf(aid, "vorbestellung.html")
    with pytest.raises(Abbruch):
        _lauf(aid, "lieferbar.html")
    assert [e[:2] for e in _ereignisse()] == [("wieder_verfuegbar", "offen")]
    monkeypatch.setattr(melden, "senden", lambda t, sprache="de", nur=None: {"ntfy": True})
    _faellig_machen()
    ereignisse.nachsenden()
    assert _ereignisse()[0][1] == "ok"
    # Kein zweiter Treffer beim naechsten Lauf
    _lauf(aid, "lieferbar.html")
    assert len(_ereignisse()) == 1


def test_aufgeben_nach_hoechstzahl(umgebung, monkeypatch):
    c, aid, _ = umgebung
    import ereignisse
    import melden
    monkeypatch.setattr(melden, "senden", lambda t, sprache="de", nur=None: {"ntfy": False})
    _lauf(aid, "vorbestellung.html")
    _lauf(aid, "lieferbar.html")
    for _ in range(ereignisse.MAX_VERSUCHE + 3):
        _faellig_machen()
        ereignisse.nachsenden()
    art, zustellung, versuche, _ = _ereignisse()[0]
    assert zustellung == "fehlgeschlagen" and versuche == ereignisse.MAX_VERSUCHE


def test_planer_ruft_nachsenden_im_takt():
    import ereignisse
    import planer
    assert ereignisse.nachsenden in planer.je_takt


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
