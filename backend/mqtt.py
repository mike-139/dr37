"""
DR-37 - Anbindung an Home Assistant ueber MQTT-Discovery.

Home Assistant legt die Geraete selbst an; eine eigene Integration ist
nicht noetig. Die Nachrichten entstehen in reinen Funktionen (ohne Netz
pruefbar), die Verbindung haelt eine duenne Klasse darum.

Themen:
  dr37/status                     online/offline (Letzter Wille)
  dr37/artikel/<id>/zustand       Preis, Verfuegbarkeit, Gesundheit (JSON)
  dr37/ereignis                   jeder Treffer (JSON), Ausloeser fuer Automationen
  dr37/notaus, dr37/notaus/setzen Schalter "Notaus" (stoppt Kaeufe)
"""
import json
import logging
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

import einstellungen
import konto
import tresor

log = logging.getLogger("dr37.mqtt")
STATUS = "dr37/status"
EREIGNIS = "dr37/ereignis"
NOTAUS = "dr37/notaus"
NOTAUS_SETZEN = "dr37/notaus/setzen"
PRAEFIX = "homeassistant"


def _geraet(a, shop: str | None = None) -> dict:
    """Ein Geraet je Artikel, in HA als 'DR-37 <Shop> <Artikel>' verbunden ueber das Geraet 'DR-37'."""
    artikel = a.name[len("DR-37"):].strip() if a.name.startswith("DR-37") else a.name
    name = " ".join(t for t in ("DR-37", (shop or "").strip(), artikel) if t)
    return {"identifiers": [f"dr37_artikel_{a.id}"], "name": name,
            "manufacturer": "DR-37", "model": "DR-37 Drop Runner", "via_device": "dr37"}


def _zustand_topic(aid: int) -> str:
    return f"dr37/artikel/{aid}/zustand"


def discovery(a, shop: str | None = None) -> list[tuple[str, str]]:
    basis = {"state_topic": _zustand_topic(a.id), "availability_topic": STATUS,
             "device": _geraet(a, shop)}
    return [
        (f"{PRAEFIX}/sensor/dr37_{a.id}_preis/config", json.dumps({
            **basis, "name": "Preis", "unique_id": f"dr37_{a.id}_preis",
            "unit_of_measurement": "EUR", "device_class": "monetary",
            "value_template": "{{ value_json.preis }}"})),
        (f"{PRAEFIX}/binary_sensor/dr37_{a.id}_verfuegbar/config", json.dumps({
            **basis, "name": "Verfügbar", "unique_id": f"dr37_{a.id}_verfuegbar",
            "value_template": "{{ 'ON' if value_json.verfuegbar else 'OFF' }}"})),
        (f"{PRAEFIX}/sensor/dr37_{a.id}_gesundheit/config", json.dumps({
            **basis, "name": "Quelle", "unique_id": f"dr37_{a.id}_gesundheit",
            "entity_category": "diagnostic", "value_template": "{{ value_json.gesundheit }}"})),
    ]


def discovery_artikel(s, a) -> list[tuple[str, str]]:
    """Discovery eines Artikels mit dem Namen seines Shops (offene Sitzung s)."""
    import shops
    shop = s.get(shops.Shop, a.shop_id)
    return discovery(a, shop.name if shop else None)


def entfernen(aid: int) -> list[tuple[str, str]]:
    return [(f"{PRAEFIX}/sensor/dr37_{aid}_preis/config", ""),
            (f"{PRAEFIX}/binary_sensor/dr37_{aid}_verfuegbar/config", ""),
            (f"{PRAEFIX}/sensor/dr37_{aid}_gesundheit/config", "")]


def discovery_global() -> list[tuple[str, str]]:
    geraet = {"identifiers": ["dr37"], "name": "DR-37", "manufacturer": "DR-37",
              "model": "DR-37 Drop Runner"}
    return [
        (f"{PRAEFIX}/switch/dr37_notaus/config", json.dumps({
            "name": "Notaus", "unique_id": "dr37_notaus", "command_topic": NOTAUS_SETZEN,
            "state_topic": NOTAUS, "availability_topic": STATUS, "device": geraet,
            "icon": "mdi:hand-back-left"})),
        (f"{PRAEFIX}/binary_sensor/dr37_status/config", json.dumps({
            "name": "Status", "unique_id": "dr37_status", "state_topic": STATUS,
            "payload_on": "online", "payload_off": "offline",
            "device_class": "connectivity", "device": geraet})),
    ]


def _zeit(z):
    return z.isoformat() if z is not None else None


