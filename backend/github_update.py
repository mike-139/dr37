"""
DR-37 - Updates aus GitHub Releases.

Kein zweiter Update-Weg: dieses Modul holt nur die Bytes. Paket und
Signatur gehen danach durch update_manager.pruefen_und_ablegen(), genau
wie bei einem Upload von Hand, und eingespielt wird erst nach dem Klick
auf "Einspielen" durch den Watcher. Die Sicherheit haengt an der
Signatur, nicht an der Herkunft der Bytes.

Das Repository ist fest eingebaut. Solange es privat ist, antwortet die
anonyme API mit 404 - das heisst hier "kein Update", nicht Fehler.

Taeglich von selbst (abschaltbar, Standard an) und auf
Knopfdruck. Der Planer ruft taeglich() in jedem Takt; nach draussen geht es
hoechstens alle 24 Stunden. Die Anzeige liest nur das gespeicherte
Ergebnis - offene Browser loesen keine Abrufe aus.
"""
import json
from datetime import timedelta
from typing import Iterable, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import einstellungen
import konto
import update_manager
from utctime import utcnow

GITHUB_REPO = "mike-139/dr37"
API_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"

MAX_BYTES = 50 * 1024 * 1024      # gleich update_manager.MAX_ZIP, siehe Test
MAX_SIG_BYTES = 64 * 1024
TIMEOUT = 30.0
MAX_WEITERLEITUNGEN = 5
PRUEF_ABSTAND = timedelta(days=1)
CACHE_SCHLUESSEL = "github_pruefung"
AUTO_SCHLUESSEL = "update_auto"


class GithubUpdateFehler(Exception):
    """Der Bezug ist gescheitert; der Aufrufer macht daraus eine Meldung."""


def _client() -> httpx.Client:
    return httpx.Client(follow_redirects=False, timeout=TIMEOUT)


# ---------------------------------------------------------------------
# Rein, ohne Netz
# ---------------------------------------------------------------------
def release_auswerten(roh) -> dict:
    """Antwort von /releases/latest -> {version, tag, zip_url, sig_url, zip_name}."""
    try:
        d = json.loads(roh) if isinstance(roh, (bytes, str)) else roh
    except ValueError as exc:
        raise GithubUpdateFehler(f"Antwort von GitHub ist kein JSON: {exc}")
    if not isinstance(d, dict):
        raise GithubUpdateFehler("Unerwartete Antwort von GitHub.")
    if d.get("draft"):
        raise GithubUpdateFehler("Das neueste Release ist ein Entwurf.")
    if d.get("prerelease"):
        raise GithubUpdateFehler("Das neueste Release ist eine Vorabversion.")
    tag = str(d.get("tag_name") or "").strip()
    version = tag[1:] if tag[:1] in ("v", "V") else tag
    if not version:
        raise GithubUpdateFehler("Release ohne Tag.")

    assets = d.get("assets") or []
    zips = [a for a in assets if str(a.get("name", "")).endswith(".zip")]
    sigs = [a for a in assets if str(a.get("name", "")).endswith(".zip.sig")]
    if len(zips) != 1 or len(sigs) != 1:
        raise GithubUpdateFehler(
            f"Erwartet genau ein .zip und eine .zip.sig, gefunden {len(zips)} und {len(sigs)}.")
    zip_url, sig_url = zips[0].get("browser_download_url"), sigs[0].get("browser_download_url")
    if not zip_url or not sig_url:
        raise GithubUpdateFehler("Asset ohne Download-Adresse.")
    return {"version": version, "tag": tag, "zip_url": zip_url,
            "sig_url": sig_url, "zip_name": zips[0].get("name")}


def _pruefe_https(url) -> str:
    if not isinstance(url, str) or not url.lower().startswith("https://"):
        raise GithubUpdateFehler(f"Nur https ist erlaubt, nicht: {str(url)[:60]}")
    return url


def _mit_grenze(bloecke: Iterable[bytes], max_bytes: int) -> bytes:
    """Bricht schon waehrend des Empfangs ab, wenn zu viel kommt."""
    aus = bytearray()
    for b in bloecke:
        aus += b
        if len(aus) > max_bytes:
            raise GithubUpdateFehler(f"Download groesser als {max_bytes} Bytes - abgebrochen.")
    return bytes(aus)


