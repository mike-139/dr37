"""DR-37 - MQTT-Discovery und Zustaende fuer Home Assistant."""
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

import hilfe


def _a(i=7, name="Dartboard Set"):
    return SimpleNamespace(id=i, name=name, url="https://s.example.org/p", gesundheit="ok")


def test_discovery_je_artikel():
    import mqtt
    nachrichten = dict(mqtt.discovery(_a()))
    preis = json.loads(nachrichten["homeassistant/sensor/dr37_7_preis/config"])
    verf = json.loads(nachrichten["homeassistant/binary_sensor/dr37_7_verfuegbar/config"])
    assert preis["unit_of_measurement"] == "EUR" and preis["device_class"] == "monetary"
    assert preis["unique_id"] == "dr37_7_preis" and verf["unique_id"] == "dr37_7_verfuegbar"
    assert preis["state_topic"] == verf["state_topic"] == "dr37/artikel/7/zustand"
    assert preis["device"]["identifiers"] == ["dr37_artikel_7"]
    assert preis["availability_topic"] == "dr37/status"


def test_entfernen_bei_loeschen():
    import mqtt
    nachrichten = mqtt.entfernen(7)
    assert {t for t, _ in nachrichten} >= {"homeassistant/sensor/dr37_7_preis/config",
                                          "homeassistant/binary_sensor/dr37_7_verfuegbar/config"}
    assert all(p == "" for _, p in nachrichten)


def test_zustand():
    import mqtt
    m = SimpleNamespace(preis=Decimal("220.99"), verfuegbar=False, vollstaendig=True,
                        zeit=None, signal_dict={"kaufknopf": False})
    topic, payload = mqtt.zustand(_a(), m)[0]
    d = json.loads(payload)
    assert topic == "dr37/artikel/7/zustand"
    assert d["preis"] == 220.99 and d["verfuegbar"] is False and d["gesundheit"] == "ok"


def test_ereignis_payload():
    import mqtt
    import regeln
    from utctime import utcnow
    t = regeln.Treffer(art="wieder_verfuegbar", artikel_id=7, name="Dartboard Set",
                       url="https://s.example.org/p", preis=Decimal("220.99"), verfuegbar=True,
                       zeit=utcnow())
    topic, payload = mqtt.ereignis(t)
    d = json.loads(payload)
    assert topic == "dr37/ereignis"
    assert d["art"] == "wieder_verfuegbar" and d["url"] == "https://s.example.org/p"
    assert d["preis"] == 220.99 and d["zeit"].endswith("+00:00")


def test_notaus_schalter_rueckmeldung():
    import main  # noqa: F401
    import models
    import mqtt
    models.anlegen()
    topic, payload = dict(mqtt.discovery_global())["homeassistant/switch/dr37_notaus/config"], None
    cfg = json.loads(topic)
    assert cfg["command_topic"] == "dr37/notaus/setzen" and cfg["state_topic"] == "dr37/notaus"
    assert mqtt.befehl("dr37/notaus/setzen", "ON") == [("dr37/notaus", "ON")]
    assert mqtt.notaus_aktiv() is True
    assert mqtt.befehl("dr37/notaus/setzen", "OFF") == [("dr37/notaus", "OFF")]
    assert mqtt.notaus_aktiv() is False
    assert mqtt.befehl("dr37/notaus/setzen", "unsinn") == []


def test_einstellungen_passwort_nie_in_antwort():
    import anmeldung_fuer_tests as a
    with a.client() as c:
        r = c.put("/api/einstellungen/mqtt", json={"host": "192.168.1.10", "port": 1883,
                                                  "benutzer": "dr37", "passwort": "mqtt-geheim-99"})
        assert r.status_code == 200
        antwort = c.get("/api/einstellungen/mqtt")
    assert "mqtt-geheim-99" not in antwort.text
    assert antwort.json()["host"] == "192.168.1.10" and antwort.json()["passwort_hinterlegt"] is True


def test_verdrahtung(monkeypatch):
    import abruf
    import anmeldung_fuer_tests as a
    import mqtt
    import planer
    gesendet = []
    monkeypatch.setattr(mqtt.verbindung, "senden", lambda n, retain=True: gesendet.extend(n))
    html = (hilfe.WURZEL / "tests" / "seiten" / "lieferbar.html").read_text()
    with a.client() as c:
        import models
        from sqlalchemy import text
        with models.sitzung() as s:
            s.execute(text("DELETE FROM artikel"))
            s.commit()
        sid = c.post("/api/shops", json={"name": "S", "basis_url": "https://s.example.org",
                                         "agb_bestaetigt": True}).json()["id"]
        aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                          "name": "A"}).json()["id"]
        assert f"homeassistant/sensor/dr37_{aid}_preis/config" in [t for t, _ in gesendet]
        planer.durchlauf_artikel(aid, holen=lambda u, art: abruf.Abrufergebnis(200, html, None))
        assert f"dr37/artikel/{aid}/zustand" in [t for t, _ in gesendet]
        assert "dr37/ereignis" in [t for t, _ in gesendet]
        c.delete(f"/api/artikel/{aid}")
        assert (f"homeassistant/sensor/dr37_{aid}_preis/config", "") in gesendet