def zustand(a, m, vorher=None) -> list[tuple[str, str]]:
    """
    Zustand nach JEDER Messung. Die Gesundheit kommt immer mit, sonst sieht
    HA eine CAPTCHA- oder Fehlerseite nie. Preis, Verfuegbarkeit und
    Kaufknopf stammen nur aus vollstaendigen Messungen; nach einer
    unvollstaendigen bleiben die zuletzt bekannten stehen.
    """
    quelle = m if m.vollstaendig else vorher
    if quelle is None:
        preis = verfuegbar = kaufknopf = None
    else:
        preis = float(quelle.preis) if quelle.preis is not None else None
        verfuegbar = quelle.verfuegbar
        kaufknopf = quelle.signal_dict.get("kaufknopf")
    return [(_zustand_topic(a.id), json.dumps({
        "preis": preis, "verfuegbar": verfuegbar, "gesundheit": a.gesundheit,
        "kaufknopf": kaufknopf, "stand": _zeit(m.zeit),
        "letzte_vollstaendige": _zeit(quelle.zeit) if quelle is not None else None}))]


def ereignis(t) -> tuple[str, str]:
    return EREIGNIS, json.dumps({
        "art": t.art, "arten": list(t.arten or [t.art]),
        "artikel_id": t.artikel_id, "name": t.name, "url": t.url,
        "preis": float(t.preis) if t.preis is not None else None,
        "verfuegbar": t.verfuegbar, "zeit": t.zeit.isoformat(),
        "shop": getattr(t, "shop", None), "grund": getattr(t, "grund", None)})


def notaus_aktiv() -> bool:
    return bool(einstellungen.lesen("notaus", False))


def befehl(topic: str, payload: str) -> list[tuple[str, str]]:
    """Eingehende Nachricht verarbeiten; gibt die Antworten zum Senden zurueck."""
    if topic == NOTAUS_SETZEN and payload in ("ON", "OFF"):
        einstellungen.schreiben("notaus", payload == "ON")
        return [(NOTAUS, payload)]
    return []


# ----------------------------------------------------------------------
# Verbindung
# ----------------------------------------------------------------------
def tls_kontext(cfg: dict) -> Optional[ssl.SSLContext]:
    """TLS-Kontext fuer den Broker: Zertifikat und Rechnername werden geprueft, mindestens TLS 1.2.
    Mit eigener CA (PEM) fuer Broker mit selbst ausgestelltem Zertifikat."""
    if not cfg.get("tls"):
        return None
    ca = cfg.get("ca_pem") or None
    k = ssl.create_default_context(cadata=ca)
    k.minimum_version = ssl.TLSVersion.TLSv1_2
    return k


def diagnose(cfg: dict) -> str:
    """Findet heraus, woran eine Verbindung scheitert (paho meldet bei Netz-/TLS-Fehlern keine Ursache)."""
    host, port = cfg["host"], int(cfg.get("port", 1883))
    try:
        roh = socket.create_connection((host, port), timeout=5)
    except socket.gaierror:
        return f"Name nicht aufloesbar: {host}"
    except ConnectionRefusedError:
        return f"Verbindung abgelehnt - lauscht der Broker auf Port {port}?"
    except (socket.timeout, TimeoutError):
        return f"Zeitueberschreitung bei {host}:{port}"
    except OSError as e:
        return f"Netzwerkfehler: {e.strerror or e}"
    with roh:
        kontext = tls_kontext(cfg)
        if kontext is None:
            return "Verbindung steht, Broker meldet sich aber nicht richtig (Zugangsdaten oder Protokoll pruefen)"
        try:
            with kontext.wrap_socket(roh, server_hostname=host):
                return "TLS steht, Broker meldet sich aber nicht richtig (Zugangsdaten pruefen)"
        except ssl.SSLCertVerificationError as e:
            return f"Zertifikat nicht akzeptiert: {e.verify_message or e}"
        except ssl.SSLError as e:
            return f"TLS-Fehler (spricht der Port wirklich TLS?): {e.reason or e}"
        except OSError as e:
            return f"Netzwerkfehler bei TLS: {e.strerror or e}"


