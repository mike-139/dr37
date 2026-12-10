"""
DR-37 - Preis und Verfuegbarkeit aus dem HTML einer Produktseite.

Reihenfolge, einfachstes zuerst:
  1. strukturierte Daten (JSON-LD, sonst Microdata; schema.org Product/Offer)
  2. Meta-Felder (product:price:amount, product:availability)
  3. Shopsystem des Shops (systeme.py), fuer Seiten ohne strukturierte Daten
  4. Selektoren des Shops, darueber die des Artikels (Preis, Ausverkauft, Kaufknopf)

Ein Selektor, der zutrifft, schlaegt das Schema: er beschreibt, was der
Shop sichtbar anzeigt. Findet die Seite gar nichts davon, ist die
Messung unvollstaendig - etwa eine CAPTCHA- oder Cookie-Seite. Eine
unvollstaendige Messung loest nie einen Treffer aus.
"""
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from bs4 import BeautifulSoup

VERFUEGBAR = {"InStock", "LimitedAvailability", "OnlineOnly", "InStoreOnly"}
NICHT_VERFUEGBAR = {"OutOfStock", "SoldOut", "PreOrder", "PreSale", "BackOrder",
                    "Discontinued", "Reserved"}


@dataclass
class Messung:
    preis: Optional[Decimal] = None
    verfuegbar: Optional[bool] = None
    signale: dict = field(default_factory=dict)
    vollstaendig: bool = False


def preis_lesen(wert: Any) -> Optional[Decimal]:
    """Zahl oder Text wie '1.299,99 €', 'EUR 1,299.00', '220.99' -> Decimal."""
    if isinstance(wert, (int, float)):
        return Decimal(str(wert))
    text = re.sub(r"[^\d.,]", "", str(wert or ""))
    if not re.search(r"\d", text):
        return None
    if "," in text and "." in text:
        dezimal = "," if text.rfind(",") > text.rfind(".") else "."
    elif "," in text:
        dezimal = "," if len(text.rsplit(",", 1)[1]) in (1, 2) else None
    elif "." in text:
        teile = text.split(".")
        dezimal = "." if len(teile) == 2 and len(teile[1]) in (1, 2) else None
    else:
        dezimal = None
    tausender = {",", "."} - {dezimal}
    for t in tausender:
        text = text.replace(t, "")
    if dezimal == ",":
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


MAX_TIEFE = 12


def _knoten(daten: Any):
    """
    Alle Objekte eines JSON-LD-Blocks, flache zuerst (Breitensuche). Produkte
    stecken nicht immer oben: in @graph, in Listen oder verschachtelt, etwa
    als BuyAction.object oder mainEntity. Flach zuerst, damit das Hauptprodukt
    vor verwandten Produkten weiter unten kommt.
    """
    ebene = [daten]
    for _ in range(MAX_TIEFE):
        naechste = []
        for x in ebene:
            if isinstance(x, list):
                naechste.extend(x)
            elif isinstance(x, dict):
                yield x
                naechste.extend(v for v in x.values() if isinstance(v, (dict, list)))
        if not naechste:
            return
        ebene = naechste


PRODUKT_TYPEN = {"Product", "ProductGroup", "IndividualProduct", "ProductModel"}


def _typ(obj: dict) -> list:
    t = obj.get("@type", [])
    t = t if isinstance(t, list) else [t]
    # "http://schema.org/Product" und "Product" gleich behandeln
    return [str(x).rstrip("/").rsplit("/", 1)[-1] for x in t]


def _angebot(offers: Any) -> Optional[dict]:
    if isinstance(offers, dict):
        return offers
    if isinstance(offers, list) and offers:
        eur = [o for o in offers if isinstance(o, dict) and o.get("priceCurrency") == "EUR"]
        return (eur or [o for o in offers if isinstance(o, dict)] or [None])[0]
    return None


def _schema(soup: BeautifulSoup) -> tuple[Optional[Decimal], Optional[str]]:
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            daten = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for obj in _knoten(daten):
            if not PRODUKT_TYPEN.intersection(_typ(obj)) or "offers" not in obj:
                continue
            o = _angebot(obj["offers"])
            if not o:
                continue
            roh = o.get("price", o.get("lowPrice"))
            preis = preis_lesen(roh) if roh is not None else None
            verf = str(o.get("availability", "")).rsplit("/", 1)[-1] or None
            return preis, verf
    return None, None


def _prop(scope, name: str):
    """Erstes itemprop `name` in diesem Scope, ohne in fremde Scopes abzusteigen."""
    for tag in scope.find_all(attrs={"itemprop": True}):
        if name not in str(tag.get("itemprop", "")).split():
            continue
        # gehoert der Treffer zu einem verschachtelten Scope, nicht zu diesem?
        eltern = tag.find_parent(attrs={"itemscope": True})
        if eltern is scope or (eltern is not None and _offer_in(scope, eltern)):
            return tag
    return None


def _offer_in(produkt, scope) -> bool:
    """scope ist ein Angebot (offers) direkt unter dem Produkt."""
    return ("offers" in str(scope.get("itemprop", "")).split()
            and scope.find_parent(attrs={"itemscope": True}) is produkt)


def _wert(tag) -> str:
    for attr in ("content", "href", "value"):
        if tag.get(attr):
            return str(tag[attr])
    return tag.get_text(" ", strip=True)


