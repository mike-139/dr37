"""
DR-37 - Versionen der Bausteine und Hinweis auf einen veralteten Browser.

Chromium kommt mit Playwright. Er ist die groesste Angriffsflaeche, weil er
fremde Seiten ausfuehrt. Deshalb zeigt DR-37 die eingesetzte Version und
fragt (hoechstens einmal am Tag) beim Chrome-for-Testing-Dienst nach der
aktuellen Stable-Version. Ist sie neuer, steht ein Hinweis in den
Einstellungen: Playwright aktualisieren (setup.sh bzw. neues DR-37-Release).

Kein Netz oder unerwartete Antwort = kein Hinweis, nie ein Fehler.
"""
import json
import logging
import time
from importlib import metadata
from pathlib import Path
from typing import Optional

import httpx
from fastapi import APIRouter, Depends

import config
import konto

log = logging.getLogger("dr37.system")
STABLE_URL = "https://googlechromelabs.github.io/chrome-for-testing/last-known-good-versions.json"
_CACHE_S = 24 * 3600
_cache: dict = {"zeit": 0.0, "wert": None}

# Austauschbar fuer die Pruefreihen: gibt den JSON-Text zurueck oder wirft.
_abrufen = None


def _holen() -> str:
    if _abrufen is not None:
        return _abrufen()
    r = httpx.get(STABLE_URL, timeout=5.0, follow_redirects=False)
    r.raise_for_status()
    return r.text


def version_tupel(text: Optional[str]) -> Optional[tuple]:
    try:
        return tuple(int(x) for x in (text or "").strip().split("."))
    except ValueError:
        return None


def playwright_version() -> Optional[str]:
    try:
        return metadata.version("playwright")
    except metadata.PackageNotFoundError:
        return None


def chromium_version() -> Optional[str]:
    """Die Chromium-Version, die zur installierten Playwright-Version gehoert."""
    try:
        import playwright
        pfad = Path(playwright.__file__).parent / "driver" / "package" / "browsers.json"
        for b in json.loads(pfad.read_text())["browsers"]:
            if b.get("name") == "chromium":
                return b.get("browserVersion")
    except Exception:  # noqa: BLE001  keine Angabe ist kein Fehler
        log.debug("Chromium-Version nicht lesbar", exc_info=True)
    return None


def stable_aus_antwort(text: str) -> Optional[str]:
    """Versteht {"channels": {"Stable": {"version": ...}}} und {"Stable": "..."}."""
    d = json.loads(text)
    st = (d.get("channels") or d).get("Stable")
    v = st.get("version") if isinstance(st, dict) else st
    return v if isinstance(v, str) and version_tupel(v) else None


def chrome_stable(jetzt: Optional[float] = None) -> Optional[str]:
    jetzt = time.time() if jetzt is None else jetzt
    if _cache["wert"] is not None and jetzt - _cache["zeit"] < _CACHE_S:
        return _cache["wert"]
    try:
        wert = stable_aus_antwort(_holen())
    except Exception:  # noqa: BLE001
        log.info("Chrome-Stable-Version nicht abrufbar")
        wert = None
    if wert is not None:
        _cache.update(zeit=jetzt, wert=wert)
    return wert


def cache_leeren() -> None:
    _cache.update(zeit=0.0, wert=None)


def veraltet(eingesetzt: Optional[str], stable: Optional[str]) -> bool:
    a, b = version_tupel(eingesetzt), version_tupel(stable)
    return a is not None and b is not None and a < b


def stand() -> dict:
    chromium, stable = chromium_version(), chrome_stable()
    return {"dr37": config.laden().version, "playwright": playwright_version(),
            "chromium": chromium, "chrome_stable": stable,
            "chromium_veraltet": veraltet(chromium, stable)}


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


@router.get("/api/system")
def system():
    return stand()
