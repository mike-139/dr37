"""
DR-37 - Ziele, die DR-37 abrufen darf.

DR-37 ruft Adressen ab, die der Benutzer einträgt, und läuft meist im
Heimnetz. Ohne Schutz ließe sich damit alles im LAN ansprechen (Router,
Proxmox, Home Assistant) und per Browser-Bild auslesen (Server-Side
Request Forgery). Deshalb gilt für jeden Abruf, auch für Weiterleitungen
und Unterressourcen im Browser:

  - nur http(s),
  - der Name muss zu öffentlichen Adressen auflösen. Loopback, private,
    Link-Local-, CGNAT-, Multicast- und reservierte Bereiche sind gesperrt.

Für Prüfreihen und eigene Testshops im LAN gibt es die Ausnahme
DR37_ERLAUBE_PRIVATE_ZIELE=1. Im Betrieb nicht setzen.

Restrisiko: zwischen Namensauflösung und Verbindung liegt ein kurzes
Fenster (DNS-Rebinding). Es ist klein, weil jede Anfrage einzeln und mit
kurz gemerktem Ergebnis geprüft wird, aber nicht null.
"""
import ipaddress
import os
import socket
import time
from typing import Optional
from urllib.parse import urlsplit

ERLAUBT = ("http", "https")
_MERK_S = 30
_merk: dict = {}


class ZielGesperrt(ValueError):
    """Das Ziel liegt nicht im öffentlichen Internet."""


def private_erlaubt() -> bool:
    return os.environ.get("DR37_ERLAUBE_PRIVATE_ZIELE", "0") == "1"


def adresse_oeffentlich(adresse: str) -> bool:
    try:
        ip = ipaddress.ip_address(adresse.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def host_pruefen(host: str) -> None:
    """Wirft ZielGesperrt, wenn der Name nicht ausschließlich öffentliche Adressen liefert."""
    if private_erlaubt():
        return
    host = (host or "").strip().strip("[]").rstrip(".").lower()
    if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ZielGesperrt("Das Ziel ist nicht öffentlich erreichbar.")
    try:
        ipaddress.ip_address(host.split("%")[0])
        adressen = [host]
    except ValueError:
        jetzt = time.monotonic()
        alt = _merk.get(host)
        if alt is not None and jetzt - alt[0] < _MERK_S:
            adressen = alt[1]
        else:
            try:
                infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            except OSError:
                raise ZielGesperrt("Der Name lässt sich nicht auflösen.") from None
            adressen = sorted({i[4][0] for i in infos})
            if len(_merk) > 500:
                _merk.clear()
            _merk[host] = (jetzt, adressen)
    if not adressen or not all(adresse_oeffentlich(a) for a in adressen):
        raise ZielGesperrt("Das Ziel ist nicht öffentlich erreichbar.")


def ziel_pruefen(url: str) -> None:
    """Wirft ZielGesperrt, wenn url kein erlaubtes Ziel ist."""
    try:
        teile = urlsplit(url or "")
        host = teile.hostname
    except ValueError:
        raise ZielGesperrt("Ungültige Adresse.") from None
    if teile.scheme not in ERLAUBT:
        raise ZielGesperrt("Nur http und https sind erlaubt.")
    if teile.username or teile.password:
        raise ZielGesperrt("Zugangsdaten in der Adresse sind nicht erlaubt.")
    host_pruefen(host or "")


def host_von(url: str) -> Optional[str]:
    try:
        h = urlsplit(url or "").hostname
    except ValueError:
        return None
    return h.lower().rstrip(".") if h else None


def gleicher_host(a: str, b: str) -> bool:
    """Gleicher Rechnername, 'www.' vorn zählt nicht als Unterschied."""
    ha, hb = host_von(a), host_von(b)
    if not ha or not hb:
        return False
    strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    return strip(ha) == strip(hb)


def adresse_formal_pruefen(url: str) -> str:
    """Für Eingaben: nur https, ein Rechnername, keine Zugangsdaten, keine Adresse im privaten Bereich."""
    try:
        t = urlsplit(url or "")
        host = t.hostname
    except ValueError:
        raise ValueError("Ungültige Adresse.") from None
    if t.scheme != "https" and not (private_erlaubt() and t.scheme == "http"):
        raise ValueError("Die Adresse muss mit https:// beginnen.")
    if not host:
        raise ValueError("Die Adresse enthält keinen Rechnernamen.")
    if t.username or t.password:
        raise ValueError("Zugangsdaten gehören nicht in die Adresse.")
    if not private_erlaubt():
        h = host.lower().rstrip(".")
        if h == "localhost" or h.endswith((".localhost", ".local", ".internal")):
            raise ValueError("Diese Adresse ist nicht öffentlich erreichbar.")
        try:
            ipaddress.ip_address(h)
        except ValueError:
            pass
        else:
            if not adresse_oeffentlich(h):
                raise ValueError("Diese Adresse ist nicht öffentlich erreichbar.")
    return url


_FREI = ("data:", "blob:", "about:")


def browser_sperre_setzen(kontext) -> None:
    """Jede Anfrage des Browsers (auch Weiterleitungen, Bilder, Skripte) prüfen."""
    def _weiter(route):
        u = route.request.url
        if u.startswith(_FREI):
            route.continue_()
            return
        try:
            ziel_pruefen(u)
        except ZielGesperrt:
            route.abort("blockedbyclient")
            return
        route.continue_()
    kontext.route("**/*", _weiter)
