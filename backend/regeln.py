"""
DR-37 - Regeln.

Ein Treffer entsteht nur beim WECHSEL eines Zustands, verglichen mit der
letzten vollstaendigen Messung. Unvollstaendige Messungen (Abruffehler,
CAPTCHA-Seite) loesen nie etwas aus und zaehlen auch nicht als
Ausgangszustand - sonst kaeme nach jedem Abruffehler eine neue Meldung.
"""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Optional


@dataclass
class Treffer:
    art: str                    # wichtigste Art: wieder_verfuegbar | kaufknopf_aktiv | preis_unter | preisfall
    artikel_id: int
    name: str
    url: str
    preis: Optional[Decimal]
    verfuegbar: Optional[bool]
    zeit: datetime
    arten: list = field(default_factory=list)   # alle Arten dieser Pruefung, wichtigste zuerst
    grund: Optional[str] = None                  # bei *_fehler: was nicht geklappt hat
    shop: Optional[str] = None                   # Shopname fuer Warenkorb- und Kaufmeldungen


def _signal(m, name: str):
    return m.signal_dict.get(name) if m is not None else None


def pruefen(artikel, vorher, jetzt) -> list[Treffer]:
    if not jetzt.vollstaendig or artikel.status != "aktiv":
        return []
    arten = []
    if artikel.melden_verfuegbar:
        if jetzt.verfuegbar is True and (vorher is None or vorher.verfuegbar is not True):
            arten.append("wieder_verfuegbar")
        if _signal(jetzt, "kaufknopf") is True and _signal(vorher, "kaufknopf") is not True:
            arten.append("kaufknopf_aktiv")
    alt = vorher.preis if vorher is not None else None
    if artikel.preisgrenze is not None and jetzt.preis is not None:
        if jetzt.preis <= artikel.preisgrenze and (alt is None or alt > artikel.preisgrenze):
            arten.append("preis_unter")
    if artikel.preisfall_prozent and jetzt.preis is not None and alt:
        grenze = alt * (Decimal(100) - artikel.preisfall_prozent) / Decimal(100)
        if jetzt.preis <= grenze:
            arten.append("preisfall")
    if not arten:
        return []
    # Eine Pruefung = hoechstens eine Meldung; weitere Signale stehen im Text.
    return [Treffer(art=arten[0], artikel_id=artikel.id, name=artikel.name, url=artikel.url,
                    preis=jetzt.preis, verfuegbar=jetzt.verfuegbar, zeit=jetzt.zeit, arten=arten)]
