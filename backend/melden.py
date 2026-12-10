"""
DR-37 - Benachrichtigungen.

Ein Kanal hat eine Art (Pushover, ntfy, Telegram, E-Mail oder eine
eigene Apprise-Adresse) und die Felder dieser Art. Daraus baut DR-37 die
Apprise-Adresse. Alles liegt im Tresor; ueber die API gehen geheime
Felder nie zurueck, nur dass sie gesetzt sind.

Jeder Kanal wird einzeln angesprochen: faellt einer aus, bekommen die
anderen die Meldung trotzdem.
"""
import json
import logging
import re
import secrets
from decimal import Decimal
from typing import Optional
from urllib.parse import quote, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import einstellungen
import konto
import tresor

log = logging.getLogger("dr37.melden")

TITEL = {
    "de": {"wieder_verfuegbar": "{name} ist verfügbar",
           "kaufknopf_aktiv": "{name}: Kaufen ist freigeschaltet",
           "preis_unter": "{name} unter deiner Preisgrenze",
           "preisfall": "{name} ist deutlich günstiger",
           "im_warenkorb": "{vor}{name} liegt im Warenkorb",
           "warenkorb_fehler": "{vor}{name}: Warenkorb vorbereiten fehlgeschlagen",
           "kauf_ausgeloest": "{vor}{name} – Kauf ausgelöst",
           "kauf_beendet": "{vor}{name} – Kaufablauf beendet",
           "kauf_fehler": "{vor}{name} – Kauf nicht ausgeführt",
           "test": "DR-37 Testnachricht"},
    "en": {"wieder_verfuegbar": "{name} is available",
           "kaufknopf_aktiv": "{name}: purchase is open",
           "preis_unter": "{name} below your price limit",
           "preisfall": "{name} dropped in price",
           "im_warenkorb": "{vor}{name} is in your cart",
           "warenkorb_fehler": "{vor}{name}: preparing the cart failed",
           "kauf_ausgeloest": "{vor}{name} – purchase triggered",
           "kauf_beendet": "{vor}{name} – purchase run finished",
           "kauf_fehler": "{vor}{name} – purchase not carried out",
           "test": "DR-37 test message"},
}
TEXT = {"de": "Preis: {preis}\n{url}", "en": "Price: {preis}\n{url}"}
# Eigene Texte fuer die Warenkorb-Meldungen; {grund} kommt aus dem Lauf
TEXT_ART = {
    "de": {"im_warenkorb": "Jetzt im Shop anmelden und bezahlen:\n{url}",
           "warenkorb_fehler": "{grund}\nSelbst bestellen:\n{url}",
           "kauf_ausgeloest": "Falls deine Bank fragt: jetzt in der App freigeben.\n{url}",
           "kauf_beendet": "Bitte die Bestellung im Shop prüfen. Letzte Seite:\n{url}",
           "kauf_fehler": "{grund}\n{url}"},
    "en": {"im_warenkorb": "Log in to the shop and pay now:\n{url}",
           "warenkorb_fehler": "{grund}\nOrder it yourself:\n{url}",
           "kauf_ausgeloest": "If your bank asks: approve it in the app now.\n{url}",
           "kauf_beendet": "Please check the order in the shop. Last page:\n{url}",
           "kauf_fehler": "{grund}\n{url}"},
}
TEST_TEXT = {"de": "Dieser Kanal funktioniert.", "en": "This channel works."}


def _preis(p: Optional[Decimal], sprache: str) -> str:
    if p is None:
        return "?"
    if sprache == "en":
        return f"€{p:,.2f}"
    return f"{p:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"


class Zustellfehler(Exception):
    """Der Dienst hat abgelehnt; der Text nennt den Grund."""


def _senden_an(url: str, titel: str, text: str) -> bool:
    import apprise
    a = apprise.Apprise()
    if not a.add(url):
        raise Zustellfehler("Angaben unvollständig oder ungültig")
    with apprise.LogCapture(level=logging.WARNING, fmt="%(message)s") as protokoll:
        ok = bool(a.notify(title=titel, body=text))
    if not ok:
        zeilen = [z for z in protokoll.getvalue().splitlines() if z.strip()]
        raise Zustellfehler(" / ".join(zeilen[-2:]) or "Dienst hat nicht angenommen")
    return True


