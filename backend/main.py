"""DR-37 Drop Runner - Backend."""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

import artikel
import config
import einrichtung
import einstellungen
import github_update
import ereignisse
import konto
import melden
import models
import mqtt
import planer
import rezepte
import kauf
import shops
import systeminfo
import update_manager
import zugang


@asynccontextmanager
async def _lebenszyklus(app: FastAPI):
    models.anlegen()
    if os.environ.get("DR37_PLANER", "1") != "0":
        planer.starten()
        mqtt.verbindung.starten()
    yield
    mqtt.verbindung.stoppen()
    planer.anhalten()


app = FastAPI(title="DR-37", lifespan=_lebenszyklus, docs_url=None, redoc_url=None)
app.include_router(konto.router)
app.include_router(shops.router)
app.include_router(artikel.router)
app.include_router(melden.router)
app.include_router(ereignisse.router)
app.include_router(mqtt.router)
app.include_router(einstellungen.router)
app.include_router(update_manager.router)
app.include_router(github_update.router)
app.include_router(zugang.router)
app.include_router(einrichtung.router)
app.include_router(rezepte.router)
app.include_router(kauf.router)
app.include_router(systeminfo.router)


@app.get("/api/status")
def status(request: Request):
    # Die Version sehen nur lokale Aufrufer (der Update-Waechter). Fremde bekommen sie
    # nicht - sie erleichtert gezielte Angriffe auf bekannte Schwachstellen.
    # Auch nicht, wenn ein Proxy auf demselben Rechner (127.0.0.1) die Anfrage weiterreicht.
    if (zugang._peer(request) in zugang.LOKAL and not zugang.via_proxy(request)
            and "x-forwarded-for" not in request.headers and "x-forwarded-proto" not in request.headers):
        return {"ok": True, "version": config.laden().version}
    return {"ok": True}


# Kopfzeilen fuer jede Antwort. Skripte und Styles nur aus eigenen Dateien,
# keine Inline-Styles (die Oberflaeche nutzt app.css und Hilfsklassen).
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
       "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


@app.middleware("http")
async def _kopfzeilen(request: Request, call_next):
    # Proxy und HTTPS-Pflicht, siehe zugang.py.
    abgewiesen = zugang.pruefen(request)
    antwort = abgewiesen if abgewiesen is not None else await call_next(request)
    antwort.headers["X-Content-Type-Options"] = "nosniff"
    antwort.headers["Referrer-Policy"] = "no-referrer"
    antwort.headers["Content-Security-Policy"] = CSP
    antwort.headers["Permissions-Policy"] = ("accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
                                             "microphone=(), payment=(), usb=(), interest-cohort=()")
    antwort.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    antwort.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if zugang.ist_https(request):
        antwort.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/"):
        antwort.headers["Cache-Control"] = "no-store"
    elif request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css")):
        # Nach einem Update sofort die neue Oberflaeche: immer nachfragen (ETag spart die Uebertragung)
        antwort.headers["Cache-Control"] = "no-cache"
    return antwort


# Zuletzt: alles, was keine API ist, kommt aus frontend/.
app.mount("/", StaticFiles(directory=config.WURZEL.parent / "frontend", html=True), name="oberflaeche")