def test_gesundheit_wird_auch_bei_fehlschlag_gemeldet(monkeypatch):
    """CAPTCHA- oder Fehlerseite: HA muss das sehen; Preis und Verfuegbarkeit bleiben die letzten bekannten."""
    import abruf
    import anmeldung_fuer_tests as a
    import mqtt
    import planer
    gesendet = []
    monkeypatch.setattr(mqtt.verbindung, "senden", lambda n, retain=True: gesendet.extend(n))
    seiten = hilfe.WURZEL / "tests" / "seiten"
    with a.client() as c:
        import models
        from sqlalchemy import text
        with models.sitzung() as s:
            s.execute(text("DELETE FROM artikel"))
            s.commit()
        sid = c.post("/api/shops", json={"name": "S", "basis_url": "https://s.example.org",
                                         "agb_bestaetigt": True}).json()["id"]
        aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://s.example.org/p",
                                          "name": "A"}).json()["id"]
        topic = f"dr37/artikel/{aid}/zustand"
        planer.durchlauf_artikel(aid, holen=lambda u, art: abruf.Abrufergebnis(
            200, (seiten / "lieferbar.html").read_text(), None))
        vorher = json.loads([p for t, p in gesendet if t == topic][-1])
        assert vorher["gesundheit"] == "ok"

        planer.durchlauf_artikel(aid, holen=lambda u, art: abruf.Abrufergebnis(
            200, (seiten / "leer.html").read_text(), None))
        d = json.loads([p for t, p in gesendet if t == topic][-1])
        assert d["gesundheit"] == "signal_fehlt"
        assert d["preis"] == vorher["preis"] and d["verfuegbar"] == vorher["verfuegbar"]
        assert d["stand"] and d["letzte_vollstaendige"] == vorher["stand"]

        planer.durchlauf_artikel(aid, holen=lambda u, art: abruf.Abrufergebnis(503, None, "HTTP 503"))
        d = json.loads([p for t, p in gesendet if t == topic][-1])
        assert d["gesundheit"] == "abruf_fehler"


def test_artikelgeraet_haengt_unter_dr37():
    """In HA: Geraet 'DR-37 <Shop> <Artikel>', verbunden ueber das Geraet 'DR-37'."""
    import mqtt
    preis = json.loads(dict(mqtt.discovery(_a(), "Beispielshop"))["homeassistant/sensor/dr37_7_preis/config"])
    assert preis["device"]["name"] == "DR-37 Beispielshop Dartboard Set"
    assert preis["device"]["via_device"] == "dr37"
    zentral = json.loads(dict(mqtt.discovery_global())["homeassistant/switch/dr37_notaus/config"])
    assert zentral["device"]["identifiers"] == ["dr37"]
    # Name, der schon mit DR-37 beginnt, wird nicht doppelt vorangestellt
    assert json.loads(dict(mqtt.discovery(_a(name="DR-37 Test"), "Beispielshop"))[
        "homeassistant/sensor/dr37_7_preis/config"])["device"]["name"] == "DR-37 Beispielshop Test"
    # ohne Shopname wie bisher
    assert json.loads(dict(mqtt.discovery(_a()))[
        "homeassistant/sensor/dr37_7_preis/config"])["device"]["name"] == "DR-37 Dartboard Set"


def test_geraetename_mit_shop_ueber_api():
    """Artikel anlegen und Shop umbenennen schicken die Discovery mit Shopname."""
    import anmeldung_fuer_tests
    import mqtt
    gesendet = []
    alt = mqtt.verbindung.senden
    mqtt.verbindung.senden = lambda n, retain=True: gesendet.extend(n)
    try:
        with anmeldung_fuer_tests.client() as c:
            d = {"name": "Erster", "basis_url": "https://e.example.org", "agb_bestaetigt": True}
            sid = c.post("/api/shops", json=d).json()["id"]
            aid = c.post("/api/artikel", json={"shop_id": sid, "url": "https://e.example.org/p",
                                               "name": "Pfanne"}).json()["id"]
            topic = f"homeassistant/sensor/dr37_{aid}_preis/config"
            assert json.loads([p for t, p in gesendet if t == topic][-1])["device"]["name"] == "DR-37 Erster Pfanne"
            c.put(f"/api/shops/{sid}", json={**d, "name": "Zweiter"})
            assert json.loads([p for t, p in gesendet if t == topic][-1])["device"]["name"] == "DR-37 Zweiter Pfanne"
            c.delete(f"/api/artikel/{aid}")
    finally:
        mqtt.verbindung.senden = alt




