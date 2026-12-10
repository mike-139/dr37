"""DR-37 - Benachrichtigung ueber Apprise-Kanaele."""
from decimal import Decimal

import pytest

import hilfe

KANAELE = [{"name": "Pushover", "url": "pover://userkey123@apptoken456"},
           {"name": "ntfy", "url": "ntfys://ntfy.example.org/dr37-geheim"}]


@pytest.fixture(autouse=True)
def tabellen():
    import main  # noqa: F401  registriert alle Tabellen
    import models
    models.anlegen()


def _treffer(art="wieder_verfuegbar"):
    import regeln
    from utctime import utcnow
    return regeln.Treffer(art=art, artikel_id=1, name="Dartboard Set",
                          url="https://store.example.org/p/dart", preis=Decimal("220.99"),
                          verfuegbar=True, zeit=utcnow())


@pytest.fixture()
def gesendet(monkeypatch):
    import melden
    liste = []
    monkeypatch.setattr(melden, "_senden_an",
                        lambda url, titel, text: liste.append((url, titel, text)) or True)
    melden.kanaele_speichern(KANAELE)
    return liste


def test_text_mit_link_und_preis(gesendet):
    import melden
    melden.senden(_treffer(), "de")
    url, titel, text = gesendet[0]
    assert "Dartboard Set" in titel and "verfügbar" in titel
    assert "https://store.example.org/p/dart" in text and "220,99 €" in text
    gesendet.clear()
    melden.senden(_treffer(), "en")
    assert "available" in gesendet[0][1] and "€220.99" in gesendet[0][2]


def test_jeder_kanal_bekommt_die_meldung(gesendet):
    import melden
    ergebnis = melden.senden(_treffer(), "de")
    assert ergebnis == {"Pushover": True, "ntfy": True}
    assert {g[0] for g in gesendet} == {k["url"] for k in KANAELE}


def test_kanal_ausfall_stoppt_nichts(monkeypatch):
    import melden
    melden.kanaele_speichern(KANAELE)
    gesehen = []

    def senden(url, titel, text):
        gesehen.append(url)
        if url.startswith("pover"):
            raise RuntimeError("Dienst nicht erreichbar")
        return True
    monkeypatch.setattr(melden, "_senden_an", senden)
    assert melden.senden(_treffer(), "de") == {"Pushover": False, "ntfy": True}
    assert len(gesehen) == 2


def test_kanal_urls_verschluesselt_gespeichert():
    import melden
    import models
    from sqlalchemy import text
    melden.kanaele_speichern(KANAELE)
    with models.sitzung() as s:
        roh = s.execute(text("SELECT wert FROM einstellung WHERE schluessel='kanaele'")).scalar()
    assert "userkey123" not in roh and "dr37-geheim" not in roh


NEUE = [{"name": "Pushover", "art": "pushover",
         "felder": {"benutzer": "userkey123", "token": "apptoken456"}},
        {"name": "ntfy", "art": "ntfy", "felder": {"server": "ntfy.example.org", "thema": "dr37-geheim"}}]


def test_adressen_bauen_und_apprise_versteht_sie():
    import apprise
    import melden
    faelle = {
        ("pushover", (("benutzer", "u" * 30), ("token", "a" * 30))): "pover://" + "u" * 30 + "@" + "a" * 30,
        ("pushover", (("benutzer", "u" * 30), ("token", "a" * 30), ("geraet", "iphone"))):
            "pover://" + "u" * 30 + "@" + "a" * 30 + "/iphone",
        ("ntfy", (("thema", "mein-thema"),)): "ntfys://ntfy.sh/mein-thema",
        ("ntfy", (("server", "https://ntfy.example.org/"), ("thema", "t"), ("token", "tk_1"))):
            "ntfys://ntfy.example.org/t?token=tk_1",
        ("telegram", (("bot_token", "123456789:ABCdefGHIjklMNOpqrSTUvwxYZ012345678"), ("chat_id", "-100123"))):
            "tgram://123456789:ABCdefGHIjklMNOpqrSTUvwxYZ012345678/-100123",
        ("email", (("server", "smtp.example.org"), ("port", "587"), ("benutzer", "ich@example.org"),
                   ("passwort", "p@ss:wort"), ("empfaenger", "du@example.org"))):
            "mailtos://ich%40example.org:p%40ss%3Awort@smtp.example.org:587?to=du%40example.org",
        ("adresse", (("adresse", "json://localhost"),)): "json://localhost",
    }
    for (art, felder), erwartet in faelle.items():
        url = melden.adresse_bauen(art, dict(felder))
        assert url == erwartet, (art, url)
        assert apprise.Apprise().add(url), url


