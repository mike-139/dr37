"""DR-37 - Regeln: Treffer nur bei Wechsel, nie aus unvollstaendigen Messungen."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

import hilfe

SEITEN = hilfe.WURZEL / "tests" / "seiten"


def _a(**k):
    basis = dict(id=1, name="A", url="https://s.example.org/p", status="aktiv",
                 preisgrenze=None, preisfall_prozent=None, melden_verfuegbar=True)
    basis.update(k)
    return SimpleNamespace(**basis)


def _m(verfuegbar=None, preis=None, vollstaendig=True, kaufknopf=None):
    import json
    from utctime import utcnow
    return SimpleNamespace(verfuegbar=verfuegbar, preis=Decimal(preis) if preis else None,
                           vollstaendig=vollstaendig, zeit=utcnow(),
                           signal_dict={"kaufknopf": kaufknopf}, signale=json.dumps({"kaufknopf": kaufknopf}))


def _arten(treffer):
    return sorted(t.art for t in treffer)


def test_nur_bei_wechsel():
    import regeln
    assert _arten(regeln.pruefen(_a(), _m(False), _m(True))) == ["wieder_verfuegbar"]
    assert regeln.pruefen(_a(), _m(True), _m(True)) == []


def test_erste_messung_verfuegbar_ist_treffer():
    import regeln
    assert _arten(regeln.pruefen(_a(), None, _m(True))) == ["wieder_verfuegbar"]


def test_preis_unter_grenze():
    import regeln
    a = _a(preisgrenze=Decimal("200"))
    assert _arten(regeln.pruefen(a, _m(True, "220.99"), _m(True, "199.99"))) == ["preis_unter"]
    assert regeln.pruefen(a, _m(True, "199.99"), _m(True, "189.99")) == []


def test_preisfall_prozent():
    import regeln
    a = _a(preisfall_prozent=10)
    assert _arten(regeln.pruefen(a, _m(True, "100"), _m(True, "90"))) == ["preisfall"]
    assert regeln.pruefen(a, _m(True, "100"), _m(True, "91")) == []


def test_kaufknopf_aktiv():
    import regeln
    t = regeln.pruefen(_a(), _m(False, kaufknopf=False), _m(False, kaufknopf=True))
    assert _arten(t) == ["kaufknopf_aktiv"]


def test_unvollstaendig_kein_treffer():
    import regeln
    assert regeln.pruefen(_a(), _m(False), _m(None, vollstaendig=False)) == []


def test_erledigt_kein_treffer():
    import regeln
    assert regeln.pruefen(_a(status="erledigt"), _m(False), _m(True)) == []


def test_treffer_enthaelt_link_und_preis():
    import regeln
    t = regeln.pruefen(_a(), _m(False), _m(True, "66.99"))[0]
    assert t.url == "https://s.example.org/p" and t.preis == Decimal("66.99")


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


def _lauf(aid, html=None, fehler=None):
    import abruf
    import artikel
    import models
    import planer
    import regeln
    vorher, jetzt = planer.pruefe_artikel(aid, holen=lambda u, a: abruf.Abrufergebnis(200, html, fehler))
    with models.sitzung() as s:
        return regeln.pruefen(s.get(artikel.Artikel, aid), vorher, jetzt)


def test_kein_doppelter_treffer_nach_neustart(artikel_id):
    html = (SEITEN / "lieferbar.html").read_text()
    assert _arten(_lauf(artikel_id, html)) == ["wieder_verfuegbar"]
    # neuer Prozess: nichts im Speicher, Zustand nur aus der Datenbank
    import importlib
    import planer
    import regeln
    importlib.reload(regeln)
    planer._plan.clear()
    assert _lauf(artikel_id, html) == []


def test_kein_doppelter_treffer_nach_abruffehler(artikel_id):
    html = (SEITEN / "lieferbar.html").read_text()
    _lauf(artikel_id, html)
    assert _lauf(artikel_id, fehler="HTTP 503") == []
    assert _lauf(artikel_id, html) == []


def _messung_eintragen(aid, **werte):
    import json
    import models
    import planer
    from utctime import utcnow
    with models.sitzung() as s:
        s.add(planer.Messung(artikel_id=aid, zeit=utcnow(), vollstaendig=True, abruf_ok=True,
                             preis=werte.get("preis"), verfuegbar=werte.get("verfuegbar"),
                             signale=json.dumps({"kaufknopf": werte.get("kaufknopf")})))
        s.commit()


def test_kein_doppelter_treffer_nach_unbekannter_verfuegbarkeit(artikel_id):
    """Verfuegbar, dann eine vollstaendige Messung ohne Verfuegbarkeit, dann wieder verfuegbar."""
    html = (SEITEN / "lieferbar.html").read_text()
    assert _arten(_lauf(artikel_id, html)) == ["wieder_verfuegbar"]
    _messung_eintragen(artikel_id, verfuegbar=None, preis=Decimal("10.00"))
    assert _lauf(artikel_id, html) == []


def test_kein_doppelter_kaufknopf_nach_unbekanntem_signal(artikel_id):
    _messung_eintragen(artikel_id, verfuegbar=True, kaufknopf=True)
    _messung_eintragen(artikel_id, verfuegbar=True, kaufknopf=None)
    import planer
    import models
    with models.sitzung() as s:
        aus = planer.ausgangszustand(s, artikel_id)
    assert aus.signal_dict.get("kaufknopf") is True
    assert aus.verfuegbar is True


def test_preis_unter_nicht_doppelt_nach_fehlendem_preis(artikel_id):
    _messung_eintragen(artikel_id, verfuegbar=True, preis=Decimal("5.00"))
    _messung_eintragen(artikel_id, verfuegbar=True, preis=None)
    import planer
    import models
    with models.sitzung() as s:
        assert planer.ausgangszustand(s, artikel_id).preis == Decimal("5.00")


def test_ohne_vollstaendige_messung_kein_ausgangszustand(artikel_id):
    import planer
    import models
    with models.sitzung() as s:
        assert planer.ausgangszustand(s, artikel_id) is None


def test_verfuegbarkeit_melden_abschaltbar():
    """Wer nur auf den Preis wartet, bekommt keine Verfuegbarkeitsmeldung."""
    import regeln
    a = _a(melden_verfuegbar=False, preisgrenze=Decimal("50"))
    assert regeln.pruefen(a, _m(False, "60"), _m(True, "60")) == []
    assert regeln.pruefen(a, _m(True, "60", kaufknopf=False), _m(True, "60", kaufknopf=True)) == []
    assert _arten(regeln.pruefen(a, _m(True, "60"), _m(True, "45"))) == ["preis_unter"]


def test_verfuegbarkeit_melden_ist_standard():
    import regeln
    assert _arten(regeln.pruefen(_a(), _m(False), _m(True))) == ["wieder_verfuegbar"]


def test_mehrere_signale_eine_meldung():
    """Verfuegbar + Kaufknopf (+ Preisgrenze) in derselben Pruefung = EIN Treffer."""
    import regeln
    a = _a(preisgrenze=Decimal("50"))
    t = regeln.pruefen(a, _m(False, "60", kaufknopf=False), _m(True, "45", kaufknopf=True))
    assert len(t) == 1
    assert t[0].art == "wieder_verfuegbar"
    assert t[0].arten == ["wieder_verfuegbar", "kaufknopf_aktiv", "preis_unter"]


def test_meldetext_nennt_alle_signale():
    import melden
    import regeln
    a = _a(preisgrenze=Decimal("50"))
    t = regeln.pruefen(a, _m(False, "60", kaufknopf=False), _m(True, "45", kaufknopf=True))[0]
    titel, text = melden.formulieren(t, "de")
    assert titel == "A ist verfügbar"
    assert "Kaufen ist freigeschaltet" in text and "unter deiner Preisgrenze" in text
    assert "45,00 €" in text and t.url in text


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