def _ca_pem() -> str:
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(ec.SECP256R1())
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test-CA")])
    jetzt = datetime.datetime.now(datetime.timezone.utc)
    z = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(jetzt)
         .not_valid_after(jetzt + datetime.timedelta(days=30))
         .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
         .sign(k, hashes.SHA256()))
    return z.public_bytes(serialization.Encoding.PEM).decode()


def test_tls_kontext_streng():
    import ssl
    import mqtt
    assert mqtt.tls_kontext({"tls": False}) is None
    k = mqtt.tls_kontext({"tls": True})
    assert k.verify_mode == ssl.CERT_REQUIRED and k.check_hostname is True
    assert k.minimum_version >= ssl.TLSVersion.TLSv1_2
    k2 = mqtt.tls_kontext({"tls": True, "ca_pem": _ca_pem()})
    assert k2.verify_mode == ssl.CERT_REQUIRED and k2.check_hostname is True


def test_tls_einstellungen_und_eigene_ca():
    import anmeldung_fuer_tests as a
    pem = _ca_pem()
    with a.client() as c:
        basis = {"host": "broker.example.org", "port": 8883, "benutzer": "", "tls": True}
        assert c.put("/api/einstellungen/mqtt", json={**basis, "ca_pem": "kein pem"}).status_code == 422
        assert c.put("/api/einstellungen/mqtt", json={**basis, "ca_pem": pem}).status_code == 200
        antwort = c.get("/api/einstellungen/mqtt")
        assert antwort.json()["tls"] is True and antwort.json()["ca_hinterlegt"] is True
        assert "BEGIN CERTIFICATE" not in antwort.text
        # ca_pem weggelassen: die hinterlegte CA bleibt
        assert c.put("/api/einstellungen/mqtt", json=basis).status_code == 200
        assert c.get("/api/einstellungen/mqtt").json()["ca_hinterlegt"] is True
        # leer: entfernt
        assert c.put("/api/einstellungen/mqtt", json={**basis, "ca_pem": ""}).status_code == 200
        assert c.get("/api/einstellungen/mqtt").json()["ca_hinterlegt"] is False
        assert c.put("/api/einstellungen/mqtt", json={"host": "", "port": 1883}).status_code == 200


def test_host_ohne_schema_und_pfad():
    import anmeldung_fuer_tests as a
    with a.client() as c:
        for falsch in ("https://ha.example.org/", "ha.example.org/pfad", "mqtt://x", "zwei woerter"):
            r = c.put("/api/einstellungen/mqtt", json={"host": falsch, "port": 1883})
            assert r.status_code == 422, falsch
        r = c.put("/api/einstellungen/mqtt", json={"host": "  ", "port": 1883})
        assert r.status_code == 200


def _freier_port():
    import socket
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


def test_diagnose_geschlossener_port():
    import mqtt
    meldung = mqtt.diagnose({"host": "127.0.0.1", "port": _freier_port()})
    assert "abgelehnt" in meldung


def test_diagnose_tls_gegen_klartext_server():
    import socket
    import threading
    import mqtt
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def antworten():
        k, _ = srv.accept()
        k.sendall(b"kein tls hier\r\n" * 20)
        k.close()
    t = threading.Thread(target=antworten, daemon=True)
    t.start()
    meldung = mqtt.diagnose({"host": "127.0.0.1", "port": port, "tls": True})
    srv.close()
    assert "TLS" in meldung or "Zertifikat" in meldung


def test_diagnose_name_nicht_aufloesbar(monkeypatch):
    import socket
    import mqtt

    def kaputt(*_a, **_k):
        raise socket.gaierror(-2, "unbekannt")
    monkeypatch.setattr(socket, "create_connection", kaputt)
    assert "nicht aufloesbar" in mqtt.diagnose({"host": "gibt-es-nicht.invalid", "port": 1883})


def test_verbunden_mit_fehlercode_abonniert_nicht():
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.reasoncodes import ReasonCode
    import mqtt
    v = mqtt.Verbindung()
    gesendet = []

    class Client:
        def subscribe(self, *a):
            gesendet.append(a)

        def publish(self, *a, **k):
            gesendet.append(a)
    v.client = Client()
    v._verbunden(v.client, None, None, ReasonCode(PacketTypes.CONNACK, identifier=135), None)
    assert gesendet == []
    assert v.stand["zustand"] == "fehler" and "lehnt ab" in v.stand["meldung"]


def test_stand_in_einstellungen():
    import anmeldung_fuer_tests as a
    import mqtt
    mqtt.verbindung._stand("fehler", "Verbindung abgelehnt - lauscht der Broker auf Port 1883?")
    with a.client() as c:
        st = c.get("/api/einstellungen/mqtt").json()["stand"]
        assert st["zustand"] == "fehler" and "abgelehnt" in st["meldung"]


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
