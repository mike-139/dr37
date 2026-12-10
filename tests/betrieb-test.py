"""DR-37 - Betrieb: erstes Konto, echte Absenderadresse hinter dem Proxy (Zugang: zugang-test.py)."""
import pytest
from fastapi.testclient import TestClient

import hilfe


def test_erstes_konto_nur_einmal():
    import konto
    import main  # noqa: F401
    import models
    models.anlegen()
    konto.zuruecksetzen()
    pw = konto.erstes_konto("admin")
    assert pw and len(pw) >= 16
    assert konto.erstes_konto("admin") is None


def test_drosselung_nach_echter_adresse_hinter_proxy(monkeypatch):
    import konto
    import main
    import models
    import zugang
    monkeypatch.setattr(zugang, "proxies", lambda: {"10.0.0.5"})
    models.anlegen()
    konto.zuruecksetzen()
    konto.anlegen("mike", "richtig-langes-passwort")
    konto.drossel_leeren()
    with TestClient(main.app, client=("10.0.0.5", 5000)) as c:
        for _ in range(5):
            c.post("/api/login", json={"benutzer": "mike", "passwort": "x"},
                   headers={"X-Forwarded-For": "203.0.113.7"})
        gesperrt = c.post("/api/login", json={"benutzer": "mike", "passwort": "x"},
                          headers={"X-Forwarded-For": "203.0.113.7"})
        anderer = c.post("/api/login", json={"benutzer": "mike", "passwort": "x"},
                         headers={"X-Forwarded-For": "198.51.100.1"})
    assert gesperrt.status_code == 429 and anderer.status_code == 401


def test_kopfzeile_von_fremden_wird_ignoriert(monkeypatch):
    import konto
    import zugang
    monkeypatch.setattr(zugang, "proxies", lambda: set())
    from types import SimpleNamespace
    anfrage = SimpleNamespace(client=SimpleNamespace(host="192.168.1.99"),
                              headers={"x-forwarded-for": "1.2.3.4"})
    assert konto._quelle(anfrage) == "192.168.1.99"


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
