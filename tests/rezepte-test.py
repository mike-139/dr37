"""DR-37 - Kauf-Rezepte: aufzeichnen, nichts Geheimes speichern, abspielen."""
import functools
import http.server
import json
import os
import threading
import time

import pytest

import hilfe

KASSE = hilfe.WURZEL / "tests" / "seiten" / "kasse"
ZUGANG = {"benutzer": "kunde@example.org", "passwort": "Geheim-4711-xyz"}


def _browser_da() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=os.environ.get("DR37_CHROMIUM") or None)
            b.close()
        return True
    except Exception:  # noqa: BLE001
        return False


if not os.environ.get("DR37_CHROMIUM") and os.path.exists("/usr/bin/google-chrome"):
    os.environ["DR37_CHROMIUM"] = "/usr/bin/google-chrome"
BROWSER = _browser_da()
mit_browser = pytest.mark.skipif(not BROWSER, reason="kein Chromium verfuegbar")


@pytest.fixture(scope="module")
def server():
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(KASSE))
    h.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture()
def c():
    import anmeldung_fuer_tests as a
    with a.client() as client:
        yield client
    import rezepte
    rezepte.aufnahme_beenden()


def _shop(c, basis):
    return c.post("/api/shops", json={"name": "Testshop", "basis_url": basis, "agb_bestaetigt": True,
                                      "zugang": ZUGANG}).json()["id"]


