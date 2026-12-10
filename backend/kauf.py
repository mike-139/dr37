"""
DR-37 - Kaufen.

Ein Kauf spielt das Kauf-Rezept des Shops mit der Adresse des Artikels ab
und drueckt am Ende den Kaufknopf. Ausgeloest wird er von Hand (Knopf in
der Artikelzeile, doppelt bestaetigt) oder automatisch bei einem Treffer
im Modus "kaufen".

Vorher wird geprueft: Notaus, Kauf-Rezept vorhanden, Artikel aktiv,
Stueckzahl-Limit, Tageslimit (Euro oder Anzahl). Jede Sperre kommt mit
einem lesbaren Grund zurueck.

Meldungen (immer mit Shop und Artikel):
  kauf_ausgeloest  sofort nach dem Klick auf den Kaufknopf; wer per
                   Banking-App freigibt, macht das jetzt
  kauf_beendet     wenn sich die Seite beruhigt hat, mit der letzten Adresse
  kauf_fehler      der Kauf kam nicht bis zum Kaufknopf, mit Grund

Gezaehlt (Stueckzahl, Tageslimit) wird ab dem Klick auf den Kaufknopf. Ob
die Bestellung wirklich durch ist, kann DR-37 nicht sicher erkennen.
"""
import logging
from datetime import datetime, time as dtime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import ForeignKey, Integer, Numeric, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column

import einstellungen
import konto
import models
from utctime import UTCDateTime, utcnow

log = logging.getLogger("dr37.kauf")

TAGESLIMIT = "kauf_tageslimit"
ZAEHLT = ("ausgeloest", "beendet")


class Kauf(models.Basis):
    __tablename__ = "kauf"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zeit = mapped_column(UTCDateTime, nullable=False)
    artikel_id: Mapped[Optional[int]] = mapped_column(ForeignKey("artikel.id", ondelete="SET NULL"),
                                                      nullable=True)
    shop: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(200))
    preis: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), nullable=True)
    ausloeser: Mapped[str] = mapped_column(String(16))          # hand | automatik
    status: Mapped[str] = mapped_column(String(16))             # laeuft | ausgeloest | beendet | fehler
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    meldung: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Kaufsperre(Exception):
    pass


# ----------------------------------------------------------------------
# Einstellungen
# ----------------------------------------------------------------------
def tageslimit() -> tuple[str, Optional[Decimal]]:
    roh = einstellungen.lesen(TAGESLIMIT)
    if not roh:
        return "keins", None
    return roh["art"], Decimal(roh["wert"])


def _heute_ab() -> datetime:
    """Beginn des heutigen Tages in Ortszeit des Servers, als UTC."""
    jetzt = datetime.now().astimezone()
    return datetime.combine(jetzt.date(), dtime.min, tzinfo=jetzt.tzinfo).astimezone(timezone.utc)


def _letzter_preis(s, artikel_id: int) -> Optional[Decimal]:
    import planer
    return s.scalar(select(planer.Messung.preis).where(planer.Messung.artikel_id == artikel_id,
                                                       planer.Messung.preis.is_not(None))
                    .order_by(planer.Messung.zeit.desc()).limit(1))


def sperrgrund(s, a) -> Optional[str]:
    import mqtt
    import rezepte
    if mqtt.notaus_aktiv():
        return "Notaus ist aktiv."
    if rezepte.rezept_fuer(a.shop_id, "kaufen") is None:
        return "Für diesen Shop gibt es kein Kauf-Rezept."
    if a.status != "aktiv":
        return "Artikel ist erledigt."
    if a.gekauft >= a.stueckzahl_limit:
        return "Stückzahl-Limit erreicht."
    art, wert = tageslimit()
    if art != "keins":
        heute = select(Kauf).where(Kauf.zeit >= _heute_ab(), Kauf.status.in_(ZAEHLT))
        if art == "anzahl":
            if s.scalar(select(func.count()).select_from(heute.subquery())) >= wert:
                return "Tageslimit erreicht."
        else:
            preis = _letzter_preis(s, a.id)
            if preis is None:
                return "Preis unbekannt, Tageslimit in Euro nicht prüfbar."
            summe = sum((k.preis or Decimal(0)) for k in s.scalars(heute))
            if summe + preis > wert:
                return "Tageslimit erreicht."
    return None


# ----------------------------------------------------------------------
# Ablauf
# ----------------------------------------------------------------------
def _melden(art: str, k: "Kauf", url: str, grund: Optional[str] = None) -> None:
    import ereignisse
    import regeln
    t = regeln.Treffer(art=art, artikel_id=k.artikel_id, name=k.name, url=url, preis=k.preis,
                       verfuegbar=True, zeit=utcnow(), arten=[art], grund=grund, shop=k.shop)
    ereignisse._melden(t, einstellungen.lesen("sprache", "de"))


