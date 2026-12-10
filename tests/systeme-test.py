"""DR-37 - Shopsysteme: neutral nummeriert, erkannt am Seitenaufbau."""
from decimal import Decimal
from types import SimpleNamespace

import hilfe

SEITEN = hilfe.WURZEL / "tests" / "seiten"


def _html(datei):
    return (SEITEN / datei).read_text(encoding="utf-8")


def _artikel(**sel):
    d = {"preis_selektor": None, "ausverkauft_selektor": None, "kaufknopf_selektor": None}
    d.update(sel)
    return SimpleNamespace(**d)


def _shop(system=None, **sel):
    d = {"system": system, "sel_preis": None, "sel_ausverkauft": None, "sel_kaufknopf": None}
    d.update(sel)
    return SimpleNamespace(**d)


def test_ids_sind_neutral():
    import systeme
    assert systeme.SYSTEME and all(k.isdigit() and len(k) == 3 for k in systeme.SYSTEME)
    assert all(set(v) >= {"merkmale", "preis", "lager", "kaufknopf"} for v in systeme.SYSTEME.values())


def test_erkennen_am_aufbau():
    import systeme
    assert systeme.erkennen(_html("marktplatz-lieferbar.html")) == "001"
    assert systeme.erkennen(_html("marktplatz-ausverkauft.html")) == "001"


def test_nichts_erkannt():
    import systeme
    for datei in ("lieferbar.html", "leer.html", "ohne-schema.html"):
        assert systeme.erkennen(_html(datei)) is None, datei
    assert systeme.erkennen("") is None


def test_messen_mit_system_des_shops():
    import auswertung
    m = auswertung.messen(_html("marktplatz-lieferbar.html"), _artikel(), _shop("001"))
    assert m.preis == Decimal("54.99") and m.verfuegbar is True
    assert m.signale["kaufknopf"] is True and m.signale["system"] == "001"
    m = auswertung.messen(_html("marktplatz-ausverkauft.html"), _artikel(), _shop("001"))
    assert m.verfuegbar is False and m.vollstaendig is True


def test_ohne_system_keine_sonderbehandlung():
    import auswertung
    m = auswertung.messen(_html("marktplatz-lieferbar.html"), _artikel(), _shop(None))
    assert m.signale.get("system") is None


def test_selektoren_des_shops_und_des_artikels():
    """Reihenfolge: Artikel vor Shop vor System."""
    import auswertung
    html = _html("marktplatz-lieferbar.html")
    shop = _shop("001", sel_ausverkauft="#add-to-cart-button")
    assert auswertung.messen(html, _artikel(), shop).verfuegbar is False
    shop = _shop(None, sel_preis="#corePrice_feature_div .a-offscreen")
    assert auswertung.messen(html, _artikel(), shop).preis == Decimal("54.99")
    art = _artikel(preis_selektor="#corePrice_feature_div .a-offscreen")
    assert auswertung.messen(html, art, _shop(None, sel_preis="#gibtsnicht")).preis == Decimal("54.99")


def test_lagerhinweis_varianten():
    import auswertung
    for text, erwartet in (("Nur noch 3 auf Lager (mehr ist unterwegs).", True),
                           ("Auf Lager.", True), ("In stock", True),
                           ("Derzeit nicht verfügbar.", False), ("Currently unavailable.", False),
                           ("Dieser Artikel erscheint am 12. März 2027.", False),
                           ("Gewöhnlich versandfertig in 1 bis 2 Monaten.", None)):
        html = f'<div id="availability"><span>{text}</span></div>'
        assert auswertung.messen(html, _artikel(), _shop("001")).verfuegbar is erwartet, text


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
