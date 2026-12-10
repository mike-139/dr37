"""DR-37 - Netzschutz: keine Abrufe ins LAN, Artikel gehoeren zum Shop-Host."""
import socket

import pytest

import hilfe  # noqa: F401
import netzschutz


@pytest.fixture(autouse=True)
def streng(monkeypatch):
    monkeypatch.setenv("DR37_ERLAUBE_PRIVATE_ZIELE", "0")
    netzschutz._merk.clear()
    yield
    netzschutz._merk.clear()


def _dns(monkeypatch, adressen):
    def f(host, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (x, 0)) for x in adressen]
    monkeypatch.setattr(socket, "getaddrinfo", f)


@pytest.mark.parametrize("ziel", [
    "http://127.0.0.1/", "http://localhost/", "http://10.0.0.5/x", "http://192.168.1.1/",
    "http://172.16.0.1/", "http://169.254.169.254/", "http://[::1]/", "http://100.64.0.1/",
    "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/", "http://nas.local/", "file:///etc/passwd",
    "ftp://example.org/", "https://user:pw@example.org/",
])
def test_gesperrte_ziele(ziel):
    with pytest.raises(netzschutz.ZielGesperrt):
        netzschutz.ziel_pruefen(ziel)


def test_name_der_ins_lan_zeigt_ist_gesperrt(monkeypatch):
    _dns(monkeypatch, ["192.168.1.10"])
    with pytest.raises(netzschutz.ZielGesperrt):
        netzschutz.ziel_pruefen("https://shop.example.org/")


def test_gemischte_antwort_ist_gesperrt(monkeypatch):
    _dns(monkeypatch, ["93.184.216.34", "10.0.0.1"])
    with pytest.raises(netzschutz.ZielGesperrt):
        netzschutz.ziel_pruefen("https://shop.example.org/")


def test_oeffentliches_ziel_ok(monkeypatch):
    _dns(monkeypatch, ["93.184.216.34"])
    netzschutz.ziel_pruefen("https://shop.example.org/a")


def test_ausnahme_per_umgebung(monkeypatch):
    monkeypatch.setenv("DR37_ERLAUBE_PRIVATE_ZIELE", "1")
    netzschutz.ziel_pruefen("http://127.0.0.1:8000/")


def test_abruf_blockt_auch_weiterleitung(monkeypatch):
    import httpx
    import abruf
    _dns(monkeypatch, ["93.184.216.34"])

    def antwort(req):
        if req.url.host == "shop.example.org":
            return httpx.Response(302, headers={"location": "http://192.168.1.1/admin"})
        return httpx.Response(200, text="geheim")
    monkeypatch.setattr(abruf, "_transport", httpx.MockTransport(antwort))
    r = abruf.holen("https://shop.example.org/", "direkt")
    assert r.html is None and "Gesperrt" in (r.fehler or "")


def test_abruf_blockt_direktes_lanziel():
    import abruf
    r = abruf.holen("http://192.168.1.1/", "direkt")
    assert r.status == 0 and "Gesperrt" in r.fehler


def test_formale_pruefung():
    for gut in ("https://shop.example.org/x",):
        assert netzschutz.adresse_formal_pruefen(gut) == gut
    for schlecht in ("http://shop.example.org/", "https://localhost/", "https://10.1.1.1/",
                     "https://u:p@shop.example.org/", "ftp://x.org/", "https:///x"):
        with pytest.raises(ValueError):
            netzschutz.adresse_formal_pruefen(schlecht)


def test_gleicher_host():
    assert netzschutz.gleicher_host("https://www.shop.example.org/a", "https://shop.example.org")
    assert not netzschutz.gleicher_host("https://evil.example.net/", "https://shop.example.org")
    assert not netzschutz.gleicher_host("https://shop.example.org.evil.net/", "https://shop.example.org")


@pytest.fixture()
def c():
    import anmeldung_fuer_tests as a
    with a.client() as client:
        yield client


def _shop(c):
    r = c.post("/api/shops", json={"name": "S", "basis_url": "https://store.example.org",
                                   "abrufart": "direkt", "zahlart": "paypal",
                                   "agb_bestaetigt": True})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_shop_mit_http_oder_lanadresse_abgelehnt(c):
    for u in ("http://store.example.org", "https://192.168.1.5", "https://localhost"):
        r = c.post("/api/shops", json={"name": "S", "basis_url": u, "abrufart": "direkt",
                                       "zahlart": "paypal", "agb_bestaetigt": True})
        assert r.status_code == 422, u


def test_artikel_muss_zum_shop_passen(c):
    sid = _shop(c)
    ok = c.post("/api/artikel", json={"shop_id": sid, "url": "https://store.example.org/p/1",
                                      "name": "A"})
    assert ok.status_code == 200, ok.text
    fremd = c.post("/api/artikel", json={"shop_id": sid, "url": "https://evil.example.net/p/1",
                                         "name": "B"})
    assert fremd.status_code == 422
    aendern = c.put(f"/api/artikel/{ok.json()['id']}",
                    json={"shop_id": sid, "url": "https://evil.example.net/p/1", "name": "A"})
    assert aendern.status_code == 422


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