def _punkt(selektor, rahmen=None):
    """Mitte eines Elements in Bildkoordinaten der aktiven Seite."""
    import rezepte

    def mitte():
        seite = rezepte._aufnahme.seite()
        ziel = seite
        for r in rahmen or []:
            ziel = ziel.frame_locator(r)
        box = ziel.locator(selektor).first.bounding_box()
        return {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
    return rezepte._im_arbeiter(mitte)


def _warte_url(c, teil, sek=10):
    ende = time.time() + sek
    while time.time() < ende:
        if teil in c.get("/api/aufnahme").json()["url"]:
            return True
        time.sleep(0.2)
    return False


def test_schritte_pruefen_lehnt_geheimes_ab():
    import rezepte
    with pytest.raises(ValueError):
        rezepte.schritte_pruefen([{"aktion": "start"}, {"aktion": "eingabe", "selektor": "#a",
                                                         "wert": "x", "passwortfeld": True}])
    with pytest.raises(ValueError):
        rezepte.schritte_pruefen([{"aktion": "start"}, {"aktion": "tresor", "selektor": "#a",
                                                         "quelle": "shop", "feld": "pin"}])
    with pytest.raises(ValueError):
        rezepte.schritte_pruefen([{"aktion": "klick", "selektor": "#a"}])     # ohne Start
    assert rezepte.schritte_pruefen([{"aktion": "start"}, {"aktion": "kaufen", "selektor": "#k"}])
    assert rezepte.schritte_pruefen([{"aktion": "start"}, {"aktion": "warenkorb", "url": "https://s.example.org/wk"}])
    with pytest.raises(ValueError):          # kein Ende
        rezepte.schritte_pruefen([{"aktion": "start"}, {"aktion": "klick", "selektor": "#a"}])
    with pytest.raises(ValueError):          # Ende nicht am Schluss
        rezepte.schritte_pruefen([{"aktion": "start"}, {"aktion": "warenkorb", "url": "https://s.example.org/wk"},
                                  {"aktion": "klick", "selektor": "#a"}])
    assert rezepte.ziel([{"aktion": "start"}, {"aktion": "warenkorb", "url": "x"}]) == "warenkorb"
    assert rezepte.ziel([{"aktion": "start"}, {"aktion": "kaufen", "selektor": "#k"}]) == "kaufen"


def test_nur_shop_login_aus_dem_tresor(c):
    assert c.get("/api/einstellungen/paypal").status_code in (404, 405)
    assert c.post("/api/aufnahme/tresor", json={"quelle": "paypal", "feld": "passwort"}).status_code == 422
    import rezepte
    with pytest.raises(ValueError):
        rezepte.schritte_pruefen([{"aktion": "start"}, {"aktion": "tresor", "selektor": "#a",
                                                         "quelle": "paypal", "feld": "passwort"},
                                  {"aktion": "kaufen", "selektor": "#k"}])


def test_ohne_aufnahme_404(c):
    assert c.get("/api/aufnahme").status_code == 404
    assert c.post("/api/aufnahme/klick", json={"x": 1, "y": 1}).status_code == 404


@mit_browser
def test_aufzeichnen_testen_und_kaufen(c, server):
    sid = _shop(c, server)
    r = c.post(f"/api/shops/{sid}/aufnahme", json={"url": f"{server}/produkt.html"})
    assert r.status_code == 200, r.text
    assert c.get("/api/aufnahme/bild").headers["content-type"] == "image/jpeg"

    c.post("/api/aufnahme/klick", json=_punkt("button.annehmen"))
    c.post("/api/aufnahme/klick", json=_punkt("#inWarenkorb"))
    assert _warte_url(c, "warenkorb.html")
    c.post("/api/aufnahme/klick", json=_punkt("button"))                     # oeffnet Fenster
    assert _warte_url(c, "zahlung.html")
    assert c.get("/api/aufnahme").json()["fenster"] == 1
    c.post("/api/aufnahme/klick", json=_punkt("button", ["iframe[title='Zahldienst']"]))
    assert _warte_url(c, "kasse.html")                                       # Fenster zu, zurueck
    c.post("/api/aufnahme/klick", json=_punkt("input[name=email]"))
    assert c.post("/api/aufnahme/tippen", json={"text": "kunde@example.org"}).status_code == 200
    c.post("/api/aufnahme/klick", json=_punkt("input[name=passwort]"))
    r = c.post("/api/aufnahme/tippen", json={"text": "abc"})
    assert r.status_code == 409                                              # Passwortfeld
    assert c.post("/api/aufnahme/tresor", json={"quelle": "shop", "feld": "passwort"}).status_code == 200
    c.post("/api/aufnahme/klick", json={**_punkt("#bestellen"), "kaufknopf": True})
    time.sleep(1)
    assert "kasse.html" in c.get("/api/aufnahme").json()["url"]              # nicht gekauft

    stand = c.get("/api/aufnahme").json()
    aktionen = [s["aktion"] for s in stand["schritte"]]
    assert aktionen == ["start", "klick", "klick", "klick", "klick", "klick", "eingabe",
                        "klick", "tresor", "kaufen"]
    r = c.post("/api/aufnahme/speichern", json={"name": "Warenkorb"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]

    roh = json.dumps(c.get(f"/api/rezepte/{rid}").json())
    assert ZUGANG["passwort"] not in roh
    assert c.get("/api/aufnahme").status_code == 404                         # beendet

    # Testlauf bis vor den Kaufknopf
    assert c.post(f"/api/rezepte/{rid}/test", json={}).status_code == 200
    ende = time.time() + 90
    while time.time() < ende:
        lauf = c.get(f"/api/rezepte/{rid}/lauf").json()
        if lauf["status"] != "laeuft":
            break
        time.sleep(0.5)
    assert lauf["status"] == "ok", lauf
    assert len(lauf["bilder"]) == len(aktionen)
    assert "kasse.html" in lauf["url"]
    assert c.get(f"/api/rezepte/{rid}/lauf/bild/0").headers["content-type"] == "image/jpeg"
    assert c.get(f"/api/rezepte/{rid}").json()["test_ok"] is True

    # Echter Kauf nur ueber den Artikel, mit Bestaetigung
    import rezepte
    rezepte.KAUF_RUHE_S = 2
    aid = c.post("/api/artikel", json={"shop_id": sid, "url": f"{server}/produkt.html", "name": "Testartikel"}).json()["id"]
    assert c.post(f"/api/artikel/{aid}/kaufen", json={}).status_code == 422
    r = c.post(f"/api/artikel/{aid}/kaufen", json={"bestaetigt": True})
    assert r.status_code == 200, r.text
    ende = time.time() + 90
    while time.time() < ende:
        lauf = c.get(f"/api/rezepte/{rid}/lauf").json()
        if lauf["status"] != "laeuft":
            break
        time.sleep(0.5)
    assert lauf["status"] == "ok", lauf
    assert "danke.html" in lauf["url"] and lauf["endbild"]
    assert c.get(f"/api/artikel/{aid}").json()["gekauft"] == 1
    c.delete(f"/api/artikel/{aid}")


@mit_browser
def test_optionaler_schritt_darf_fehlen(c, server):
    import rezepte
    sid = _shop(c, server)
    schritte = [{"aktion": "start", "url": f"{server}/warenkorb.html"},
                {"aktion": "klick", "fenster": 0, "rahmen": [], "selektor": "button.annehmen",
                 "text": "Alle akzeptieren", "tag": "button", "optional": True},
                {"aktion": "kaufen", "fenster": 0, "rahmen": [], "selektor": "button.btn-primary",
                 "text": "Zur Kasse", "tag": "button"}]
    rid = rezepte.anlegen(sid, "Kurz", schritte)
    assert c.post(f"/api/rezepte/{rid}/test", json={}).status_code == 200
    ende = time.time() + 60
    while time.time() < ende:
        lauf = c.get(f"/api/rezepte/{rid}/lauf").json()
        if lauf["status"] != "laeuft":
            break
        time.sleep(0.3)
    assert lauf["status"] == "ok", lauf
    schritte[1]["optional"] = False
    assert c.put(f"/api/rezepte/{rid}", json={"name": "Kurz", "schritte": schritte}).status_code == 200
    c.post(f"/api/rezepte/{rid}/test", json={})
    ende = time.time() + 60
    while time.time() < ende:
        lauf = c.get(f"/api/rezepte/{rid}/lauf").json()
        if lauf["status"] != "laeuft":
            break
        time.sleep(0.3)
    assert lauf["status"] == "fehler" and lauf["schritt"] == 1


@mit_browser
def test_klick_ins_leere_wird_nicht_gemerkt(c, server):
    sid = _shop(c, server)
    c.post(f"/api/shops/{sid}/aufnahme", json={"url": f"{server}/produkt.html"})
    stand = c.post("/api/aufnahme/klick", json={"x": 900, "y": 400}).json()
    assert [x["aktion"] for x in stand["schritte"]] == ["start"]


@mit_browser
def test_warenkorb_rezept(c, server):
    sid = _shop(c, server)
    c.post(f"/api/shops/{sid}/aufnahme", json={"url": f"{server}/produkt.html"})
    c.post("/api/aufnahme/klick", json=_punkt("button.annehmen"))
    c.post("/api/aufnahme/klick", json=_punkt("#inWarenkorb"))
    assert _warte_url(c, "warenkorb.html")
    stand = c.post("/api/aufnahme/warenkorb").json()
    assert stand["schritte"][-1]["aktion"] == "warenkorb"
    assert "warenkorb.html" in stand["schritte"][-1]["url"]
    rid = c.post("/api/aufnahme/speichern", json={"name": "Nur Warenkorb"}).json()["id"]
    r = c.get(f"/api/shops/{sid}/rezepte").json()[-1]
    assert r["id"] == rid and r["ziel"] == "warenkorb"
    assert c.post(f"/api/rezepte/{rid}/kaufen", json={"bestaetigt": True}).status_code in (404, 405)
    c.post(f"/api/rezepte/{rid}/test", json={})
    ende = time.time() + 60
    while time.time() < ende:
        lauf = c.get(f"/api/rezepte/{rid}/lauf").json()
        if lauf["status"] != "laeuft":
            break
        time.sleep(0.3)
    assert lauf["status"] == "ok", lauf
    assert "warenkorb.html" in lauf["warenkorb_url"]


def test_lauf_ruft_fertig_auf(monkeypatch):
    """Nach dem Lauf bekommt der Aufrufer den Stand (fuer die Warenkorb-Meldung)."""
    import rezepte
    sid = None
    import anmeldung_fuer_tests as a
    with a.client() as c:
        sid = _shop(c, "https://shop.example.org")
    rid = rezepte.anlegen(sid, "W", [{"aktion": "start", "url": "https://shop.example.org/p"},
                                     {"aktion": "warenkorb", "url": "https://shop.example.org/wk"}])
    monkeypatch.setattr(rezepte, "_abspielen", lambda rid, shop_id, schritte, url, kaufen:
                        rezepte._lauf[rid].update(status="ok", warenkorb_url="https://shop.example.org/wk"))
    erhalten = []
    rezepte.lauf_starten(rid, kaufen=False, url="https://shop.example.org/p", fertig=erhalten.append)
    rezepte._im_arbeiter(lambda: None)      # warten, bis der Arbeiter fertig ist
    assert erhalten and erhalten[0]["status"] == "ok"


@mit_browser
def test_zufaellige_ids_werden_nicht_gemerkt(c, server):
    sid = _shop(c, server)
    c.post(f"/api/shops/{sid}/aufnahme", json={"url": f"{server}/kasse.html"})
    stand = c.post("/api/aufnahme/klick", json=_punkt("text=Anmelden")).json()
    sel = stand["schritte"][-1]["selektor"]
    assert "6b1a65" not in sel and "\\36" not in sel, sel
    assert stand["schritte"][-1]["text"] == "Anmelden"


@mit_browser
def test_ersatz_ueber_den_text_wenn_selektor_nicht_passt(c, server):
    import rezepte
    sid = _shop(c, server)
    schritte = [{"aktion": "start", "url": f"{server}/kasse.html"},
                {"aktion": "klick", "fenster": 0, "rahmen": [], "selektor": "#gibtsnicht > button",
                 "text": "Anmelden", "tag": "button"},
                {"aktion": "kaufen", "fenster": 0, "rahmen": [], "selektor": "#bestellen",
                 "text": "Zahlungspflichtig bestellen", "tag": "button"}]
    rid = rezepte.anlegen(sid, "Ersatz", schritte)
    c.post(f"/api/rezepte/{rid}/test", json={})
    ende = time.time() + 90
    while time.time() < ende:
        lauf = c.get(f"/api/rezepte/{rid}/lauf").json()
        if lauf["status"] != "laeuft":
            break
        time.sleep(0.3)
    assert lauf["status"] == "ok", lauf


def test_rezepte_je_shop_und_loeschen(c):
    import rezepte
    sid = _shop(c, "https://shop.example.org")
    rid = rezepte.anlegen(sid, "A", [{"aktion": "start", "url": "https://shop.example.org/p"},
                                     {"aktion": "kaufen", "selektor": "#k", "fenster": 0, "rahmen": []}])
    liste = c.get(f"/api/shops/{sid}/rezepte").json()
    assert [x["id"] for x in liste] == [rid] and liste[0]["schritte"] == 2
    assert c.delete(f"/api/rezepte/{rid}").status_code == 200
    assert c.get(f"/api/shops/{sid}/rezepte").json() == []


def test_testlauf_nur_mit_artikel_desselben_shops(c):
    import rezepte
    sid = _shop(c, "https://shop.example.org")
    fremd = _shop(c, "https://anderer.example.org")
    rid = rezepte.anlegen(sid, "A", [{"aktion": "start", "url": "https://shop.example.org/p"},
                                     {"aktion": "kaufen", "selektor": "#k", "fenster": 0, "rahmen": []}])
    aid = c.post("/api/artikel", json={"shop_id": fremd, "url": "https://anderer.example.org/p",
                                       "name": "Fremd"}).json()["id"]
    r = c.post(f"/api/rezepte/{rid}/test", json={"artikel_id": aid})
    assert r.status_code == 409, r.text
    assert c.post(f"/api/rezepte/{rid}/test", json={"artikel_id": 99999}).status_code == 404
    assert c.post("/api/rezepte/99999/test", json={}).status_code == 404
    assert rid not in rezepte._lauf


@mit_browser
def test_testlauf_mit_gewaehltem_artikel(c, server):
    import rezepte
    sid = _shop(c, server)
    schritte = [{"aktion": "start", "url": f"{server}/warenkorb.html"},
                {"aktion": "kaufen", "fenster": 0, "rahmen": [], "selektor": "button.btn-primary",
                 "text": "Zur Kasse", "tag": "button"}]
    rid = rezepte.anlegen(sid, "Kurz", schritte)
    aid = c.post("/api/artikel", json={"shop_id": sid, "url": f"{server}/warenkorb.html?artikel=7",
                                       "name": "Gewaehlt"}).json()["id"]
    assert c.post(f"/api/rezepte/{rid}/test", json={"artikel_id": aid}).status_code == 200
    ende = time.time() + 60
    while time.time() < ende:
        lauf = c.get(f"/api/rezepte/{rid}/lauf").json()
        if lauf["status"] != "laeuft":
            break
        time.sleep(0.3)
    assert lauf["status"] == "ok", lauf
    assert "artikel=7" in lauf["url"]
    assert c.get(f"/api/artikel/{aid}").json()["gekauft"] == 0      # Testlauf kauft nie


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