def _microdata(soup: BeautifulSoup) -> tuple[Optional[Decimal], Optional[str]]:
    for produkt in soup.find_all(attrs={"itemscope": True, "itemtype": True}):
        typen = {t.rstrip("/").rsplit("/", 1)[-1] for t in str(produkt["itemtype"]).split()}
        if not PRODUKT_TYPEN.intersection(typen):
            continue
        p = _prop(produkt, "price") or _prop(produkt, "lowPrice")
        v = _prop(produkt, "availability")
        if p is None and v is None:
            continue
        preis = preis_lesen(_wert(p)) if p is not None else None
        verf = _wert(v).rstrip("/").rsplit("/", 1)[-1] or None if v is not None else None
        return preis, verf
    return None, None


def _meta(soup: BeautifulSoup, name: str) -> Optional[str]:
    tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
    return tag.get("content") if tag else None


def _trifft(soup: BeautifulSoup, selektor: Optional[str]) -> Optional[bool]:
    if not selektor:
        return None
    try:
        return soup.select_one(selektor) is not None
    except Exception:  # noqa: BLE001  ungueltiger Selektor zaehlt als "nicht gefunden"
        return False


# Lagerhinweise in Worten, fuer jeden Shop gleich
LAGER_JA = re.compile(r"auf lager|in stock|en stock|disponibile|op voorraad|dostępny", re.I)
LAGER_NEIN = re.compile(r"nicht verf[üu]gbar|currently unavailable|out of stock|erscheint am|"
                        r"vorbestell|pre-?order|nicht auf lager|actuellement indisponible|ausverkauft|"
                        r"sold out", re.I)


def _system_anwenden(soup: BeautifulSoup, sid: str, v: dict, m: "Messung") -> Optional[Decimal]:
    preis = None
    for sel in v["preis"]:
        tag = soup.select_one(sel)
        if tag is None:
            continue
        roh = tag.get("value") if tag.name == "input" else tag.get_text(" ", strip=True)
        preis = preis_lesen(roh) if roh else None
        if preis:
            break
    lager = soup.select_one(v["lager"])
    text = lager.get_text(" ", strip=True) if lager else ""
    if text and LAGER_NEIN.search(text):
        m.verfuegbar = False
    elif text and LAGER_JA.search(text):
        m.verfuegbar = True
    if v.get("ausverkauft") and soup.select_one(v["ausverkauft"]) is not None:
        m.verfuegbar = False
    knopf = soup.select_one(v["kaufknopf"]) is not None
    m.signale["kaufknopf"] = True if knopf else None
    m.signale["system"] = sid
    return preis


def _erster(*werte):
    return next((w for w in werte if w), None)


def messen(html: str, artikel, shop=None) -> Messung:
    soup = BeautifulSoup(html or "", "lxml")
    m = Messung()
    preis, verf = _schema(soup)
    if preis is None and verf is None:
        preis, verf = _microdata(soup)
    m.signale["schema"] = verf
    if verf in VERFUEGBAR:
        m.verfuegbar = True
    elif verf in NICHT_VERFUEGBAR:
        m.verfuegbar = False

    if preis is None:
        meta = _meta(soup, "product:price:amount") or _meta(soup, "og:price:amount")
        preis = preis_lesen(meta) if meta else None
    if m.verfuegbar is None:
        meta_v = (_meta(soup, "product:availability") or "").lower().replace(" ", "")
        if meta_v in ("instock", "available"):
            m.verfuegbar = True
        elif meta_v in ("oos", "outofstock", "soldout"):
            m.verfuegbar = False
    # Liefert die Seite selbst Produktdaten (strukturiert oder als Meta-Angabe)?
    m.signale["seitendaten"] = preis is not None or m.verfuegbar is not None

    import systeme
    sid = getattr(shop, "system", None) if shop is not None else None
    if sid and sid in systeme.SYSTEME and preis is None and verf is None:
        preis = _system_anwenden(soup, sid, systeme.SYSTEME[sid], m)

    # Selektoren: der des Artikels vor dem des Shops
    sel_preis = _erster(artikel.preis_selektor, getattr(shop, "sel_preis", None))
    sel_aus = _erster(artikel.ausverkauft_selektor, getattr(shop, "sel_ausverkauft", None))
    sel_kauf = _erster(artikel.kaufknopf_selektor, getattr(shop, "sel_kaufknopf", None))

    if sel_preis:
        try:
            tag = soup.select_one(sel_preis)
        except Exception:  # noqa: BLE001
            tag = None
        if tag is not None:
            preis = preis_lesen(tag.get_text(" ", strip=True)) or preis

    ausverkauft = _trifft(soup, sel_aus)
    kaufknopf = _trifft(soup, sel_kauf)
    if kaufknopf is None:
        kaufknopf = m.signale.get("kaufknopf")      # aus dem Shopsystem
    m.signale["ausverkauft"] = ausverkauft
    m.signale["kaufknopf"] = kaufknopf
    if ausverkauft is True:
        m.verfuegbar = False
    elif ausverkauft is False and m.verfuegbar is None:
        m.verfuegbar = True if kaufknopf else m.verfuegbar

    m.preis = preis
    m.vollstaendig = (preis is not None or verf is not None or ausverkauft is True
                      or kaufknopf is True or m.verfuegbar is not None)
    return m
