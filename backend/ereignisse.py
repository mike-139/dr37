"""
DR-37 - was nach jeder Messung passiert.

Regeln pruefen, jeden Treffer melden und protokollieren. Haengt sich beim
Import in planer.nach_messung ein.

Ein Treffer wird VOR dem Versand als Ereignis mit Zustellung "offen"
gespeichert. Faellt ein Kanal aus oder endet der Dienst mitten im Versand,
holt nachsenden() (im Takt des Planers) das fuer die betroffenen Kanaele
nach - die Messung ist da schon Ausgangszustand, ein neuer Treffer kaeme
nie mehr. Nach MAX_VERSUCHE gilt die Zustellung als fehlgeschlagen.
"""
import json
import logging
from datetime import timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy import Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

import artikel as artikel_mod
import einstellungen
import konto
import melden
import models
import mqtt
import planer
import regeln
from utctime import UTCDateTime, utcnow

log = logging.getLogger("dr37.ereignisse")

# Weitere Empfaenger (MQTT) haengen sich hier ein: f(treffer)
weitere: list = []


class Ereignis(models.Basis):
    __tablename__ = "ereignis"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zeit = mapped_column(UTCDateTime, nullable=False, index=True)
    artikel_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    art: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text, default="")
    ergebnis: Mapped[str] = mapped_column(Text, default="{}")
    daten: Mapped[str] = mapped_column(Text, default="{}")          # Treffer zum Nachsenden
    zustellung: Mapped[str] = mapped_column(String(16), default="ok")  # ok | offen | fehlgeschlagen
    versuche: Mapped[int] = mapped_column(Integer, default=0)
    naechster_versuch = mapped_column(UTCDateTime, nullable=True, index=True)


MAX_VERSUCHE = 30
ABSTAND = timedelta(seconds=60)


def _treffer_daten(t) -> str:
    return json.dumps({"art": t.art, "arten": list(t.arten or [t.art]),
                       "artikel_id": t.artikel_id, "name": t.name, "url": t.url,
                       "preis": str(t.preis) if t.preis is not None else None,
                       "verfuegbar": t.verfuegbar, "zeit": t.zeit.isoformat(),
                       "grund": getattr(t, "grund", None), "shop": getattr(t, "shop", None)})


def _treffer_aus(daten: str):
    from datetime import datetime
    d = json.loads(daten)
    return regeln.Treffer(art=d["art"], artikel_id=d["artikel_id"], name=d["name"], url=d["url"],
                          preis=Decimal(d["preis"]) if d["preis"] is not None else None,
                          verfuegbar=d["verfuegbar"], zeit=datetime.fromisoformat(d["zeit"]),
                          arten=d.get("arten") or [d["art"]], grund=d.get("grund"),
                          shop=d.get("shop"))


def _zustellung_vermerken(eid: int, neu: dict) -> None:
    with models.sitzung() as s:
        e = s.get(Ereignis, eid)
        ergebnis = {**json.loads(e.ergebnis or "{}"), **neu}
        e.ergebnis = json.dumps(ergebnis)
        e.versuche += 1
        if all(ergebnis.values()):
            e.zustellung, e.naechster_versuch = "ok", None
        elif e.versuche >= MAX_VERSUCHE:
            e.zustellung, e.naechster_versuch = "fehlgeschlagen", None
        else:
            e.zustellung, e.naechster_versuch = "offen", utcnow() + ABSTAND
        s.commit()


def _melden(t, sprache: str) -> None:
    """Treffer vermerken, senden, an weitere Empfaenger (MQTT) geben."""
    # Zuerst vermerken, dann senden: so geht ein Treffer auch bei einem
    # Abbruch mitten im Versand nicht verloren.
    with models.sitzung() as s:
        e = Ereignis(zeit=t.zeit, artikel_id=t.artikel_id, art=t.art,
                     text=f"{t.name} {t.preis or ''}".strip(), ergebnis="{}",
                     daten=_treffer_daten(t), zustellung="offen", versuche=0,
                     naechster_versuch=utcnow() + ABSTAND)
        s.add(e)
        s.commit()
        eid = e.id
    try:
        ergebnis = melden.senden(t, sprache)
    except Exception:  # noqa: BLE001
        log.exception("Meldung fehlgeschlagen")
        ergebnis = {"versand": False}
    _zustellung_vermerken(eid, ergebnis)
    for f in weitere:
        try:
            f(t)
        except Exception:  # noqa: BLE001
            log.exception("Weiterer Empfaenger fehlgeschlagen")


