"""
DR-37 - angemeldeter, fertig eingerichteter Test-Client fuer Reihen, die
geschuetzte Routen pruefen: Proxy eingetragen, HTTPS-Pflicht an, zweiter
Faktor eingerichtet. Der TestClient meldet sich als Rechner "testclient".
"""
from contextlib import contextmanager

from fastapi.testclient import TestClient

import hilfe  # noqa: F401

HTTPS = {"X-Forwarded-Proto": "https"}


@contextmanager
def client(eingerichtet: bool = True):
    import einstellungen
    import konto
    import main
    import models
    import totp
    import zugang
    models.anlegen()
    konto.zuruecksetzen()
    konto.anlegen("mike", "richtig-langes-passwort")
    konto.drossel_leeren()
    einstellungen.schreiben(zugang.PROXY, ["testclient"] if eingerichtet else [])
    einstellungen.schreiben(zugang.PFLICHT, eingerichtet)
    kw = {"base_url": "https://testserver", "headers": HTTPS} if eingerichtet else {}
    try:
        with TestClient(main.app, **kw) as c:
            r = c.post("/api/login", json={"benutzer": "mike", "passwort": "richtig-langes-passwort"})
            assert r.json()["schritt"] == "fertig", r.text
            if eingerichtet:
                d = c.post("/api/konto/totp/start").json()
                assert c.post("/api/konto/totp/bestaetigen",
                              json={"vorgang": d["vorgang"], "code": totp.code(d["geheimnis"])}
                              ).status_code == 200
            yield c
    finally:
        einstellungen.schreiben(zugang.PROXY, [])
        einstellungen.schreiben(zugang.PFLICHT, False)