# ----------------------------------------------------------------------
# Kanalarten
# ----------------------------------------------------------------------
# (name, geheim, pflicht, standard)
ARTEN = {
    "pushover": [("benutzer", True, True, ""), ("token", True, True, ""), ("geraet", False, False, "")],
    "ntfy": [("server", False, False, "ntfy.sh"), ("thema", False, True, ""), ("token", True, False, "")],
    "telegram": [("bot_token", True, True, ""), ("chat_id", False, True, "")],
    "email": [("server", False, True, ""), ("port", False, True, "587"), ("benutzer", False, True, ""),
              ("passwort", True, True, ""), ("absender", False, False, ""), ("empfaenger", False, True, "")],
    "adresse": [("adresse", True, True, "")],
}


def _q(v: str) -> str:
    return quote(str(v), safe="")


def _host(v: str) -> str:
    v = (v or "").strip()
    if "://" in v:
        v = urlsplit(v).netloc
    return v.strip("/")


def adresse_bauen(art: str, f: dict) -> str:
    g = lambda n: str(f.get(n) or "").strip()  # noqa: E731
    if art == "pushover":
        url = f"pover://{_q(g('benutzer'))}@{_q(g('token'))}"
        return url + (f"/{_q(g('geraet'))}" if g("geraet") else "")
    if art == "ntfy":
        url = f"ntfys://{_host(g('server')) or 'ntfy.sh'}/{_q(g('thema'))}"
        return url + (f"?token={_q(g('token'))}" if g("token") else "")
    if art == "telegram":
        return f"tgram://{g('bot_token')}/{_q(g('chat_id'))}"
    if art == "email":
        args = {"to": g("empfaenger")}
        if g("absender"):
            args["from"] = g("absender")
        if g("port") == "465":
            args["mode"] = "ssl"
        return (f"mailtos://{_q(g('benutzer'))}:{_q(g('passwort'))}@{_host(g('server'))}:{g('port')}"
                f"?{urlencode(args, quote_via=quote, safe='')}")
    if art == "adresse":
        return g("adresse")
    raise ValueError("unbekannte Kanalart")


def _normal(k: dict) -> dict:
    """Gespeicherten Kanal in die aktuelle Form bringen (alte: nur name + url)."""
    if "art" not in k:
        k = {"id": k.get("id") or secrets.token_hex(4), "name": k["name"], "art": "adresse",
             "felder": {"adresse": k["url"]}}
    return {**k, "url": adresse_bauen(k["art"], k["felder"])}


def kanaele() -> list[dict]:
    roh = einstellungen.lesen("kanaele")
    return [_normal(k) for k in json.loads(tresor.entschluesseln(roh))] if roh else []


def kanaele_speichern(liste: list[dict]) -> None:
    liste = [{x: k[x] for x in k if x != "url"} if "art" in k else k for k in liste]
    einstellungen.schreiben("kanaele", tresor.verschluesseln(json.dumps(liste)))


def _ohne_geheimnisse(text: str, k: dict) -> str:
    geheim = {n for n, g, _, _ in ARTEN.get(k["art"], []) if g}
    for n, v in k["felder"].items():
        if n in geheim and v:
            text = text.replace(str(v), "***").replace(_q(v), "***")
    return text


def _an_alle(titel: str, text: str, nur=None, gruende: Optional[dict] = None) -> dict:
    ergebnis = {}
    for k in kanaele():
        if nur is not None and k["name"] not in nur:
            continue
        try:
            ergebnis[k["name"]] = bool(_senden_an(k["url"], titel, text))
        except Exception as e:  # noqa: BLE001  ein Kanal darf die anderen nicht aufhalten
            grund = _ohne_geheimnisse(str(e) if isinstance(e, Zustellfehler) else type(e).__name__, k)
            log.warning("Kanal %s fehlgeschlagen: %s", k["name"], grund)
            ergebnis[k["name"]] = False
            if gruende is not None:
                gruende[k["name"]] = grund
    return ergebnis