def test_email_port_465_ssl():
    import melden
    url = melden.adresse_bauen("email", {"server": "s.example.org", "port": "465", "benutzer": "a",
                                         "passwort": "b", "empfaenger": "c@example.org",
                                         "absender": "d@example.org"})
    assert "mode=ssl" in url and "from=d%40example.org" in url


def test_pflichtfelder_fehlen_422():
    import anmeldung_fuer_tests as a
    with a.client() as c:
        r = c.put("/api/einstellungen/kanaele",
                  json=[{"name": "P", "art": "pushover", "felder": {"benutzer": "x"}}])
        assert r.status_code == 422 and "token" in r.text
        assert c.put("/api/einstellungen/kanaele",
                     json=[{"name": "P", "art": "unbekannt", "felder": {}}]).status_code == 422


def test_kanal_geheimnisse_nie_in_antwort():
    import anmeldung_fuer_tests as a
    with a.client() as c:
        assert c.put("/api/einstellungen/kanaele", json=NEUE).status_code == 200
        antwort = c.get("/api/einstellungen/kanaele")
    assert antwort.status_code == 200
    assert "userkey123" not in antwort.text and "apptoken456" not in antwort.text
    k = antwort.json()
    assert [x["name"] for x in k] == ["Pushover", "ntfy"]
    assert k[0]["art"] == "pushover" and sorted(k[0]["gesetzt"]) == ["benutzer", "token"]
    assert k[1]["felder"] == {"server": "ntfy.example.org", "thema": "dr37-geheim"}   # nicht geheim


def test_bearbeiten_ohne_geheimnis_behaelt_es():
    import anmeldung_fuer_tests as a
    import melden
    with a.client() as c:
        c.put("/api/einstellungen/kanaele", json=NEUE)
        kid = c.get("/api/einstellungen/kanaele").json()[0]["id"]
        r = c.put("/api/einstellungen/kanaele", json=[
            {"id": kid, "name": "Handy", "art": "pushover", "felder": {"benutzer": "", "token": "", "geraet": "iphone"}}])
        assert r.status_code == 200
    assert melden.kanaele()[0]["url"] == "pover://userkey123@apptoken456/iphone"


def test_alte_adressen_werden_uebernommen():
    import anmeldung_fuer_tests as a
    import melden
    melden.kanaele_speichern(KANAELE)
    with a.client() as c:
        k = c.get("/api/einstellungen/kanaele").json()
    assert k[0]["art"] == "adresse" and k[0]["gesetzt"] == ["adresse"]
    assert melden.kanaele()[0]["url"] == KANAELE[0]["url"]


def test_testnachricht(gesendet):
    import anmeldung_fuer_tests as a
    with a.client() as c:
        c.put("/api/einstellungen/kanaele", json=NEUE)
        r = c.post("/api/einstellungen/kanaele/test")
    assert r.status_code == 200
    assert {n: v["ok"] for n, v in r.json().items()} == {"Pushover": True, "ntfy": True}


def test_testnachricht_nennt_grund_ohne_geheimnis(monkeypatch):
    import anmeldung_fuer_tests as a
    import melden
    def kaputt(url, titel, text):
        raise melden.Zustellfehler("Pushover lehnt ab: token apptoken456 ungültig (400)")
    monkeypatch.setattr(melden, "_senden_an", kaputt)
    with a.client() as c:
        c.put("/api/einstellungen/kanaele", json=NEUE[:1])
        r = c.post("/api/einstellungen/kanaele/test").json()
    assert r["Pushover"]["ok"] is False
    assert "400" in r["Pushover"]["grund"] and "apptoken456" not in r["Pushover"]["grund"]


def test_kanalarten():
    import anmeldung_fuer_tests as a
    with a.client() as c:
        arten = c.get("/api/einstellungen/kanalarten").json()
    assert [x["art"] for x in arten] == ["pushover", "ntfy", "telegram", "email", "adresse"]
    p = arten[0]["felder"]
    assert [f["name"] for f in p] == ["benutzer", "token", "geraet"]
    assert p[0]["geheim"] and p[0]["pflicht"] and not p[2]["pflicht"]


def test_jede_kanalart_hat_beschriftungen():
    import re
    import melden
    roh = (hilfe.WURZEL / "frontend" / "i18n.js").read_text(encoding="utf-8")
    de, en = roh.split("\n  en:", 1) if "\n  en:" in roh else roh.split("en: {", 1)
    for teil in (de, en):
        schluessel = set(re.findall(r'"([a-z_.]+)":', teil))
        for art, felder in melden.ARTEN.items():
            assert f"kanal.art.{art}" in schluessel, art
            assert f"kanal.hilfe.{art}" in schluessel, art
            for n, *_ in felder:
                assert f"kanal.feld.{art}.{n}" in schluessel, (art, n)


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
