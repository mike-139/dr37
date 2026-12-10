"""DR-37 - Shops: AGB-Bestaetigung, Intervall, Zugangsdaten nie im Klartext."""
import pytest
from fastapi.testclient import TestClient

import hilfe

ZUGANG = {"benutzer": "kunde@example.org", "passwort": "Geheim-4711-xyz"}


@pytest.fixture()
def c():
    import anmeldung_fuer_tests as a
    with a.client() as client:
        yield client


def _shop(**extra):
    daten = {"name": "Beispielshop", "basis_url": "https://store.example.org",
             "abrufart": "direkt", "zahlart": "paypal", "agb_bestaetigt": True,
             "zugang": ZUGANG}
    daten.update(extra)
    return daten


def test_shop_ohne_agb_422(c):
    assert c.post("/api/shops", json=_shop(agb_bestaetigt=False)).status_code == 422


def test_agb_zeitstempel_gesetzt(c):
    r = c.post("/api/shops", json=_shop())
    assert r.status_code == 200
    assert r.json()["agb_bestaetigt_am"].endswith(("+00:00", "Z"))


def test_agb_zeitpunkt_bleibt_beim_bearbeiten(c):
    import time
    x = c.post("/api/shops", json=_shop()).json()
    time.sleep(0.01)
    y = c.put(f"/api/shops/{x['id']}", json=_shop(name="Anders", intervall_s=600)).json()
    assert y["agb_bestaetigt_am"] == x["agb_bestaetigt_am"]
    z = c.put(f"/api/shops/{x['id']}", json=_shop(basis_url="https://anders.example.org")).json()
    assert z["agb_bestaetigt_am"] > x["agb_bestaetigt_am"]      # neue Adresse: neu bestaetigt


def test_intervall_standard_und_untergrenze(c):
    assert c.post("/api/shops", json=_shop()).json()["intervall_s"] == 300
    assert c.post("/api/shops", json=_shop(intervall_s=59)).status_code == 422
    assert c.post("/api/shops", json=_shop(intervall_s=60)).status_code == 200


def test_zugang_nie_in_antwort(c):
    sid = c.post("/api/shops", json=_shop()).json()["id"]
    for antwort in (c.get("/api/shops").text, c.get(f"/api/shops/{sid}").text,
                    c.put(f"/api/shops/{sid}", json=_shop(name="Neu")).text):
        assert "Geheim-4711" not in antwort
        assert "kunde@example.org" not in antwort
    assert c.get(f"/api/shops/{sid}").json()["zugang_hinterlegt"] is True


def test_zugang_verschluesselt_in_db(c):
    import models
    from sqlalchemy import text
    c.post("/api/shops", json=_shop())
    with models.sitzung() as s:
        werte = [r[0] for r in s.execute(text("SELECT zugang FROM shop"))]
    assert werte and all("Geheim-4711" not in (w or "") for w in werte)


def test_aendern_ohne_zugang_behaelt_zugang(c):
    sid = c.post("/api/shops", json=_shop()).json()["id"]
    ohne = _shop(name="Umbenannt")
    del ohne["zugang"]
    assert c.put(f"/api/shops/{sid}", json=ohne).status_code == 200
    assert c.get(f"/api/shops/{sid}").json()["zugang_hinterlegt"] is True


def test_ungueltige_werte_422(c):
    assert c.post("/api/shops", json=_shop(zahlart="bar")).status_code == 422
    assert c.post("/api/shops", json=_shop(abrufart="ftp")).status_code == 422
    assert c.post("/api/shops", json=_shop(basis_url="javascript:alert(1)")).status_code == 422


def test_loeschen(c):
    sid = c.post("/api/shops", json=_shop()).json()["id"]
    assert c.delete(f"/api/shops/{sid}").status_code == 200
    assert c.get(f"/api/shops/{sid}").status_code == 404


def test_ohne_anmeldung_401():
    import main
    with TestClient(main.app) as anonym:
        assert anonym.get("/api/shops").status_code == 401


def test_shopsystem_standard_automatisch(c):
    d = c.post("/api/shops", json=_shop()).json()
    assert d["system_wahl"] == "auto" and d["system"] is None
    assert d["sel_preis"] is None


def test_shopsystem_fest_keins_und_selektoren(c):
    sid = c.post("/api/shops", json=_shop()).json()["id"]
    d = c.put(f"/api/shops/{sid}", json=_shop(system_wahl="001")).json()
    assert d["system_wahl"] == "001" and d["system"] == "001" and d["system_fest"] is True
    d = c.put(f"/api/shops/{sid}", json=_shop(system_wahl="keins", sel_preis=".preis",
                                              sel_ausverkauft=".weg", sel_kaufknopf="button.kauf")).json()
    assert d["system_wahl"] == "keins" and d["system"] == "" and d["sel_preis"] == ".preis"
    d = c.put(f"/api/shops/{sid}", json=_shop(system_wahl="auto")).json()
    assert d["system_wahl"] == "auto" and d["system"] is None and d["system_fest"] is False
    assert c.put(f"/api/shops/{sid}", json=_shop(system_wahl="999")).status_code == 422


def test_systemliste(c):
    assert "001" in c.get("/api/systeme").json()


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
