"""
DR-37 - das eine Benutzerkonto, Anmeldung und Sitzungen.

Ablauf:
  POST /api/login        Passwort pruefen. Ohne eingerichteten zweiten
                         Faktor: schritt "fertig", Sitzung entsteht. Sonst
                         schritt "code" mit kurzlebigem Vorgang.
  POST /api/login/code   TOTP-Code oder Rettungscode, dann die Sitzung.
  /api/konto/totp/...    zweiten Faktor einrichten oder abschalten.

Passwort: scrypt. TOTP-Geheimnis im Tresor.
Drosselung: 5 Fehlversuche je Absender in 15 Minuten, danach 429; dazu
20 Fehlversuche insgesamt (kontoweit), damit viele Absender zusammen nicht
unbegrenzt raten koennen. Die Zaehlung steht in der Datenbank und
ueberlebt einen Neustart.
Sitzung: 60 Minuten Leerlauf, 12 Stunden insgesamt; bei HTTPS mit dem
Cookie-Praefix __Host-.
"""
import hashlib
import json
import logging
import re
import secrets
import sys
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import Boolean, Integer, String, Text, delete, func, select
from sqlalchemy.orm import Mapped, mapped_column

import models
import qrsvg
import totp
import tresor
from utctime import UTCDateTime, utcnow

COOKIE = "dr37_sitzung"
COOKIE_HTTPS = "__Host-dr37_sitzung"
SITZUNG_DAUER = timedelta(hours=12)
LEERLAUF = timedelta(minutes=60)
AKTIVITAET_ALLE = timedelta(seconds=60)
VORGANG_DAUER = timedelta(minutes=5)
MAX_FEHL = 5
MAX_FEHL_KONTO = 20
FENSTER = timedelta(minutes=15)
MIN_LAENGE = 12

# scrypt nach OWASP: N=2^17, r=8, p=1 (rund 128 MiB je Pruefung).
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 17, 8, 1
SCRYPT_MAXMEM = 256 * 1024 * 1024

# Sicherheitsprotokoll: eigene Zeilen im Journal (stderr des Dienstes).
sicherheit = logging.getLogger("dr37.sicherheit")
if not sicherheit.handlers:
    _h = logging.StreamHandler(sys.stderr)
    _h.setFormatter(logging.Formatter("SICHERHEIT %(message)s"))
    sicherheit.addHandler(_h)
    sicherheit.setLevel(logging.INFO)
    sicherheit.propagate = False


def protokoll(ereignis: str, quelle: str = "", **zusatz) -> None:
    """Eine Zeile je Ereignis. Nie Passwoerter oder Codes; Steuerzeichen werden entfernt."""
    def sauber(x) -> str:
        return re.sub(r"[^\x20-\x7e]", "?", str(x))[:120]
    teile = [sauber(ereignis)]
    if quelle:
        teile.append(f"von={sauber(quelle)}")
    teile += [f"{sauber(k)}={sauber(v)}" for k, v in zusatz.items()]
    sicherheit.info(" ".join(teile))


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
    zuletzt = mapped_column(UTCDateTime, nullable=True)


class Anmeldefehler(models.Basis):
    __tablename__ = "anmeldefehler"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zeit = mapped_column(UTCDateTime, nullable=False, index=True)
    quelle: Mapped[str] = mapped_column(String(64), index=True)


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
_attrappe_wert: Optional[str] = None


def _attrappe() -> str:
    global _attrappe_wert
    if _attrappe_wert is None:
        _attrappe_wert = passwort_hash(secrets.token_hex(16))
    return _attrappe_wert


