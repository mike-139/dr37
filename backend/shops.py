"""
DR-37 - Shops.

Ein Shop wird nur mit bestaetigtem AGB-Hinweis gespeichert; der
Zeitpunkt der Bestaetigung wird festgehalten. Zugangsdaten liegen
verschluesselt im Tresor und verlassen das Backend nie ueber die API.
"""
import json
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Boolean, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

import konto
import models
import tresor
from utctime import UTCDateTime, utcnow

INTERVALL_STANDARD = 300
INTERVALL_MIN = 60


class Shop(models.Basis):
    __tablename__ = "shop"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    basis_url: Mapped[str] = mapped_column(String(500))
    abrufart: Mapped[str] = mapped_column(String(16), default="direkt")
    zahlart: Mapped[str] = mapped_column(String(16), default="paypal")
    intervall_s: Mapped[int] = mapped_column(Integer, default=INTERVALL_STANDARD)
    agb_bestaetigt_am = mapped_column(UTCDateTime, nullable=False)
    zugang: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Shopsystem (systeme.py): None = noch nicht erkannt, "" = keins, "001" ...
    system: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    system_fest: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Selektoren fuer alle Artikel des Shops; die eines Artikels gehen vor
    sel_preis: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sel_ausverkauft: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sel_kaufknopf: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    seitendaten: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0", default=False)


class Zugang(BaseModel):
    benutzer: str = Field(max_length=200)
    passwort: str = Field(max_length=500)


class ShopDaten(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    basis_url: str = Field(max_length=500)
    abrufart: Literal["direkt", "browser"] = "direkt"
    zahlart: Literal["paypal", "shop_konto"] = "paypal"
    intervall_s: int = Field(default=INTERVALL_STANDARD, ge=INTERVALL_MIN, le=86400)
    agb_bestaetigt: bool
    zugang: Optional[Zugang] = None
    system_wahl: str = "auto"           # auto | keins | eine System-Nummer
    sel_preis: Optional[str] = Field(default=None, max_length=500)
    sel_ausverkauft: Optional[str] = Field(default=None, max_length=500)
    sel_kaufknopf: Optional[str] = Field(default=None, max_length=500)

    @field_validator("basis_url")
    @classmethod
    def _nur_http(cls, v: str) -> str:
        if not v.startswith(("https://", "http://")):
            raise ValueError("Adresse muss mit https:// beginnen")
        return v

    @field_validator("agb_bestaetigt")
    @classmethod
    def _agb_pflicht(cls, v: bool) -> bool:
        if not v:
            raise ValueError("AGB-Hinweis muss bestaetigt werden")
        return v

    @field_validator("system_wahl")
    @classmethod
    def _system(cls, v: str) -> str:
        import systeme
        if v not in ("auto", "keins") and v not in systeme.SYSTEME:
            raise ValueError("unbekanntes Shopsystem")
        return v


def ausgabe(s: Shop) -> dict:
    return {"id": s.id, "name": s.name, "basis_url": s.basis_url, "abrufart": s.abrufart,
            "zahlart": s.zahlart, "intervall_s": s.intervall_s,
            "agb_bestaetigt_am": s.agb_bestaetigt_am.isoformat(),
            "zugang_hinterlegt": bool(s.zugang),
            "system": s.system, "system_fest": bool(s.system_fest),
            "system_wahl": ("keins" if s.system == "" else s.system) if s.system_fest else "auto",
            "sel_preis": s.sel_preis, "sel_ausverkauft": s.sel_ausverkauft,
            "sel_kaufknopf": s.sel_kaufknopf, "seitendaten": bool(s.seitendaten)}


def _mqtt_namen(s, shop: "Shop") -> None:
    """Geraetenamen in HA tragen den Shopnamen: nach Aenderung neu melden."""
    import artikel
    import mqtt
    for a in s.scalars(select(artikel.Artikel).where(artikel.Artikel.shop_id == shop.id)):
        mqtt.verbindung.senden(mqtt.discovery(a, shop.name))


def zugang_lesen(s: Shop) -> Optional[dict]:
    """Nur fuer den Kaufteil. Nie in eine API-Antwort geben."""
    return json.loads(tresor.entschluesseln(s.zugang)) if s.zugang else None



def _einrichtung_fertig():
    import einrichtung
    einrichtung.fertig()


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


def _uebernehmen(s: Shop, d: ShopDaten) -> None:
    s.name, s.basis_url, s.abrufart = d.name, d.basis_url, d.abrufart
    s.zahlart, s.intervall_s = d.zahlart, d.intervall_s
    if d.zugang is not None:
        s.zugang = tresor.verschluesseln(json.dumps(d.zugang.model_dump()))
    leer = lambda v: (v or "").strip() or None  # noqa: E731
    s.sel_preis, s.sel_ausverkauft, s.sel_kaufknopf = (
        leer(d.sel_preis), leer(d.sel_ausverkauft), leer(d.sel_kaufknopf))
    if d.system_wahl == "auto":
        if s.system_fest or s.system is None:
            s.system, s.system_fest = None, False      # beim naechsten Abruf erkennen
    elif d.system_wahl == "keins":
        s.system, s.system_fest = "", True
    else:
        s.system, s.system_fest = d.system_wahl, True


@router.get("/api/systeme")
def systemliste():
    import systeme
    return systeme.liste()


@router.get("/api/shops")
def liste():
    with models.sitzung() as s:
        return [ausgabe(x) for x in s.scalars(select(Shop).order_by(Shop.name))]


@router.get("/api/shops/{sid}")
def einer(sid: int):
    with models.sitzung() as s:
        x = s.get(Shop, sid)
        if x is None:
            raise HTTPException(404, "Shop nicht gefunden")
        return ausgabe(x)


@router.post("/api/shops", dependencies=[Depends(_einrichtung_fertig)])
def anlegen(d: ShopDaten):
    with models.sitzung() as s:
        x = Shop(agb_bestaetigt_am=utcnow())
        _uebernehmen(x, d)
        s.add(x)
        s.commit()
        return ausgabe(x)


@router.put("/api/shops/{sid}", dependencies=[Depends(_einrichtung_fertig)])
def aendern(sid: int, d: ShopDaten):
    with models.sitzung() as s:
        x = s.get(Shop, sid)
        if x is None:
            raise HTTPException(404, "Shop nicht gefunden")
        neue_adresse = x.basis_url != d.basis_url
        _uebernehmen(x, d)
        if neue_adresse:                    # anderer Shop: Bestaetigung gilt neu
            x.agb_bestaetigt_am = utcnow()
        s.commit()
        _mqtt_namen(s, x)
        return ausgabe(x)


@router.delete("/api/shops/{sid}")
def loeschen(sid: int):
    with models.sitzung() as s:
        x = s.get(Shop, sid)
        if x is None:
            raise HTTPException(404, "Shop nicht gefunden")
        s.delete(x)
        s.commit()
    return {"ok": True}
