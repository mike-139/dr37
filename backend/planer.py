"""
DR-37 - Planer.

Ein Takt alle 15 Sekunden schaut, welche Shops faellig sind, und prueft
deren aktive Artikel nacheinander. Der naechste Lauf eines Shops liegt
bei seinem Intervall mit +-20 % Zufall, nie unter 60 Sekunden: gleich-
maessige Abstaende sehen fuer einen Shop nach Automat aus.

Jede Messung wird gespeichert, auch eine fehlgeschlagene. Die vorherige
Messung kommt aus der Datenbank, nicht aus dem Speicher - so loest ein
Neustart keinen zweiten Treffer aus.
"""
import json
import logging
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable, Optional

from sqlalchemy import Boolean, ForeignKey, Integer, Numeric, Text, select
from sqlalchemy.orm import Mapped, mapped_column

import abruf
import artikel as artikel_mod
import auswertung
import models
import shops
import systeme
from utctime import UTCDateTime, utcnow

log = logging.getLogger("dr37.planer")
TAKT_S = 15
MIN_S = 60
VERSATZ = (0.8, 1.2)


class Messung(models.Basis):
    __tablename__ = "messung"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    artikel_id: Mapped[int] = mapped_column(ForeignKey("artikel.id", ondelete="CASCADE"), index=True)
    zeit = mapped_column(UTCDateTime, nullable=False)
    preis: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), nullable=True)
    verfuegbar: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    signale: Mapped[str] = mapped_column(Text, default="{}")
    vollstaendig: Mapped[bool] = mapped_column(Boolean, default=False)
    abruf_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    fehler: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    @property
    def signal_dict(self) -> dict:
        return json.loads(self.signale or "{}")


def naechster_lauf(shop, jetzt: datetime, zufall: Callable = random.uniform) -> datetime:
    sekunden = max(MIN_S, shop.intervall_s * zufall(*VERSATZ))
    return jetzt + timedelta(seconds=sekunden)


def faellig(plan: dict, shop_ids: list, jetzt: datetime) -> list:
    """Shops ohne Eintrag sind sofort faellig."""
    return [i for i in shop_ids if plan.get(i) is None or plan[i] <= jetzt]


@dataclass
class Ausgang:
    """Ausgangszustand fuer die Regeln, je Signal der letzte bekannte Wert."""
    zeit: datetime
    preis: Optional[Decimal]
    verfuegbar: Optional[bool]
    signal_dict: dict


AUSGANG_TIEFE = 200


def ausgangszustand(s, artikel_id: int) -> Optional[Ausgang]:
    """
    Aus den vollstaendigen Messungen je Signal den juengsten bekannten Wert.

    Eine vollstaendige Messung kann einzelne Signale offen lassen (Preis nur
    aus Meta-Feldern, Angebot ohne availability). Zaehlte dieses "unbekannt"
    als Ausgangszustand, kaeme beim naechsten bekannten Wert dieselbe Meldung
    ein zweites Mal - dieselbe Familie wie die Doppelmeldung nach Abruffehler.
    """
    reihe = list(s.scalars(select(Messung).where(Messung.artikel_id == artikel_id,
                                                 Messung.vollstaendig.is_(True))
                           .order_by(Messung.zeit.desc(), Messung.id.desc())
                           .limit(AUSGANG_TIEFE)))
    if not reihe:
        return None
    preis = next((m.preis for m in reihe if m.preis is not None), None)
    verfuegbar = next((m.verfuegbar for m in reihe if m.verfuegbar is not None), None)
    signale: dict = {}
    for m in reihe:
        for k, v in m.signal_dict.items():
            if v is not None and k not in signale:
                signale[k] = v
    return Ausgang(zeit=reihe[0].zeit, preis=preis, verfuegbar=verfuegbar, signal_dict=signale)


def pruefe_artikel(artikel_id: int, holen: Callable = abruf.holen):
    """Holt, misst, speichert. Gibt (Ausgangszustand, neue Messung) zurueck."""
    with models.sitzung() as s:
        a = s.get(artikel_mod.Artikel, artikel_id)
        shop = s.get(shops.Shop, a.shop_id)
        vorher = ausgangszustand(s, artikel_id)
        e = holen(a.url, shop.abrufart)
        if e.html is None:
            m = Messung(artikel_id=a.id, zeit=utcnow(), abruf_ok=False,
                        vollstaendig=False, fehler=e.fehler or "kein Inhalt")
            a.gesundheit = "abruf_fehler"
        else:
            if not shop.system_fest and not shop.system:
                # Erster brauchbarer Abruf oder bisher keins erkannt: am Seitenaufbau erkennen
                shop.system = systeme.erkennen(e.html) or ""
            r = auswertung.messen(e.html, a, shop)
            shop.seitendaten = bool(r.signale.get("seitendaten"))
            m = Messung(artikel_id=a.id, zeit=utcnow(), preis=r.preis, verfuegbar=r.verfuegbar,
                        signale=json.dumps(r.signale), vollstaendig=r.vollstaendig, abruf_ok=True)
            a.gesundheit = "ok" if r.vollstaendig else "signal_fehlt"
        a.letzte_messung_am = m.zeit
        s.add(m)
        s.commit()
        return vorher, m


# Wird von regeln/melden gesetzt: f(artikel_id, vorher, jetzt)
nach_messung: list[Callable] = []


def durchlauf(shop_id: int, holen: Callable = abruf.holen) -> None:
    with models.sitzung() as s:
        ids = list(s.scalars(select(artikel_mod.Artikel.id).where(
            artikel_mod.Artikel.shop_id == shop_id, artikel_mod.Artikel.status == "aktiv")))
    for aid in ids:
        durchlauf_artikel(aid, holen)


def durchlauf_artikel(artikel_id: int, holen: Callable = abruf.holen) -> None:
    """Ein Artikel: messen, dann alle Empfaenger aus nach_messung."""
    try:
        vorher, jetzt = pruefe_artikel(artikel_id, holen)
        for f in nach_messung:
            f(artikel_id, vorher, jetzt)
    except Exception:  # noqa: BLE001  ein Artikel darf den Lauf nicht beenden
        log.exception("Pruefung von Artikel %s fehlgeschlagen", artikel_id)


_plan: dict = {}


def sofort(shop_id: int) -> None:
    """Shop im naechsten Takt (hoechstens TAKT_S) pruefen, z. B. nach neuem Artikel."""
    _plan.pop(shop_id, None)


# Was zusaetzlich in jedem Takt laufen soll (z. B. Nachsenden): f()
je_takt: list[Callable] = []


def takt() -> None:
    for f in je_takt:
        try:
            f()
        except Exception:  # noqa: BLE001
            log.exception("Taktaufgabe fehlgeschlagen")
    jetzt = utcnow()
    with models.sitzung() as s:
        alle = {x.id: x for x in s.scalars(select(shops.Shop))}
    for sid in faellig(_plan, list(alle), jetzt):
        _plan[sid] = naechster_lauf(alle[sid], jetzt)
        durchlauf(sid)


_planer = None


def starten() -> None:
    global _planer
    from apscheduler.schedulers.background import BackgroundScheduler
    _planer = BackgroundScheduler(timezone="UTC")
    _planer.add_job(takt, "interval", seconds=TAKT_S, max_instances=1, coalesce=True)
    _planer.start()


def anhalten() -> None:
    if _planer is not None:
        _planer.shutdown(wait=False)
