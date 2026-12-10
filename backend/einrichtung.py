"""
DR-37 - Einrichtung vor dem ersten Shop.

Shops tragen Zugangsdaten, und in Phase 3 wird von hier aus gekauft. Bevor
das erste angelegt oder geaendert werden kann, muessen zwei Dinge stehen:

  proxy   Reverse Proxy eingetragen (zugang.py)
  https   HTTPS-Pflicht an (Voraussetzung)

Der zweite Faktor (totp) wird angezeigt und empfohlen, ist aber optional.

Lesen und Loeschen bleiben immer moeglich. Faellt eine Voraussetzung spaeter
weg (z. B. werkzeug.py https-aus), laufen bestehende Artikel weiter, nur
Aenderungen sind gesperrt, bis alles wieder steht.
"""
from fastapi import APIRouter, Depends, HTTPException

import konto
import zugang


def stand() -> dict:
    d = {"proxy": bool(zugang.proxies()), "https": zugang.pflicht(), "totp": konto.totp_aktiv()}
    d["fertig"] = d["proxy"] and d["https"]
    return d


def fertig() -> None:
    """Abhaengigkeit fuer schreibende Shop- und Artikel-Routen."""
    d = stand()
    if not d["fertig"]:
        fehlt = [n for n, k in (("Reverse Proxy", "proxy"), ("HTTPS-Pflicht", "https")) if not d[k]]
        raise HTTPException(403, "Einrichtung unvollstaendig, es fehlt: " + ", ".join(fehlt)
                            + ". Siehe Einstellungen.")


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


@router.get("/api/einrichtung")
def einrichtung_lesen():
    return stand()
