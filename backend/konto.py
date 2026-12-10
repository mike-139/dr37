"""
DR-37 - das eine Benutzerkonto, Anmeldung und Sitzungen.

Ablauf:
  POST /api/login        Passwort pruefen. Ohne eingerichteten zweiten
                         Faktor: schritt "fertig", Sitzung entsteht. Sonst
                         schritt "code" mit kurzlebigem Vorgang.
  POST /api/login/code   TOTP-Code oder Rettungscode, dann die Sitzung.
  /api/konto/totp/...    zweiten Faktor einrichten oder abschalten.

Passwort: scrypt. TOTP-Geheimnis im Tresor.
Drosselung: 5 Fehlversuche je Absender in 15 Minuten, danach 429.
"""
import hashlib
import json
import secrets
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import Boolean, Integer, String, Text, delete, select
from sqlalchemy.orm import Mapped, mapped_column

import models
import qrsvg
import totp
import tresor
from utctime import UTCDateTime, utcnow

COOKIE = "dr37_sitzung"
SITZUNG_DAUER = timedelta(hours=12)
VORGANG_DAUER = timedelta(minutes=5)
MAX_FEHL = 5
FENSTER = timedelta(minutes=15)

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 5
SCRYPT_MAXMEM = 256 * 1024 * 1024


class Konto(models.Basis):
    __tablename__ = "konto"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    benutzer: Mapped[str] = mapped_column(String(64), unique=True)
    passwort: Mapped[str] = mapped_column(String(256))
    totp_geheim: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    totp_aktiv: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_letzter_schritt: Mapped[int] = mapped_column(Integer, default=0)
    rettung: Mapped[str] = mapped_column(Text, default="[]")


class Sitzung(models.Basis):
    __tablename__ = "sitzung"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    ablauf = mapped_column(UTCDateTime, nullable=False)


# ----------------------------------------------------------------------
# Passwort
# ----------------------------------------------------------------------
def passwort_hash(passwort: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(passwort.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R,
                        p=SCRYPT_P, dklen=32, maxmem=SCRYPT_MAXMEM)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${dk.hex()}"


def passwort_passt(passwort: str, gespeichert: str) -> bool:
    try:
        art, n, r, p, salt, h = gespeichert.split("$")
        if art != "scrypt":
            return False
        dk = hashlib.scrypt(passwort.encode(), salt=bytes.fromhex(salt), n=int(n),
                            r=int(r), p=int(p), dklen=32, maxmem=SCRYPT_MAXMEM)
    except Exception:  # noqa: BLE001
        return False
    return secrets.compare_digest(dk.hex(), h)


# Vergleichswert fuer unbekannte Benutzernamen: dieselbe Rechenzeit wie
# bei einem echten Konto, damit die Antwortzeit nichts verraet.
_ATTRAPPE = passwort_hash(secrets.token_hex(16))


# ----------------------------------------------------------------------
# Konto verwalten (setup.sh, Pruefreihen)
# ----------------------------------------------------------------------
def anlegen(benutzer: str, passwort: str) -> None:
    """Legt das Konto an oder setzt Benutzer und Passwort neu. TOTP bleibt."""
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
        if k is None:
            k = Konto(benutzer=benutzer, passwort=passwort_hash(passwort))
            s.add(k)
        else:
            k.benutzer, k.passwort = benutzer, passwort_hash(passwort)
        s.commit()


def erstes_konto(benutzer: str = "admin") -> Optional[str]:
    """Legt das Konto mit Zufallspasswort an, falls noch keins besteht. Gibt das Passwort zurueck."""
    with models.sitzung() as s:
        if s.scalars(select(Konto)).first() is not None:
            return None
    passwort = secrets.token_urlsafe(18)
    anlegen(benutzer, passwort)
    return passwort


def zuruecksetzen() -> None:
    with models.sitzung() as s:
        s.execute(delete(Sitzung))
        s.execute(delete(Konto))
        s.commit()
    _VORGAENGE.clear()


# ----------------------------------------------------------------------
# Drosselung
# ----------------------------------------------------------------------
_FEHL: dict[str, list] = {}


def drossel_leeren() -> None:
    _FEHL.clear()


def _gesperrt(quelle: str) -> bool:
    jetzt = utcnow()
    liste = [t for t in _FEHL.get(quelle, []) if jetzt - t < FENSTER]
    if liste:
        _FEHL[quelle] = liste
    else:
        _FEHL.pop(quelle, None)
    return len(liste) >= MAX_FEHL


def _fehlversuch(quelle: str) -> None:
    _FEHL.setdefault(quelle, []).append(utcnow())


def _quelle(request) -> str:
    """
    Absenderadresse fuer die Drosselung. X-Forwarded-For wird NUR geglaubt,
    wenn die Verbindung vom eingetragenen Proxy kommt - sonst koennte jeder
    die Drosselung mit einer erfundenen Kopfzeile umgehen.
    """
    peer = request.client.host if request.client else "unbekannt"
    import zugang
    vertraut = zugang.proxies()
    if peer in vertraut:
        # VON RECHTS lesen: NPM haengt die gesehene Adresse an
        # ($proxy_add_x_forwarded_for), links steht, was der Aufrufer selbst
        # geschickt hat. Eingetragene Proxys werden uebersprungen.
        kette = [x.strip() for x in (request.headers.get("x-forwarded-for") or "").split(",")
                 if x.strip()]
        for adresse in reversed(kette):
            if adresse not in vertraut:
                return adresse
    return peer


# ----------------------------------------------------------------------
# Vorgaenge zwischen Passwort und Code
# ----------------------------------------------------------------------
_VORGAENGE: dict[str, dict] = {}


def _vorgang_neu(daten: dict) -> str:
    v = secrets.token_urlsafe(24)
    _VORGAENGE[v] = {**daten, "ablauf": utcnow() + VORGANG_DAUER}
    return v


def _vorgang_holen(v: str) -> Optional[dict]:
    daten = _VORGAENGE.pop(v, None)
    if daten is None or daten["ablauf"] < utcnow():
        return None
    return daten


# ----------------------------------------------------------------------
# Sitzungen
# ----------------------------------------------------------------------
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _sitzung_setzen(request: Request, antwort: Response) -> None:
    token = secrets.token_urlsafe(32)
    with models.sitzung() as s:
        s.add(Sitzung(token_hash=_hash(token), ablauf=utcnow() + SITZUNG_DAUER))
        s.commit()
    import zugang
    https = zugang.ist_https(request)
    antwort.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=https,
                       max_age=int(SITZUNG_DAUER.total_seconds()), path="/")