def hash_veraltet(gespeichert: str) -> bool:
    try:
        art, n, r, p, _salt, _h = gespeichert.split("$")
        return art == "scrypt" and (int(n), int(r), int(p)) != (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    except ValueError:
        return False


# ----------------------------------------------------------------------
# Konto verwalten (setup.sh, Pruefreihen)
# ----------------------------------------------------------------------
def anlegen(benutzer: str, passwort: str) -> None:
    """Legt das Konto an oder setzt Benutzer und Passwort neu. TOTP bleibt."""
    if len(passwort) < MIN_LAENGE:
        raise ValueError(f"Das Passwort muss mindestens {MIN_LAENGE} Zeichen haben.")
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
        s.execute(delete(Anmeldefehler))
        s.execute(delete(Konto))
        s.commit()
    _VORGAENGE.clear()


# ----------------------------------------------------------------------
# Drosselung
# ----------------------------------------------------------------------
KONTOWEIT = "*konto*"


def drossel_leeren() -> None:
    with models.sitzung() as s:
        s.execute(delete(Anmeldefehler))
        s.commit()


def _gesperrt(quelle: str) -> bool:
    grenze = utcnow() - FENSTER
    with models.sitzung() as s:
        s.execute(delete(Anmeldefehler).where(Anmeldefehler.zeit < grenze))
        s.commit()
        je = s.scalar(select(func.count()).select_from(Anmeldefehler)
                      .where(Anmeldefehler.quelle == quelle[:64])) or 0
        gesamt = s.scalar(select(func.count()).select_from(Anmeldefehler)
                          .where(Anmeldefehler.quelle == KONTOWEIT)) or 0
    return je >= MAX_FEHL or gesamt >= MAX_FEHL_KONTO


def _fehlversuch(quelle: str, was: str = "Anmeldung") -> None:
    jetzt = utcnow()
    with models.sitzung() as s:
        s.add(Anmeldefehler(zeit=jetzt, quelle=quelle[:64]))
        s.add(Anmeldefehler(zeit=jetzt, quelle=KONTOWEIT))
        s.commit()
    protokoll(f"{was} fehlgeschlagen", quelle)


def _drossel_pruefen(request) -> str:
    quelle = _quelle(request)
    if _gesperrt(quelle):
        protokoll("Anmeldung gedrosselt", quelle)
        raise HTTPException(429, "zu viele Fehlversuche")
    return quelle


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


def _cookie_aus(request: Request) -> Optional[str]:
    return request.cookies.get(COOKIE_HTTPS) or request.cookies.get(COOKIE)


def _sitzung_setzen(request: Request, antwort: Response, quelle: str = "") -> None:
    token = secrets.token_urlsafe(32)
    jetzt = utcnow()
    with models.sitzung() as s:
        s.execute(delete(Sitzung).where(Sitzung.ablauf < jetzt))
        s.add(Sitzung(token_hash=_hash(token), ablauf=jetzt + SITZUNG_DAUER, zuletzt=jetzt))
        s.commit()
    import zugang
    https = zugang.ist_https(request)
    # __Host-: nur ueber HTTPS, ohne Domain, Pfad "/" - laesst sich nicht von Nachbar-Subdomains setzen.
    antwort.set_cookie(COOKIE_HTTPS if https else COOKIE, token, httponly=True,
                       samesite="strict", secure=https,
                       max_age=int(SITZUNG_DAUER.total_seconds()), path="/")
    protokoll("Anmeldung erfolgreich", quelle or _quelle(request))


def _andere_sitzungen_beenden(request: Request) -> None:
    """Nach einer Aenderung am zweiten Faktor: alle Sitzungen ausser der eigenen beenden."""
    eigene = _cookie_aus(request)
    with models.sitzung() as s:
        q = delete(Sitzung)
        if eigene:
            q = q.where(Sitzung.token_hash != _hash(eigene))
        s.execute(q)
        s.commit()


def angemeldet(request: Request) -> str:
    """Abhaengigkeit fuer jede geschuetzte Route. Gibt den Benutzernamen zurueck."""
    token = _cookie_aus(request)
    if not token:
        raise HTTPException(401, "nicht angemeldet")
    jetzt = utcnow()
    with models.sitzung() as s:
        sz = s.get(Sitzung, _hash(token))
        if sz is None or sz.ablauf < jetzt:
            raise HTTPException(401, "nicht angemeldet")
        zuletzt = sz.zuletzt
        if zuletzt is not None and jetzt - zuletzt > LEERLAUF:
            s.delete(sz)
            s.commit()
            raise HTTPException(401, "nicht angemeldet")
        if zuletzt is None or jetzt - zuletzt > AKTIVITAET_ALLE:
            sz.zuletzt = jetzt
            s.commit()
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
    quelle = _drossel_pruefen(request)
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
    if k is None or not secrets.compare_digest(k.benutzer.encode(), daten.benutzer.encode()):
        passwort_passt(daten.passwort, _attrappe())
        _fehlversuch(quelle)
        raise HTTPException(401, "Benutzer oder Passwort falsch")
    if not passwort_passt(daten.passwort, k.passwort):
        _fehlversuch(quelle)
        raise HTTPException(401, "Benutzer oder Passwort falsch")
    if hash_veraltet(k.passwort):
        with models.sitzung() as s:
            k2 = s.scalars(select(Konto)).first()
            k2.passwort = passwort_hash(daten.passwort)
            s.commit()
    if not k.totp_aktiv:
        # Ohne zweiten Faktor gleich angemeldet. Eingerichtet wird er in den
        # Einstellungen; Shops und Artikel bleiben bis dahin gesperrt
        # (einrichtung.py).
        _sitzung_setzen(request, antwort, quelle)
        return {"schritt": "fertig"}
    return {"schritt": "code", "vorgang": _vorgang_neu({})}


@router.post("/api/login/code")
def login_code(daten: CodeDaten, request: Request, antwort: Response):
    quelle = _drossel_pruefen(request)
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
            _sitzung_setzen(request, antwort, quelle)
            return {"ok": True}
        hashes = json.loads(k.rettung or "[]")
        treffer = totp.rettung_passt(daten.code, hashes)
        if treffer:
            hashes.remove(treffer)
            k.rettung = json.dumps(hashes)
            s.commit()
            protokoll("Rettungscode verbraucht", quelle, uebrig=len(hashes))
            _sitzung_setzen(request, antwort, quelle)
            return {"ok": True, "rettungscodes_uebrig": len(hashes)}
    _fehlversuch(quelle)
    raise HTTPException(401, "Code falsch")


@router.post("/api/logout")
def logout(request: Request, antwort: Response):
    token = _cookie_aus(request)
    if token:
        with models.sitzung() as s:
            s.execute(delete(Sitzung).where(Sitzung.token_hash == _hash(token)))
            s.commit()
        protokoll("Abmeldung", _quelle(request))
    antwort.delete_cookie(COOKIE, path="/")
    antwort.delete_cookie(COOKIE_HTTPS, path="/", secure=True)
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
def totp_bestaetigen(daten: TotpBestaetigen, request: Request, benutzer: str = Depends(angemeldet)):
    quelle = _drossel_pruefen(request)
    _nicht_schon_aktiv()
    v = _VORGAENGE.get(daten.vorgang)
    if v is None or "einrichten" not in v or v["ablauf"] < utcnow():
        raise HTTPException(400, "Einrichtung abgelaufen, bitte neu beginnen")
    schritt = totp.passt(v["einrichten"], daten.code)
    if schritt is None:
        # Vorgang bleibt bestehen: Tippfehler oder Uhrzeit, neu versuchen.
        _fehlversuch(quelle, "Zwei-Faktor-Einrichtung")
        raise HTTPException(400, "Code falsch")
    _VORGAENGE.pop(daten.vorgang, None)
    codes = totp.rettungscodes()
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
        k.totp_geheim = tresor.verschluesseln(v["einrichten"])
        k.totp_aktiv, k.totp_letzter_schritt = True, schritt
        k.rettung = json.dumps([totp.rettung_hash(c) for c in codes])
        s.commit()
    protokoll("Zwei-Faktor-Anmeldung eingerichtet", quelle)
    _andere_sitzungen_beenden(request)
    return {"ok": True, "rettungscodes": codes}


@router.post("/api/konto/totp/aus")
def totp_aus(daten: TotpAus, request: Request, benutzer: str = Depends(angemeldet)):
    quelle = _drossel_pruefen(request)
    with models.sitzung() as s:
        k = s.scalars(select(Konto)).first()
        if not k.totp_aktiv:
            return {"ok": True}
        ok = passwort_passt(daten.passwort, k.passwort)
        schritt = totp.passt(tresor.entschluesseln(k.totp_geheim), daten.code) if ok else None
        if schritt is None or schritt <= k.totp_letzter_schritt:
            _fehlversuch(quelle, "Zwei-Faktor abschalten")
            raise HTTPException(400, "Passwort oder Code falsch")
        k.totp_aktiv, k.totp_geheim, k.rettung = False, None, "[]"
        s.commit()
    protokoll("Zwei-Faktor-Anmeldung abgeschaltet", quelle)
    _andere_sitzungen_beenden(request)
    return {"ok": True}
