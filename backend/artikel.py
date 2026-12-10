"""
DR-37 - Artikel.

Ein Artikel ist eine Produktseite in einem Shop. Die Modi "warenkorb" und "kaufen" brauchen ein passendes
Rezept des Shops.
"""
from decimal import Decimal
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Boolean, ForeignKey, Integer, Numeric, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

import konto
import models
import mqtt
import shops
from utctime import UTCDateTime, utcnow


class Artikel(models.Basis):
    __tablename__ = "artikel"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shop.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(String(1000))
    name: Mapped[str] = mapped_column(String(200))
    modus: Mapped[str] = mapped_column(String(16), default="melden")
    preisgrenze: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), nullable=True)
    preisfall_prozent: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stueckzahl_limit: Mapped[int] = mapped_column(Integer, default=1)
    gekauft: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="aktiv")
    preis_selektor: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ausverkauft_selektor: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    kaufknopf_selektor: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    gesundheit: Mapped[str] = mapped_column(String(16), default="neu")
    # Melden, wenn der Artikel (wieder) verfuegbar wird bzw. der Kaufknopf aktiv
    melden_verfuegbar: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    letzte_messung_am = mapped_column(UTCDateTime, nullable=True)
    angelegt_am = mapped_column(UTCDateTime, nullable=False)


class ArtikelDaten(BaseModel):
    shop_id: int
    url: str = Field(max_length=1000)
    name: str = Field(min_length=1, max_length=200)
    modus: Literal["melden", "warenkorb", "kaufen"] = "melden"
    preisgrenze: Optional[Decimal] = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    preisfall_prozent: Optional[int] = Field(default=None, ge=1, le=99)
    stueckzahl_limit: int = Field(default=1, ge=1, le=1000)
    preis_selektor: Optional[str] = Field(default=None, max_length=500)
    ausverkauft_selektor: Optional[str] = Field(default=None, max_length=500)
    kaufknopf_selektor: Optional[str] = Field(default=None, max_length=500)
    melden_verfuegbar: bool = True

    @field_validator("url")
    @classmethod
    def _nur_http(cls, v: str) -> str:
        import netzschutz
        return netzschutz.adresse_formal_pruefen(v)


class Reaktivieren(BaseModel):
    stueckzahl: int = Field(ge=1, le=1000)


def ausgabe(a: Artikel) -> dict:
    return {"id": a.id, "shop_id": a.shop_id, "url": a.url, "name": a.name, "modus": a.modus,
            "preisgrenze": str(a.preisgrenze) if a.preisgrenze is not None else None,
            "preisfall_prozent": a.preisfall_prozent, "stueckzahl_limit": a.stueckzahl_limit,
            "gekauft": a.gekauft, "status": a.status, "preis_selektor": a.preis_selektor,
            "ausverkauft_selektor": a.ausverkauft_selektor,
            "kaufknopf_selektor": a.kaufknopf_selektor, "gesundheit": a.gesundheit,
            "melden_verfuegbar": a.melden_verfuegbar,
            "letzte_messung_am": a.letzte_messung_am.isoformat() if a.letzte_messung_am else None}



def _einrichtung_fertig():
    import einrichtung
    einrichtung.fertig()


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


def _pruefen(s, d: ArtikelDaten) -> None:
    shop = s.get(shops.Shop, d.shop_id)
    if shop is None:
        raise HTTPException(404, "Shop nicht gefunden")
    import netzschutz
    if not netzschutz.gleicher_host(d.url, shop.basis_url):
        raise HTTPException(422, "Die Artikeladresse muss zum Shop gehoeren.")
    if d.modus == "warenkorb":
        import rezepte
        if rezepte.warenkorb_rezept(d.shop_id) is None:
            raise HTTPException(409, "Fuer diesen Shop gibt es noch kein Warenkorb-Rezept.")
    if d.modus == "kaufen":
        import rezepte
        if rezepte.rezept_fuer(d.shop_id, "kaufen") is None:
            raise HTTPException(409, "Fuer diesen Shop gibt es noch kein Kauf-Rezept.")


def _uebernehmen(a: Artikel, d: ArtikelDaten) -> None:
    for feld, wert in d.model_dump().items():
        setattr(a, feld, wert)


@router.get("/api/artikel")
def liste():
    import kauf
    with models.sitzung() as s:
        return [{**ausgabe(a), "kaufen": kauf.status_fuer(s, a)}
                for a in s.scalars(select(Artikel).order_by(Artikel.id))]


@router.get("/api/artikel/{aid}")
def einer(aid: int):
    with models.sitzung() as s:
        a = s.get(Artikel, aid)
        if a is None:
            raise HTTPException(404, "Artikel nicht gefunden")
        import kauf
        return {**ausgabe(a), "kaufen": kauf.status_fuer(s, a)}


def _sofort_pruefen(shop_id: int) -> None:
    import planer
    planer.sofort(shop_id)


@router.post("/api/artikel", dependencies=[Depends(_einrichtung_fertig)])
def anlegen(d: ArtikelDaten):
    with models.sitzung() as s:
        _pruefen(s, d)
        a = Artikel(angelegt_am=utcnow())
        _uebernehmen(a, d)
        s.add(a)
        s.commit()
        _sofort_pruefen(a.shop_id)
        mqtt.verbindung.senden(mqtt.discovery_artikel(s, a))
        return ausgabe(a)


@router.put("/api/artikel/{aid}", dependencies=[Depends(_einrichtung_fertig)])
def aendern(aid: int, d: ArtikelDaten):
    with models.sitzung() as s:
        a = s.get(Artikel, aid)
        if a is None:
            raise HTTPException(404, "Artikel nicht gefunden")
        _pruefen(s, d)
        _uebernehmen(a, d)
        s.commit()
        _sofort_pruefen(a.shop_id)
        mqtt.verbindung.senden(mqtt.discovery_artikel(s, a))
        return ausgabe(a)


@router.post("/api/artikel/{aid}/reaktivieren", dependencies=[Depends(_einrichtung_fertig)])
def reaktivieren(aid: int, d: Reaktivieren):
    with models.sitzung() as s:
        a = s.get(Artikel, aid)
        if a is None:
            raise HTTPException(404, "Artikel nicht gefunden")
        a.status, a.gekauft, a.stueckzahl_limit = "aktiv", 0, d.stueckzahl
        s.commit()
        _sofort_pruefen(a.shop_id)
        return ausgabe(a)


@router.get("/api/artikel/{aid}/verlauf")
def verlauf(aid: int, anzahl: int = 500):
    import planer
    with models.sitzung() as s:
        if s.get(Artikel, aid) is None:
            raise HTTPException(404, "Artikel nicht gefunden")
        zeilen = list(s.scalars(select(planer.Messung).where(planer.Messung.artikel_id == aid)
                                .order_by(planer.Messung.zeit.desc()).limit(min(anzahl, 5000))))
    return [{"zeit": m.zeit.isoformat(), "preis": str(m.preis) if m.preis is not None else None,
             "verfuegbar": m.verfuegbar, "vollstaendig": m.vollstaendig, "fehler": m.fehler}
            for m in reversed(zeilen)]


@router.delete("/api/artikel/{aid}")
def loeschen(aid: int):
    with models.sitzung() as s:
        a = s.get(Artikel, aid)
        if a is None:
            raise HTTPException(404, "Artikel nicht gefunden")
        s.delete(a)
        s.commit()
    mqtt.verbindung.senden(mqtt.entfernen(aid))
    return {"ok": True}