# ---------------------------------------------------------------------
# Mit Netz
# ---------------------------------------------------------------------
def holen(url: str, max_bytes: int = MAX_BYTES) -> bytes:
    """Laedt ueber https; jede Weiterleitung wird einzeln auf https geprueft."""
    url = _pruefe_https(url)
    try:
        with _client() as c:
            for _ in range(MAX_WEITERLEITUNGEN + 1):
                with c.stream("GET", url) as r:
                    if r.status_code in (301, 302, 303, 307, 308):
                        url = _pruefe_https(r.headers.get("location", ""))
                        continue
                    if r.status_code != 200:
                        raise GithubUpdateFehler(f"GitHub antwortete mit {r.status_code}.")
                    return _mit_grenze(r.iter_bytes(), max_bytes)
            raise GithubUpdateFehler("Zu viele Weiterleitungen.")
    except httpx.HTTPError as exc:
        raise GithubUpdateFehler(f"GitHub nicht erreichbar: {type(exc).__name__}")


def neuestes_release() -> Optional[dict]:
    """None, wenn es (noch) kein oeffentliches Release gibt."""
    try:
        with _client() as c:
            r = c.get(API_LATEST, headers={"Accept": "application/vnd.github+json",
                                           "X-GitHub-Api-Version": "2022-11-28"})
    except httpx.HTTPError as exc:
        raise GithubUpdateFehler(f"GitHub nicht erreichbar: {type(exc).__name__}")
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise GithubUpdateFehler(f"GitHub antwortete mit {r.status_code}.")
    return release_auswerten(r.content)


def paket_holen(rel: dict) -> tuple[bytes, str, str]:
    daten = holen(rel["zip_url"])
    sig = holen(rel["sig_url"], max_bytes=MAX_SIG_BYTES).decode("ascii", "replace").strip()
    return daten, sig, rel.get("zip_name") or "dr37-update.zip"


# ---------------------------------------------------------------------
# Pruefung mit Zwischenspeicher
# ---------------------------------------------------------------------
def pruefen() -> dict:
    installiert = update_manager.installierte_version()
    ergebnis = {"zeit": utcnow().isoformat(), "installiert": installiert,
                "verfuegbar": False, "version": None, "fehler": None}
    try:
        rel = neuestes_release()
        if rel is not None:
            ergebnis["version"] = rel["version"]
            ergebnis["verfuegbar"] = update_manager.ist_neuer(rel["version"], installiert)
    except GithubUpdateFehler as exc:
        ergebnis["fehler"] = str(exc)
    einstellungen.schreiben(CACHE_SCHLUESSEL, ergebnis)
    return ergebnis


def auto() -> bool:
    wert = einstellungen.lesen(AUTO_SCHLUESSEL)
    return True if wert is None else bool(wert)


def _letzte() -> Optional[dict]:
    alt = einstellungen.lesen(CACHE_SCHLUESSEL)
    return alt if isinstance(alt, dict) and alt.get("zeit") else None


def taeglich() -> None:
    """Im Planertakt: hoechstens alle 24 Stunden nach draussen."""
    if not auto():
        return
    alt = _letzte()
    if alt is not None:
        from datetime import datetime
        try:
            if utcnow() - datetime.fromisoformat(alt["zeit"]) < PRUEF_ABSTAND:
                return
        except ValueError:
            pass
    pruefen()


def stand() -> dict:
    """Letztes gespeichertes Ergebnis, ohne Netz."""
    installiert = update_manager.installierte_version()
    alt = _letzte() or {"zeit": None, "version": None, "fehler": None}
    # Nach einem Update ist die gefundene Fassung womoeglich schon installiert.
    verfuegbar = bool(alt.get("version")) and update_manager.ist_neuer(alt["version"], installiert)
    return {**alt, "installiert": installiert, "verfuegbar": verfuegbar, "auto": auto()}


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


@router.get("/api/update/github")
def github_stand():
    return stand()


@router.post("/api/update/github/pruefen")
def github_pruefen():
    pruefen()
    return stand()


class AutoEingabe(BaseModel):
    auto: bool


@router.put("/api/update/github/auto")
def github_auto(d: AutoEingabe):
    einstellungen.schreiben(AUTO_SCHLUESSEL, d.auto)
    return stand()


def _im_takt_anmelden() -> None:
    import planer
    if taeglich not in planer.je_takt:
        planer.je_takt.append(taeglich)


_im_takt_anmelden()


@router.post("/api/update/github/holen")
def github_holen():
    try:
        rel = neuestes_release()
        if rel is None:
            raise GithubUpdateFehler("Kein Release gefunden.")
        daten, sig, name = paket_holen(rel)
        return update_manager.pruefen_und_ablegen(daten, sig, name)
    except (GithubUpdateFehler, ValueError) as exc:
        raise HTTPException(400, str(exc))