def angemeldet(dr37_sitzung: Optional[str] = Cookie(default=None)) -> str:
    """Abhaengigkeit fuer jede geschuetzte Route. Gibt den Benutzernamen zurueck."""
    if not dr37_sitzung:
        raise HTTPException(401, "nicht angemeldet")
    with models.sitzung() as s:
        sz = s.get(Sitzung, _hash(dr37_sitzung))
        if sz is None or sz.ablauf < utcnow():
            raise HTTPException(401, "nicht angemeldet")
        k = s.scalars(select(Konto)).first()
        return k.benutzer if k else ""


# ----------------------------------------------------------------------
# Routen
# ----------------------------------------------------------------------
router = APIRouter()


class LoginDaten(BaseModel):
    benutzer: str
    passwort: str


class CodeDaten(BaseModel):
    vorgang: str
    code: str


@router.post("/api/login")
def login(daten: LoginDaten, request: Request, antwort: Response):
    quelle = _quelle(request)
    if _gesperrt(quelle):
        raise HTTPException(429, "zu viele Fehlversuche")
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
    if k is None or k.benutzer != daten.benutzer:
        passwort_passt(daten.passwort, _ATTRAPPE)
        _fehlversuch(quelle)
        raise HTTPException(401, "Benutzer oder Passwort falsch")
    if not passwort_passt(daten.passwort, k.passwort):
        _fehlversuch(quelle)
        raise HTTPException(401, "Benutzer oder Passwort falsch")
    if not k.totp_aktiv:
        # Ohne zweiten Faktor gleich angemeldet. Eingerichtet wird er in den
        # Einstellungen; Shops und Artikel bleiben bis dahin gesperrt
        # (einrichtung.py).
        _sitzung_setzen(request, antwort)
        return {"schritt": "fertig"}
    return {"schritt": "code", "vorgang": _vorgang_neu({})}


