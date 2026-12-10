"""DR-37 - Preis und Verfuegbarkeit aus einer Produktseite lesen."""
from decimal import Decimal
from types import SimpleNamespace

import hilfe

SEITEN = hilfe.WURZEL / "tests" / "seiten"


def _artikel(**sel):
    basis = {"preis_selektor": None, "ausverkauft_selektor": None, "kaufknopf_selektor": None, "url": None}
    basis.update(sel)
    return SimpleNamespace(**basis)


def _messen(datei, **sel):
    import auswertung
    return auswertung.messen((SEITEN / datei).read_text(encoding="utf-8"), _artikel(**sel))


def test_json_ld_preorder():
    m = _messen("vorbestellung.html")
    assert m.preis == Decimal("220.99")
    assert m.verfuegbar is False
    assert m.signale["schema"] == "PreOrder"
    assert m.vollstaendig is True


def test_json_ld_instock():
    m = _messen("lieferbar.html")
    assert m.preis == Decimal("66.99") and m.verfuegbar is True


def test_microdata_lieferbar():
    m = _messen("microdata-lieferbar.html")
    assert m.preis == Decimal("7.90") and m.verfuegbar is True
    assert m.signale["schema"] == "InStock" and m.signale["seitendaten"] is True
    assert m.vollstaendig is True


def test_microdata_ausverkauft():
    m = _messen("microdata-ausverkauft.html")
    assert m.preis == Decimal("12.50") and m.verfuegbar is False
    assert m.signale["schema"] == "OutOfStock"


def test_microdata_nur_im_produkt():
    """Preise ausserhalb des Produkts (z. B. Zubehoer-Kacheln) zaehlen nicht."""
    import auswertung
    html = (SEITEN / "microdata-lieferbar.html").read_text(encoding="utf-8").replace(
        "</body>", '<div itemscope itemtype="https://schema.org/Offer"><meta itemprop="price" content="1.00"></div></body>')
    html = html.replace('<meta itemprop="price" content="7.90">', "")
    assert auswertung.messen(html, _artikel()).preis is None


def test_seitendaten_signal():
    assert _messen("lieferbar.html").signale["seitendaten"] is True
    assert _messen("leer.html").signale["seitendaten"] is False
    assert _messen("marktplatz-lieferbar.html").signale["seitendaten"] is False


def test_mehrere_angebote():
    import auswertung
    html = (SEITEN / "mehrere-angebote.html").read_text()
    m = auswertung.messen(html, _artikel())
    assert m.preis == Decimal("54.90")
    nur_aggregat = html.split("</script>", 1)[1]
    assert auswertung.messen(nur_aggregat, _artikel()).preis == Decimal("12.50")


def test_preis_formate():
    import auswertung
    assert auswertung.preis_lesen("1.299,99 €") == Decimal("1299.99")
    assert auswertung.preis_lesen("220.99") == Decimal("220.99")
    assert auswertung.preis_lesen(220.99) == Decimal("220.99")
    assert auswertung.preis_lesen("EUR 1,299.00") == Decimal("1299.00")
    assert auswertung.preis_lesen("19,90") == Decimal("19.90")
    assert auswertung.preis_lesen("2.499") == Decimal("2499")
    assert auswertung.preis_lesen("kostenlos") is None


def test_meta_und_selektor_ohne_schema():
    m = _messen("ohne-schema.html", preis_selektor=".preis", ausverkauft_selektor=".status")
    assert m.preis == Decimal("1299.99")
    assert m.verfuegbar is False
    assert m.signale["ausverkauft"] is True


def test_ausverkauft_selektor_trifft():
    m = _messen("vorbestellung.html", ausverkauft_selektor="[class*=outOfStockBadgeTextColor]")
    assert m.signale["ausverkauft"] is True and m.verfuegbar is False


def test_ausverkauft_selektor_trifft_nicht():
    m = _messen("lieferbar.html", ausverkauft_selektor="[class*=outOfStockBadgeTextColor]")
    assert m.signale["ausverkauft"] is False and m.verfuegbar is True


def test_kaufknopf_aktiv():
    sel = 'button[data-testid="purchase"]:not([disabled])'
    assert _messen("vorbestellung.html", kaufknopf_selektor=sel).signale["kaufknopf"] is False
    assert _messen("lieferbar.html", kaufknopf_selektor=sel).signale["kaufknopf"] is True


def test_leere_seite():
    m = _messen("leer.html", preis_selektor=".preis")
    assert m.vollstaendig is False
    assert m.preis is None and m.verfuegbar is None


def test_kaputtes_json_ld_kein_absturz():
    import auswertung
    html = '<script type="application/ld+json">{kaputt</script>'
    assert auswertung.messen(html, _artikel()).vollstaendig is False


def _ld(obj) -> str:
    import json
    return f'<html><script type="application/ld+json">{json.dumps(obj)}</script></html>'


def test_produkt_in_kaufaktion_verschachtelt():
    """Grosser Elektronikhaendler: Product steckt in BuyAction.object, Preis als Zahl."""
    import auswertung
    html = _ld({"@context": "https://schema.org", "@type": "BuyAction",
                "object": {"@type": "Product", "name": "Konsole",
                           "offers": {"@type": "Offer", "priceCurrency": "EUR", "price": 649.99,
                                      "availability": "https://schema.org/OutOfStock"}}})
    m = auswertung.messen(html, _artikel())
    assert m.preis == Decimal("649.99")
    assert m.verfuegbar is False and m.signale["schema"] == "OutOfStock"
    assert m.vollstaendig is True


def test_produkt_typ_als_adresse_und_produktgruppe():
    import auswertung
    for typ in ("http://schema.org/Product", "https://schema.org/Product", "ProductGroup"):
        html = _ld({"@type": typ, "offers": {"price": "19,99", "priceCurrency": "EUR",
                                             "availability": "InStock"}})
        m = auswertung.messen(html, _artikel())
        assert m.preis == Decimal("19.99") and m.verfuegbar is True, typ


def test_tief_verschachtelt_endet():
    """Selbst sehr tiefe oder grosse Strukturen fuehren nicht zum Absturz."""
    import auswertung
    tief = {"@type": "Thing"}
    for _ in range(500):
        tief = {"@type": "Thing", "x": tief}
    assert auswertung.messen(_ld(tief), _artikel()).vollstaendig is False


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
