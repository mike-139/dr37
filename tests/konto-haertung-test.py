"""DR-37 - Konto: dauerhafte Drosselung, Sitzungsablauf, Rehash, Protokoll, Mindestlaenge."""
import logging
from datetime import timedelta

import pytest

import hilfe  # noqa: F401
import konto
import models
from utctime import utcnow

PW = "richtig-langes-passwort"


@pytest.fixture()
def c():
    import anmeldung_fuer_tests as a
    with a.client(eingerichtet=False) as client:
        yield client


def _login(c, pw=PW, benutzer="mike"):
    return c.post("/api/login", json={"benutzer": benutzer, "passwort": pw})


def test_mindestlaenge():
    models.anlegen()
    with pytest.raises(ValueError):
        konto.anlegen("x", "kurz-11-zei")
    konto.anlegen("mike", PW)


def test_drosselung_steht_in_der_datenbank(c):
    konto.drossel_leeren()
    for _ in range(konto.MAX_FEHL):
        assert _login(c, "falsch").status_code == 401
    assert _login(c).status_code == 429
    # Neustart: nichts im Speicher, die Datenbank sperrt weiter.
    with models.sitzung() as s:
        from sqlalchemy import func, select
        assert s.scalar(select(func.count()).select_from(konto.Anmeldefehler)) >= konto.MAX_FEHL
    assert _login(c).status_code == 429
    konto.drossel_leeren()
    assert _login(c).status_code == 200


def test_kontoweite_grenze(c, monkeypatch):
    konto.drossel_leeren()
    quellen = iter(f"198.51.100.{i}" for i in range(1, 200))
    monkeypatch.setattr(konto, "_quelle", lambda r: next(quellen))
    for _ in range(konto.MAX_FEHL_KONTO):
        assert _login(c, "falsch").status_code == 401
    assert _login(c).status_code == 429          # neue Adresse, aber kontoweit gesperrt
    konto.drossel_leeren()


def test_alte_fehlversuche_verfallen(c):
    konto.drossel_leeren()
    alt = utcnow() - konto.FENSTER - timedelta(seconds=5)
    with models.sitzung() as s:
        for _ in range(konto.MAX_FEHL):
            s.add(konto.Anmeldefehler(zeit=alt, quelle="testclient"))
        s.commit()
    assert _login(c).status_code == 200


def test_leerlauf_beendet_sitzung(c):
    assert c.get("/api/ich").status_code == 200
    with models.sitzung() as s:
        for z in s.query(konto.Sitzung).all():
            z.zuletzt = utcnow() - konto.LEERLAUF - timedelta(minutes=1)
        s.commit()
    assert c.get("/api/ich").status_code == 401
    with models.sitzung() as s:
        assert s.query(konto.Sitzung).count() == 0


def test_aktivitaet_haelt_sitzung_offen(c):
    with models.sitzung() as s:
        for z in s.query(konto.Sitzung).all():
            z.zuletzt = utcnow() - konto.LEERLAUF + timedelta(minutes=5)
        s.commit()
    assert c.get("/api/ich").status_code == 200
    with models.sitzung() as s:
        assert all(utcnow() - z.zuletzt < timedelta(minutes=1) for z in s.query(konto.Sitzung).all())


def test_abgelaufene_sitzungen_werden_beim_login_geloescht(c):
    with models.sitzung() as s:
        s.add(konto.Sitzung(token_hash="a" * 64, ablauf=utcnow() - timedelta(hours=1)))
        s.commit()
    assert _login(c).status_code == 200
    with models.sitzung() as s:
        assert s.get(konto.Sitzung, "a" * 64) is None


def test_cookie_mit_host_praefix_bei_https():
    import anmeldung_fuer_tests as a
    with a.client() as c:
        assert konto.COOKIE_HTTPS in c.cookies.keys()
        assert konto.COOKIE not in c.cookies.keys()


def test_cookie_ohne_https_ohne_praefix(c):
    assert konto.COOKIE in c.cookies.keys()


def test_alter_hash_wird_beim_login_erneuert(c):
    import hashlib
    salt = b"s" * 16
    dk = hashlib.scrypt(PW.encode(), salt=salt, n=2 ** 10, r=8, p=5, dklen=32,
                        maxmem=konto.SCRYPT_MAXMEM)
    alt = f"scrypt$1024$8$5${salt.hex()}${dk.hex()}"
    with models.sitzung() as s:
        s.query(konto.Konto).first().passwort = alt
        s.commit()
    assert konto.hash_veraltet(alt)
    assert _login(c).status_code == 200
    with models.sitzung() as s:
        neu = s.query(konto.Konto).first().passwort
    assert neu != alt and not konto.hash_veraltet(neu)
    assert konto.passwort_passt(PW, neu)


def test_produktive_scrypt_werte(monkeypatch):
    # Die Reihen setzen kleine Werte; die Voreinstellung im Code muss die starken sein.
    import importlib.util
    spec = importlib.util.spec_from_file_location("konto_frisch", konto.__file__)
    src = open(konto.__file__).read()
    assert "SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 17, 8, 1" in src


def test_protokoll_ohne_geheimnisse(c, caplog):
    konto.sicherheit.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="dr37.sicherheit"):
            konto.drossel_leeren()
            _login(c, "geheimes-falsches-passwort")
            _login(c)
            c.post("/api/logout")
    finally:
        konto.sicherheit.propagate = False
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "fehlgeschlagen" in text and "erfolgreich" in text and "Abmeldung" in text
    assert "geheimes-falsches-passwort" not in text and PW not in text


def test_protokoll_entfernt_steuerzeichen(caplog):
    konto.sicherheit.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="dr37.sicherheit"):
            konto.protokoll("Test", "1.2.3.4\nSICHERHEIT Anmeldung erfolgreich")
    finally:
        konto.sicherheit.propagate = False
    assert "\n" not in caplog.records[0].getMessage()


def test_totp_aenderung_beendet_andere_sitzungen():
    import anmeldung_fuer_tests as a
    from fastapi.testclient import TestClient
    import main
    with a.client(eingerichtet=False) as c1:
        import einstellungen
        import zugang
        einstellungen.schreiben(zugang.PROXY, ["testclient"])
        kw = {"base_url": "https://testserver", "headers": a.HTTPS}
        with TestClient(main.app, **kw) as c2:
            assert c2.post("/api/login", json={"benutzer": "mike", "passwort": PW}).status_code == 200
            assert c2.get("/api/ich").status_code == 200
            import totp
            d = c1.post("/api/konto/totp/start").json()
            r = c1.post("/api/konto/totp/bestaetigen",
                        json={"vorgang": d["vorgang"], "code": totp.code(d["geheimnis"])})
            assert r.status_code == 200, r.text
            assert c1.get("/api/ich").status_code == 200       # eigene Sitzung bleibt
            assert c2.get("/api/ich").status_code == 401       # fremde ist beendet
        einstellungen.schreiben(zugang.PROXY, [])


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
