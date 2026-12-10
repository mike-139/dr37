"""
DR-37 - Produktseiten holen.

"direkt": ein HTTP-Abruf. Reicht fuer Seiten, die Preis und Status schon
im HTML ausliefern - schnell und schonend fuer den Shop.
"browser": Chromium ueber Playwright, fuer Seiten, die erst per
JavaScript fuellen. Eine Browser-Instanz, Seiten nacheinander.
"""
import threading
from dataclasses import dataclass
from typing import Optional

import httpx

import netzschutz

KOPFZEILEN = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.7",
}
ZEITLIMIT = 30.0
MAX_BYTES = 8 * 1024 * 1024

# Austauschbar fuer die Pruefreihen.
_transport: Optional[httpx.BaseTransport] = None


@dataclass
class Abrufergebnis:
    status: int
    html: Optional[str]
    fehler: Optional[str]


def _anfrage_pruefen(anfrage: httpx.Request) -> None:
    """Gilt auch fuer jede Weiterleitung."""
    netzschutz.ziel_pruefen(str(anfrage.url))


def _direkt(url: str) -> Abrufergebnis:
    try:
        netzschutz.ziel_pruefen(url)
        with httpx.Client(headers=KOPFZEILEN, timeout=ZEITLIMIT, follow_redirects=True,
                          transport=_transport,
                          event_hooks={"request": [_anfrage_pruefen]}) as c:
            r = c.get(url)
    except netzschutz.ZielGesperrt as e:
        return Abrufergebnis(0, None, f"Gesperrt: {e}")
    except httpx.HTTPError as e:
        return Abrufergebnis(0, None, f"{type(e).__name__}: {e}")
    if r.status_code >= 400:
        return Abrufergebnis(r.status_code, None, f"HTTP {r.status_code}")
    if len(r.content) > MAX_BYTES:
        return Abrufergebnis(r.status_code, None, "Seite zu gross")
    return Abrufergebnis(r.status_code, r.text, None)


_browser_sperre = threading.Lock()


def _browser(url: str) -> Abrufergebnis:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return Abrufergebnis(0, None, "Playwright nicht installiert")
    with _browser_sperre:
        try:
            with sync_playwright() as p:
                b = p.chromium.launch(headless=True)
                try:
                    netzschutz.ziel_pruefen(url)
                    kontext = b.new_context(user_agent=KOPFZEILEN["User-Agent"],
                                            locale="de-DE")
                    netzschutz.browser_sperre_setzen(kontext)
                    seite = kontext.new_page()
                    antwort = seite.goto(url, timeout=ZEITLIMIT * 1000,
                                         wait_until="networkidle")
                    status = antwort.status if antwort else 0
                    if status >= 400:
                        return Abrufergebnis(status, None, f"HTTP {status}")
                    return Abrufergebnis(status, seite.content(), None)
                finally:
                    b.close()
        except netzschutz.ZielGesperrt as e:
            return Abrufergebnis(0, None, f"Gesperrt: {e}")
        except Exception as e:  # noqa: BLE001  jeder Browserfehler ist ein Abruffehler
            return Abrufergebnis(0, None, f"Browser: {type(e).__name__}")


def holen(url: str, abrufart: str) -> Abrufergebnis:
    return _browser(url) if abrufart == "browser" else _direkt(url)