@router.post("/api/login/code")
def login_code(daten: CodeDaten, request: Request, antwort: Response):
    quelle = _quelle(request)
    if _gesperrt(quelle):
        raise HTTPException(429, "zu viele Fehlversuche")
    v = _vorgang_holen(daten.vorgang)
    if v is None:
        _fehlversuch(quelle)
        raise HTTPException(401, "Vorgang abgelaufen")
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
        if k is None or not k.totp_aktiv or "einrichten" in v:
            _fehlversuch(quelle)
            raise HTTPException(401, "Vorgang abgelaufen")
        geheimnis = tresor.entschluesseln(k.totp_geheim)
        schritt = totp.passt(geheimnis, daten.code)
        if schritt is not None and schritt > k.totp_letzter_schritt:
            k.totp_letzter_schritt = schritt
            s.commit()
            _sitzung_setzen(request, antwort)
            return {"ok": True}
        hashes = json.loads(k.rettung or "[]")
        treffer = totp.rettung_passt(daten.code, hashes)
        if treffer:
            hashes.remove(treffer)
            k.rettung = json.dumps(hashes)
            s.commit()
            _sitzung_setzen(request, antwort)
            return {"ok": True, "rettungscodes_uebrig": len(hashes)}
    _fehlversuch(quelle)
    raise HTTPException(401, "Code falsch")


@router.post("/api/logout")
def logout(antwort: Response, dr37_sitzung: Optional[str] = Cookie(default=None)):
    if dr37_sitzung:
        with models.sitzung() as s:
            s.execute(delete(Sitzung).where(Sitzung.token_hash == _hash(dr37_sitzung)))
            s.commit()
    antwort.delete_cookie(COOKIE, path="/")
    return {"ok": True}


def totp_aktiv() -> bool:
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
        return bool(k and k.totp_aktiv)


@router.get("/api/ich")
def ich(benutzer: str = Depends(angemeldet)):
    return {"benutzer": benutzer, "totp": totp_aktiv()}


# ----------------------------------------------------------------------
# Zweiter Faktor einrichten und abschalten (angemeldet)
# ----------------------------------------------------------------------
class TotpBestaetigen(BaseModel):
    vorgang: str
    code: str


class TotpAus(BaseModel):
    passwort: str
    code: str


def _nicht_schon_aktiv() -> None:
    # Ersetzen hiesse abschalten und neu einschalten - Abschalten verlangt
    # Passwort und Code, also auch hier. Sonst koennte ein gestohlenes
    # Sitzungscookie den Besitzer aussperren.
    if totp_aktiv():
        raise HTTPException(409, "Die Zwei-Faktor-Anmeldung ist schon eingerichtet. "
                                 "Zum Neueinrichten erst abschalten.")


@router.post("/api/konto/totp/start")
def totp_start(benutzer: str = Depends(angemeldet)):
    _nicht_schon_aktiv()
    geheimnis = totp.geheimnis_erzeugen()
    v = _vorgang_neu({"einrichten": geheimnis})
    adresse = totp.einrichtungs_adresse(geheimnis, benutzer, "DR-37")
    return {"vorgang": v, "geheimnis": geheimnis, "adresse": adresse,
            "qr_svg": qrsvg.svg(adresse, modul=5, rand=4)}


@router.post("/api/konto/totp/bestaetigen")
def totp_bestaetigen(daten: TotpBestaetigen, benutzer: str = Depends(angemeldet)):
    _nicht_schon_aktiv()
    v = _VORGAENGE.get(daten.vorgang)
    if v is None or "einrichten" not in v or v["ablauf"] < utcnow():
        raise HTTPException(400, "Einrichtung abgelaufen, bitte neu beginnen")
    schritt = totp.passt(v["einrichten"], daten.code)
    if schritt is None:
        # Vorgang bleibt bestehen: Tippfehler oder Uhrzeit, neu versuchen.
        raise HTTPException(400, "Code falsch")
    _VORGAENGE.pop(daten.vorgang, None)
    codes = totp.rettungscodes()
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
        k.totp_geheim = tresor.verschluesseln(v["einrichten"])
        k.totp_aktiv, k.totp_letzter_schritt = True, schritt
        k.rettung = json.dumps([totp.rettung_hash(c) for c in codes])
        s.commit()
    return {"ok": True, "rettungscodes": codes}


@router.post("/api/konto/totp/aus")
def totp_aus(daten: TotpAus, benutzer: str = Depends(angemeldet)):
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
        if not k.totp_aktiv:
            return {"ok": True}
        ok = passwort_passt(daten.passwort, k.passwort)
        schritt = totp.passt(tresor.entschluesseln(k.totp_geheim), daten.code) if ok else None
        if schritt is None or schritt <= k.totp_letzter_schritt:
            raise HTTPException(400, "Passwort oder Code falsch")
        k.totp_aktiv, k.totp_geheim, k.rettung = False, None, "[]"
        s.commit()
    return {"ok": True}