def _kopie(kid: int) -> "Kauf":
    with models.sitzung() as s:
        k = s.get(Kauf, kid)
        s.expunge(k)
        return k


def _geklickt(kid: int):
    def f(stand: dict) -> None:
        import artikel
        with models.sitzung() as s:
            k = s.get(Kauf, kid)
            k.status = "ausgeloest"
            a = s.get(artikel.Artikel, k.artikel_id) if k.artikel_id else None
            if a is not None:
                a.gekauft += 1
                if a.gekauft >= a.stueckzahl_limit:
                    a.status = "erledigt"
            s.commit()
        k = _kopie(kid)
        _melden("kauf_ausgeloest", k, k.url or "")
    return f


def _fertig(kid: int):
    def f(stand: dict) -> None:
        with models.sitzung() as s:
            k = s.get(Kauf, kid)
            if k.status == "laeuft":
                k.status, k.meldung = "fehler", stand.get("meldung") or "unbekannter Fehler"
            else:
                k.status, k.url = "beendet", stand.get("url") or k.url
            s.commit()
        k = _kopie(kid)
        if k.status == "fehler":
            _melden("kauf_fehler", k, k.url or "", grund=k.meldung)
        else:
            _melden("kauf_beendet", k, k.url or "")
    return f


def starten(artikel_id: int, ausloeser: str) -> int:
    """Kauf anstossen. Wirft Kaufsperre mit lesbarem Grund."""
    import artikel
    import rezepte
    import shops
    with models.sitzung() as s:
        a = s.get(artikel.Artikel, artikel_id)
        if a is None:
            raise Kaufsperre("Artikel nicht gefunden.")
        grund = sperrgrund(s, a)
        shop = s.get(shops.Shop, a.shop_id)
        k = Kauf(zeit=utcnow(), artikel_id=a.id, shop=shop.name if shop else "", name=a.name,
                 preis=_letzter_preis(s, a.id), ausloeser=ausloeser,
                 status="fehler" if grund else "laeuft", url=a.url, meldung=grund)
        s.add(k)
        s.commit()
        kid, url, shop_id = k.id, a.url, a.shop_id
    if grund:
        raise Kaufsperre(grund)
    rid = rezepte.rezept_fuer(shop_id, "kaufen")
    try:
        rezepte.lauf_starten(rid, kaufen=True, url=url, fertig=_fertig(kid), nach_klick=_geklickt(kid))
    except HTTPException as e:
        with models.sitzung() as s:
            k = s.get(Kauf, kid)
            k.status, k.meldung = "fehler", str(e.detail)
            s.commit()
        raise Kaufsperre(str(e.detail)) from None
    return kid


def darf_ausloesen(a, t) -> bool:
    """Nur bei sicher verfuegbarem Artikel und, falls gesetzt, nicht ueber der Preisgrenze."""
    if t.verfuegbar is not True:
        return False
    if a.preisgrenze is not None and (t.preis is None or t.preis > a.preisgrenze):
        return False
    return True


def bei_treffer(artikel_id: int, t) -> None:
    """Modus kaufen: nach einem Treffer kaufen; eine Sperre wird gemeldet."""
    import artikel
    with models.sitzung() as s:
        a = s.get(artikel.Artikel, artikel_id)
        if a is None or not darf_ausloesen(a, t):
            return
    try:
        starten(artikel_id, "automatik")
    except Kaufsperre as e:
        with models.sitzung() as s:
            k = s.scalar(select(Kauf).where(Kauf.artikel_id == artikel_id).order_by(Kauf.id.desc()).limit(1))
            s.expunge(k)
        _melden("kauf_fehler", k, k.url or "", grund=str(e))


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------
def _einrichtung_fertig():
    import einrichtung
    einrichtung.fertig()


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


class KaufAuftrag(BaseModel):
    bestaetigt: bool = False


class KaufEinstellungen(BaseModel):
    notaus: bool = False
    tageslimit_art: str = "keins"
    tageslimit_wert: Optional[str] = None


@router.post("/api/artikel/{aid}/kaufen", dependencies=[Depends(_einrichtung_fertig)])
def kaufen_von_hand(aid: int, d: KaufAuftrag, request: Request):
    if not d.bestaetigt:
        raise HTTPException(422, "Kauf muss bestätigt werden.")
    import konto
    konto.protokoll("Kauf von Hand ausgeloest", konto._quelle(request), artikel=aid)
    try:
        return {"id": starten(aid, "hand")}
    except Kaufsperre as e:
        raise HTTPException(409, str(e)) from None