def _warenkorb_vorbereiten(shop_id: int, url: str, t, sprache: str) -> None:
    """Modus warenkorb: Rezept abspielen, danach zweite Meldung mit dem Warenkorb-Link."""
    import rezepte
    from dataclasses import replace

    import shops
    with models.sitzung() as s:
        shop = s.get(shops.Shop, shop_id)
        t = replace(t, shop=shop.name if shop else None)

    def fertig(stand: dict) -> None:
        if stand.get("status") == "ok":
            neu = replace(t, art="im_warenkorb", arten=["im_warenkorb"], zeit=utcnow(),
                          url=stand.get("warenkorb_url") or url)
        else:
            neu = replace(t, art="warenkorb_fehler", arten=["warenkorb_fehler"], zeit=utcnow(),
                          grund=stand.get("meldung") or "")
        _melden(neu, sprache)

    rid = rezepte.warenkorb_rezept(shop_id)
    if rid is None:
        fertig({"status": "fehler", "meldung": "Kein Warenkorb-Rezept"})
        return
    try:
        rezepte.lauf_starten(rid, kaufen=False, url=url, fertig=fertig)
    except Exception as e:  # noqa: BLE001  z. B. es laeuft schon ein Rezept
        fertig({"status": "fehler", "meldung": getattr(e, "detail", None) or type(e).__name__})


def verarbeiten(artikel_id: int, vorher, jetzt) -> list:
    with models.sitzung() as s:
        a = s.get(artikel_mod.Artikel, artikel_id)
        treffer = regeln.pruefen(a, vorher, jetzt)
        modus, shop_id, url = a.modus, a.shop_id, a.url
    sprache = einstellungen.lesen("sprache", "de")
    for t in treffer:
        _melden(t, sprache)
        if vorher is None:
            # Erste Messung eines Artikels: nicht selbst handeln; die Oberflaeche
            # fragt nach dem Speichern, ob sofort gekauft werden soll.
            continue
        if modus == "warenkorb":
            import kauf
            with models.sitzung() as s:
                erlaubt = kauf.darf_ausloesen(s.get(artikel_mod.Artikel, artikel_id), t)
            if erlaubt:
                _warenkorb_vorbereiten(shop_id, url, t, sprache)
        elif modus == "kaufen":
            import kauf
            kauf.bei_treffer(artikel_id, t)
    return treffer


def nachsenden() -> None:
    """Offene Zustellungen erneut versuchen, nur an die Kanaele, die fehlten."""
    with models.sitzung() as s:
        offen = [(e.id, e.daten, json.loads(e.ergebnis or "{}")) for e in s.scalars(
            select(Ereignis).where(Ereignis.zustellung == "offen",
                                   Ereignis.naechster_versuch <= utcnow()))]
    if not offen:
        return
    sprache = einstellungen.lesen("sprache", "de")
    for eid, daten, ergebnis in offen:
        fehlend = {k for k, ok in ergebnis.items() if not ok}
        # Noch nie versucht (Abbruch vor dem Versand) oder Gesamtfehler: alle Kanaele
        nur = None if not ergebnis or fehlend == {"versand"} else fehlend
        try:
            neu = melden.senden(_treffer_aus(daten), sprache, nur=nur)
            if nur is None:
                neu = {**neu, "versand": True} if "versand" in ergebnis else neu
        except Exception:  # noqa: BLE001
            log.exception("Nachsenden fehlgeschlagen")
            neu = {k: False for k in (fehlend or {"versand"})}
        _zustellung_vermerken(eid, neu)


def zustand_senden(artikel_id: int, vorher, jetzt) -> None:
    with models.sitzung() as s:
        a = s.get(artikel_mod.Artikel, artikel_id)
        mqtt.verbindung.senden(mqtt.zustand(a, jetzt, vorher))


def ereignis_senden(t) -> None:
    mqtt.verbindung.senden([mqtt.ereignis(t)], retain=False)


for _f in (zustand_senden, verarbeiten):
    if _f not in planer.nach_messung:
        planer.nach_messung.append(_f)
if nachsenden not in planer.je_takt:
    planer.je_takt.append(nachsenden)
if ereignis_senden not in weitere:
    weitere.append(ereignis_senden)

router = APIRouter(dependencies=[Depends(konto.angemeldet)])


@router.get("/api/protokoll")
def protokoll(anzahl: int = 200):
    with models.sitzung() as s:
        return [{"id": e.id, "zeit": e.zeit.isoformat(), "artikel_id": e.artikel_id, "art": e.art,
                 "text": e.text, "ergebnis": json.loads(e.ergebnis), "zustellung": e.zustellung}
                for e in s.scalars(select(Ereignis).order_by(Ereignis.zeit.desc(), Ereignis.id.desc())
                                   .limit(min(anzahl, 1000)))]