ZUSATZ = {
    "de": {"wieder_verfuegbar": "Verfügbar", "kaufknopf_aktiv": "Kaufen ist freigeschaltet",
           "preis_unter": "Preis unter deiner Preisgrenze", "preisfall": "Preis deutlich gefallen"},
    "en": {"wieder_verfuegbar": "Available", "kaufknopf_aktiv": "Purchase is open",
           "preis_unter": "Price below your limit", "preisfall": "Price dropped sharply"},
}
AUCH = {"de": "Außerdem", "en": "Also"}


def formulieren(treffer, sprache: str = "de") -> tuple[str, str]:
    sprache = sprache if sprache in TITEL else "de"
    shop = getattr(treffer, "shop", None)
    titel = TITEL[sprache][treffer.art].format(name=treffer.name, vor=f"{shop}: " if shop else "")
    if treffer.art in TEXT_ART[sprache]:
        return titel, TEXT_ART[sprache][treffer.art].format(
            url=treffer.url, grund=getattr(treffer, "grund", None) or "")
    text = TEXT[sprache].format(preis=_preis(treffer.preis, sprache), url=treffer.url)
    weitere = [a for a in (getattr(treffer, "arten", None) or []) if a != treffer.art]
    if weitere:
        text = f"{AUCH[sprache]}: " + ", ".join(ZUSATZ[sprache][a] for a in weitere) + "\n" + text
    return titel, text


def senden(treffer, sprache: str = "de", nur=None) -> dict:
    """An alle Kanaele, oder mit `nur` an die genannten (Nachsenden)."""
    titel, text = formulieren(treffer, sprache)
    return _an_alle(titel, text, nur)


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------
class Kanal(BaseModel):
    id: Optional[str] = Field(default=None, max_length=20)
    name: str = Field(min_length=1, max_length=60)
    art: str
    felder: dict[str, str] = Field(default_factory=dict)


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


@router.get("/api/einstellungen/kanalarten")
def kanalarten():
    return [{"art": art, "felder": [{"name": n, "geheim": g, "pflicht": p, "standard": d}
                                    for n, g, p, d in felder]}
            for art, felder in ARTEN.items()]


@router.get("/api/einstellungen/kanaele")
def kanaele_lesen():
    aus = []
    for k in kanaele():
        geheim = {n for n, g, _, _ in ARTEN[k["art"]] if g}
        aus.append({"id": k["id"], "name": k["name"], "art": k["art"],
                    "felder": {n: v for n, v in k["felder"].items() if n not in geheim},
                    "gesetzt": [n for n, v in k["felder"].items() if n in geheim and v]})
    return aus


@router.put("/api/einstellungen/kanaele")
def kanaele_setzen(liste: list[Kanal]):
    alt = {k["id"]: k for k in kanaele()}
    neu = []
    for k in liste:
        if k.art not in ARTEN:
            raise HTTPException(422, f"{k.name}: unbekannte Kanalart")
        vorher = alt.get(k.id, {}).get("felder", {}) if k.id and alt.get(k.id, {}).get("art") == k.art else {}
        felder = {}
        for n, geheim, pflicht, standard in ARTEN[k.art]:
            v = (k.felder.get(n) or "").strip()
            if not v and geheim:
                v = vorher.get(n, "")              # leer gelassen: gespeicherten Wert behalten
            if not v:
                v = standard
            if pflicht and not v:
                raise HTTPException(422, f"{k.name}: {n} fehlt")
            felder[n] = v
        if k.art == "adresse" and not re.match(r"^[a-z][a-z0-9+.-]*://", felder["adresse"]):
            raise HTTPException(422, f"{k.name}: keine gültige Adresse")
        neu.append({"id": k.id if k.id in alt else secrets.token_hex(4), "name": k.name,
                    "art": k.art, "felder": felder})
    kanaele_speichern(neu)
    return {"ok": True}


@router.post("/api/einstellungen/kanaele/test")
def kanaele_testen():
    sprache = einstellungen.lesen("sprache", "de")
    sprache = sprache if sprache in TITEL else "de"
    gruende: dict = {}
    erg = _an_alle(TITEL[sprache]["test"], TEST_TEXT[sprache], gruende=gruende)
    return {n: {"ok": ok, "grund": gruende.get(n)} for n, ok in erg.items()}