def _jetzt() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Verbindung:
    def __init__(self):
        self.client = None
        self.sperre = threading.Lock()
        self.stand = {"zustand": "aus", "meldung": "", "zeit": None}
        self._letzte_diagnose = 0.0

    def _stand(self, zustand: str, meldung: str = "") -> None:
        if (self.stand["zustand"], self.stand["meldung"]) != (zustand, meldung):
            if zustand == "fehler":
                log.warning("MQTT: %s", meldung)
            elif zustand == "verbunden":
                log.info("MQTT verbunden")
        self.stand = {"zustand": zustand, "meldung": meldung, "zeit": _jetzt()}

    def starten(self) -> None:
        cfg = einstellungen.lesen("mqtt")
        if not cfg or not cfg.get("host"):
            self._stand("aus")
            return
        import paho.mqtt.client as paho
        c = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id="dr37")
        if cfg.get("benutzer"):
            pw = tresor.entschluesseln(cfg["passwort"]) if cfg.get("passwort") else None
            c.username_pw_set(cfg["benutzer"], pw)
        kontext = tls_kontext(cfg)
        if kontext is not None:
            c.tls_set_context(kontext)
        c.will_set(STATUS, "offline", retain=True)
        c.on_connect = self._verbunden
        c.on_connect_fail = lambda *_: self._fehlgeschlagen(cfg)
        c.on_disconnect = self._getrennt
        c.on_message = self._nachricht
        self._stand("verbinde")
        c.connect_async(cfg["host"], int(cfg.get("port", 1883)))
        c.loop_start()
        self.client = c

    def _fehlgeschlagen(self, cfg: dict) -> None:
        """Verbindungsaufbau gescheitert; Ursache hoechstens einmal je 60 s ermitteln."""
        if time.monotonic() - self._letzte_diagnose < 60 and self.stand["zustand"] == "fehler":
            return
        self._letzte_diagnose = time.monotonic()
        try:
            grund = diagnose(cfg)
        except Exception as e:  # noqa: BLE001
            grund = f"unbekannter Fehler: {e}"
        self._stand("fehler", grund)

    def _getrennt(self, client, userdata, flags, reason_code, properties=None):
        if self.client is not None and self.stand["zustand"] == "verbunden":
            self._stand("fehler", f"Verbindung getrennt: {reason_code}")

    def stoppen(self) -> None:
        if self.client is not None:
            self.client.publish(STATUS, "offline", retain=True)
            self.client.loop_stop()
            self.client.disconnect()
            self.client = None

    def senden(self, nachrichten, retain: bool = True) -> None:
        if self.client is None:
            return
        for topic, payload in nachrichten:
            self.client.publish(topic, payload, retain=retain)

    def _verbunden(self, client, userdata=None, flags=None, reason_code=None, properties=None):
        if reason_code is not None and getattr(reason_code, "is_failure", False):
            self._stand("fehler", f"Broker lehnt ab: {reason_code}")
            return
        self._stand("verbunden")
        client.subscribe(NOTAUS_SETZEN)
        self.senden(discovery_global())
        self.senden([(STATUS, "online"), (NOTAUS, "ON" if notaus_aktiv() else "OFF")])
        import artikel as artikel_mod
        import models
        import shops
        from sqlalchemy import select
        with models.sitzung() as s:
            namen = {x.id: x.name for x in s.scalars(select(shops.Shop))}
            for a in s.scalars(select(artikel_mod.Artikel)):
                self.senden(discovery(a, namen.get(a.shop_id)))

    def _nachricht(self, client, userdata, msg):
        try:
            self.senden(befehl(msg.topic, msg.payload.decode(errors="replace")))
        except Exception:  # noqa: BLE001
            log.exception("MQTT-Befehl fehlgeschlagen")


verbindung = Verbindung()


# ----------------------------------------------------------------------
# Einstellungen
# ----------------------------------------------------------------------
class MqttDaten(BaseModel):
    host: str = Field(default="", max_length=255)
    port: int = Field(default=1883, ge=1, le=65535)
    benutzer: str = Field(default="", max_length=200)
    passwort: Optional[str] = Field(default=None, max_length=500)
    tls: bool = False
    # None = unveraendert, "" = eigene CA entfernen (dann gilt der Standard-Vertrauensspeicher)
    ca_pem: Optional[str] = Field(default=None, max_length=20000)

    @field_validator("host")
    @classmethod
    def _nur_rechnername(cls, v: str) -> str:
        v = v.strip()
        if "://" in v or "/" in v or any(c.isspace() for c in v):
            raise ValueError("Nur Rechnername oder IP-Adresse eintragen, ohne https:// und ohne Pfad.")
        return v


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


@router.get("/api/einstellungen/mqtt")
def mqtt_lesen():
    cfg = einstellungen.lesen("mqtt", {}) or {}
    return {"host": cfg.get("host", ""), "port": cfg.get("port", 1883),
            "benutzer": cfg.get("benutzer", ""), "passwort_hinterlegt": bool(cfg.get("passwort")),
            "tls": bool(cfg.get("tls")), "ca_hinterlegt": bool(cfg.get("ca_pem")),
            "stand": dict(verbindung.stand)}


@router.put("/api/einstellungen/mqtt")
def mqtt_setzen(d: MqttDaten):
    alt = einstellungen.lesen("mqtt", {}) or {}
    ca = alt.get("ca_pem") if d.ca_pem is None else d.ca_pem.strip()
    neu = {"host": d.host, "port": d.port, "benutzer": d.benutzer,
           "passwort": tresor.verschluesseln(d.passwort) if d.passwort else alt.get("passwort"),
           "tls": d.tls, "ca_pem": ca or ""}
    try:
        tls_kontext(neu)
    except (ssl.SSLError, ValueError):
        raise HTTPException(422, "Das CA-Zertifikat ist kein gueltiges PEM.") from None
    einstellungen.schreiben("mqtt", neu)
    verbindung.stoppen()
    verbindung.starten()
    return {"ok": True}
