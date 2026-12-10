"""
DR-37 - Zugang: eingetragener Reverse Proxy und HTTPS-Pflicht.

DR-37 nimmt selbst kein TLS entgegen. HTTPS macht NPM davor. Daraus folgen
zwei Regeln, die in der Middleware greifen:

  1. Eine Anfrage, die "https" behauptet (X-Forwarded-Proto), wird nur vom
     eingetragenen Proxy angenommen. Von woanders ist es eine unbelegte
     Behauptung - 403. Gilt immer.
  2. Ist die HTTPS-Pflicht an, wird alles Unverschluesselte abgewiesen.
     Einzige Ausnahme: GET /api/status von diesem Rechner, damit der
     Update-Watcher nach einem Neustart pruefen kann.

Die Pflicht ist Voraussetzung, bevor Shops und
Artikel angelegt werden koennen (siehe einrichtung.py). Einschalten laesst
sie sich nur aus einer Anfrage, die selbst schon per HTTPS ueber den Proxy
kommt - so kann man sich mit einem falsch eingetragenen Proxy nicht
aussperren. Notausgang auf der VM: werkzeug.py https-aus.

Die Proxy-Adresse entscheidet auch, wessen X-Forwarded-For geglaubt wird
(Drosselung der Anmeldung, konto._quelle).
"""
import ipaddress
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import einstellungen

PROXY = "zugang_proxy"
PFLICHT = "https_pflicht"
LOKAL = {"127.0.0.1", "::1"}


def proxies() -> set:
    return set(einstellungen.lesen(PROXY, []) or [])


def pflicht() -> bool:
    return bool(einstellungen.lesen(PFLICHT, False))


def _peer(request) -> str:
    return request.client.host if request.client else ""


def via_proxy(request) -> bool:
    return _peer(request) in proxies()


def _proto(request) -> str:
    # Von rechts: haengt der Proxy an, ist der letzte Eintrag seiner.
    teile = [x.strip().lower() for x in (request.headers.get("x-forwarded-proto") or "").split(",")
             if x.strip()]
    return teile[-1] if teile else ""


def behauptet_https(request) -> bool:
    return _proto(request) == "https" or request.url.scheme == "https"


def ist_https(request) -> bool:
    """Belegt verschluesselt: kam ueber den eingetragenen Proxy, und der sagt https."""
    return via_proxy(request) and _proto(request) == "https"


def pruefen(request: Request) -> Optional[JSONResponse]:
    """None = darf herein, sonst die fertige Abweisung."""
    if behauptet_https(request) and not via_proxy(request):
        return JSONResponse(status_code=403, content={
            "detail": "Verschluesselte Anfragen werden nur vom eingetragenen Proxy angenommen."})
    if not pflicht() or ist_https(request):
        return None
    if request.url.path == "/api/status" and request.method == "GET" and _peer(request) in LOKAL:
        return None
    return JSONResponse(status_code=403, content={
        "detail": "Dieser Zugang ist auf HTTPS beschraenkt. Bitte die https://-Adresse verwenden."})


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------
class ZugangEingabe(BaseModel):
    proxy: Optional[list[str]] = None
    https_pflicht: Optional[bool] = None


def _angemeldet_dep():
    import konto
    return Depends(konto.angemeldet)


router = APIRouter(dependencies=[_angemeldet_dep()])


def stand(request: Request) -> dict:
    return {"proxy": sorted(proxies()), "https_pflicht": pflicht(),
            "anfrage_von": _peer(request), "anfrage_https": ist_https(request)}


@router.get("/api/einstellungen/zugang")
def zugang_lesen(request: Request):
    return stand(request)


@router.put("/api/einstellungen/zugang")
def zugang_setzen(d: ZugangEingabe, request: Request):
    # Erst alles pruefen, dann schreiben: eine abgewiesene Anfrage aendert nichts.
    neue_proxies = None
    if d.proxy is not None:
        liste = []
        for roh in d.proxy:
            a = roh.strip()
            if not a:
                continue
            try:
                liste.append(str(ipaddress.ip_address(a)))
            except ValueError:
                raise HTTPException(400, f"Keine gueltige IP-Adresse: {a[:60]}")
        neue_proxies = sorted(set(liste))
    pflicht_danach = pflicht() if d.https_pflicht is None else d.https_pflicht
    proxies_danach = set(neue_proxies) if neue_proxies is not None else proxies()

    if d.https_pflicht and not ist_https(request):
        raise HTTPException(
            400, "Die HTTPS-Pflicht laesst sich nur einschalten, wenn diese Seite selbst "
                 "per https:// ueber den eingetragenen Proxy geoeffnet ist.")
    if pflicht_danach and _peer(request) not in proxies_danach:
        # Sonst kaeme schon die naechste Anfrage nicht mehr herein - weder
        # ueber den Proxy noch im LAN. Ausweg waere nur werkzeug.py https-aus.
        raise HTTPException(
            400, f"Bei eingeschalteter HTTPS-Pflicht muss der Proxy, ueber den du gerade "
                 f"zugreifst ({_peer(request)}), in der Liste bleiben.")

    if neue_proxies is not None:
        einstellungen.schreiben(PROXY, neue_proxies)
    if d.https_pflicht is not None:
        einstellungen.schreiben(PFLICHT, d.https_pflicht)
    return stand(request)
