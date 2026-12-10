"""
DR-37 - Shopsysteme.

Manche Shops liefern keine strukturierten Produktdaten (JSON-LD). Fuer sie
beschreibt ein System, wo Preis, Lagerhinweis und Kaufknopf auf der
Produktseite stehen. Systeme sind neutral nummeriert und werden am
SEITENAUFBAU erkannt, nie am Namen oder an der Adresse eines Shops:

  merkmale    Selektoren, die typisch fuer den Aufbau sind
  mindestens  wie viele davon zutreffen muessen
  preis       Selektoren fuer den Preis, der erste mit Wert gilt
  lager       Element mit dem Lagerhinweis (Text, siehe auswertung.LAGER_*)
  ausverkauft Element, das es nur bei ausverkauften Artikeln gibt
  kaufknopf   Element, das es nur gibt, wenn man kaufen kann

Beim ersten Artikel eines Shops probiert DR-37 alle Systeme an dessen
Produktseite aus (planer) und merkt sich das passende am Shop.
"""
from typing import Optional

from bs4 import BeautifulSoup

SYSTEME: dict = {
    "001": {
        "merkmale": ["#availability", "#corePrice_feature_div", "#add-to-cart-button",
                     "input#twister-plus-price-data-price", "#outOfStock", "#buybox",
                     "#productTitle", "#dp-container"],
        "mindestens": 2,
        # zuerst der maschinenlesbare Wert, dann der sichtbare Preis der Kaufbox
        "preis": ["input#twister-plus-price-data-price", "#corePrice_feature_div .a-offscreen",
                  "#corePriceDisplay_desktop_feature_div .a-offscreen", "#apex_desktop .a-offscreen",
                  "#price_inside_buybox", "#newBuyBoxPrice"],
        "lager": "#availability",
        "ausverkauft": "#outOfStock",
        "kaufknopf": "#add-to-cart-button, #buy-now-button",
    },
}


def _treffer(soup: BeautifulSoup, merkmale: list) -> int:
    n = 0
    for sel in merkmale:
        try:
            if soup.select_one(sel) is not None:
                n += 1
        except Exception:  # noqa: BLE001
            pass
    return n


def erkennen(html: str) -> Optional[str]:
    """Das System mit den meisten zutreffenden Merkmalen, oder None."""
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    bestes, punkte = None, 0
    for sid, s in SYSTEME.items():
        n = _treffer(soup, s["merkmale"])
        if n >= s["mindestens"] and n > punkte:
            bestes, punkte = sid, n
    return bestes


def liste() -> list[str]:
    return sorted(SYSTEME)
