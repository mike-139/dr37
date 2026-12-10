"""DR-37 - Oberflaeche wird ausgeliefert, Skripte sind gueltig, Pflichtelemente vorhanden."""
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

import hilfe

FRONTEND = hilfe.WURZEL / "frontend"


@pytest.fixture()
def c():
    import main
    with TestClient(main.app) as client:
        yield client


def test_startseite_wird_ausgeliefert(c):
    r = c.get("/")
    assert r.status_code == 200 and "DR-37" in r.text
    for datei in ("app.js", "i18n.js", "fonts/archivo-600.woff2"):
        assert c.get("/" + datei).status_code == 200


def test_oberflaeche_wird_nach_update_neu_geladen(c):
    """Seite und Skripte immer beim Server nachfragen, sonst zeigt der Browser nach einem Update Altes."""
    for pfad in ("/", "/index.html", "/app.js", "/i18n.js", "/rezepte.js"):
        assert c.get(pfad).headers.get("cache-control") == "no-cache", pfad


def test_api_bleibt_api(c):
    assert c.get("/api/gibtsnicht").status_code == 404
    assert c.get("/api/ich").status_code == 401


def test_sicherheitskopfzeilen(c):
    r = c.get("/")
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert "frame-ancestors 'none'" in r.headers.get("content-security-policy", "")


@pytest.mark.skipif(shutil.which("node") is None, reason="node fehlt")
@pytest.mark.parametrize("datei", ["app.js", "i18n.js"])
def test_skript_syntax(datei):
    r = subprocess.run(["node", "--check", str(FRONTEND / datei)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_pflichtelemente():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    for kennung in ("loginDialog", "shopDialog", "shopAgb", "shopSpeichern", "artikelDialog",
                    "btnTheme", "einstSprache", "kanalListe", "mqttHost",
                    "uebersicht", "protokoll"):
        assert f'id="{kennung}"' in html, kennung


def test_agb_haekchen_sperrt_speichern():
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    # Speichern-Knopf folgt dem Haekchen; ohne Haekchen bleibt er gesperrt.
    assert "shopSpeichern\").disabled = !" in js.replace("'", '"')
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert 'id="shopSpeichern" disabled' in html


def test_nur_zeichen_aus_der_schrift():
    """Die Schriften sind auf Latein plus wenige Zeichen gekuerzt; alles andere faellt aus der Zeile."""
    erlaubt = set("→⚠–—„“”’…€·×") | {chr(c) for c in range(0x20, 0x250)}
    for datei in ("index.html", "app.js", "i18n.js"):
        text = (FRONTEND / datei).read_text(encoding="utf-8")
        fremd = {z for z in text if z not in erlaubt and z not in "\n\t"}
        assert not fremd, f"{datei}: {sorted(fremd)}"


def test_logo_wird_ausgeliefert(c):
    r = c.get("/logo.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_kaufprotokoll_ist_verdrahtet():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    assert 'id="kaeufeListe"' in html
    assert 'ladeKaeufe()' in js and '"/api/kaeufe"' in js


def test_testlauf_artikelwahl_ist_verdrahtet():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    js = (FRONTEND / "rezepte.js").read_text(encoding="utf-8")
    assert 'id="rezeptTestArtikel"' in html
    assert 'artikel_id: Number(artikelId)' in js


def test_logo_eingebunden():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert 'src="logo.png"' in html
    assert (FRONTEND / "logo.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