@router.get("/api/artikel/{aid}/kriterien")
def kriterien(aid: int):
    """Sind Kauf- bzw. Warenkorb-Bedingungen mit der letzten Messung schon erfuellt?"""
    import artikel
    import planer
    with models.sitzung() as s:
        a = s.get(artikel.Artikel, aid)
        if a is None:
            raise HTTPException(404, "Artikel nicht gefunden")
        m = s.scalar(select(planer.Messung).where(planer.Messung.artikel_id == aid,
                                                  planer.Messung.vollstaendig.is_(True))
                     .order_by(planer.Messung.zeit.desc()).limit(1))
        if m is None:
            return {"gemessen": False, "erfuellt": False, "preis": None, "verfuegbar": None}
        erfuellt = m.verfuegbar is True and (a.preisgrenze is None or (m.preis is not None and m.preis <= a.preisgrenze))
        return {"gemessen": True, "erfuellt": erfuellt,
                "preis": str(m.preis) if m.preis is not None else None, "verfuegbar": m.verfuegbar}


@router.post("/api/artikel/{aid}/warenkorb", dependencies=[Depends(_einrichtung_fertig)])
def warenkorb_von_hand(aid: int, d: KaufAuftrag):
    """Warenkorb-Rezept jetzt abspielen (z. B. Kriterien schon beim Anlegen erfuellt)."""
    import artikel
    import ereignisse
    import regeln
    import rezepte
    if not d.bestaetigt:
        raise HTTPException(422, "Muss bestätigt werden.")
    with models.sitzung() as s:
        a = s.get(artikel.Artikel, aid)
        if a is None:
            raise HTTPException(404, "Artikel nicht gefunden")
        if rezepte.warenkorb_rezept(a.shop_id) is None:
            raise HTTPException(409, "Für diesen Shop gibt es kein Warenkorb-Rezept.")
        t = regeln.Treffer(art="wieder_verfuegbar", artikel_id=a.id, name=a.name, url=a.url,
                           preis=_letzter_preis(s, a.id), verfuegbar=True, zeit=utcnow(), arten=["wieder_verfuegbar"])
        shop_id, url = a.shop_id, a.url
    ereignisse._warenkorb_vorbereiten(shop_id, url, t, einstellungen.lesen("sprache", "de"))
    return {"ok": True}


@router.get("/api/einstellungen/kauf")
def kauf_einstellungen():
    import mqtt
    art, wert = tageslimit()
    return {"notaus": mqtt.notaus_aktiv(), "tageslimit_art": art,
            "tageslimit_wert": str(wert) if wert is not None else None}


@router.put("/api/einstellungen/kauf")
def kauf_einstellungen_setzen(d: KaufEinstellungen):
    import mqtt
    if d.tageslimit_art not in ("keins", "euro", "anzahl"):
        raise HTTPException(422, "Tageslimit: keins, euro oder anzahl")
    if d.tageslimit_art == "keins":
        einstellungen.schreiben(TAGESLIMIT, None)
    else:
        try:
            wert = Decimal(str(d.tageslimit_wert).replace(",", "."))
        except (InvalidOperation, TypeError, ValueError):
            raise HTTPException(422, "Tageslimit braucht einen Wert.") from None
        if wert <= 0 or (d.tageslimit_art == "anzahl" and wert != wert.to_integral_value()):
            raise HTTPException(422, "Tageslimit: Wert ungültig.")
        einstellungen.schreiben(TAGESLIMIT, {"art": d.tageslimit_art, "wert": str(wert)})
    einstellungen.schreiben("notaus", d.notaus)
    mqtt.verbindung.senden([(mqtt.NOTAUS, "ON" if d.notaus else "OFF")])
    return kauf_einstellungen()


@router.get("/api/kaeufe")
def kaeufe():
    with models.sitzung() as s:
        return [{"id": k.id, "zeit": k.zeit.isoformat(), "artikel_id": k.artikel_id, "shop": k.shop,
                 "name": k.name, "preis": str(k.preis) if k.preis is not None else None,
                 "ausloeser": k.ausloeser, "status": k.status, "url": k.url, "meldung": k.meldung}
                for k in s.scalars(select(Kauf).order_by(Kauf.id.desc()).limit(200))]


def status_fuer(s, a) -> dict:
    grund = sperrgrund(s, a)
    return {"moeglich": grund is None, "grund": grund}

