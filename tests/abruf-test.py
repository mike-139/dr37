"""DR-37 - Seiten holen: direkt per HTTP oder ueber den Browser."""
import httpx

import hilfe


def test_direkt_ok(monkeypatch):
    import abruf
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text="<html>ok</html>"))
    monkeypatch.setattr(abruf, "_transport", transport)
    e = abruf.holen("https://shop.example.org/p", "direkt")
    assert e.status == 200 and e.html == "<html>ok</html>" and e.fehler is None


def test_direkt_fehlerstatus(monkeypatch):
    import abruf
    monkeypatch.setattr(abruf, "_transport", httpx.MockTransport(lambda r: httpx.Response(503, text="weg")))
    e = abruf.holen("https://shop.example.org/p", "direkt")
    assert e.html is None and "503" in e.fehler


def test_direkt_netzfehler(monkeypatch):
    import abruf

    def kaputt(req):
        raise httpx.ConnectError("keine Verbindung")
    monkeypatch.setattr(abruf, "_transport", httpx.MockTransport(kaputt))
    e = abruf.holen("https://shop.example.org/p", "direkt")
    assert e.html is None and e.fehler


def test_browser_nur_bei_abrufart_browser(monkeypatch):
    import abruf
    aufrufe = []
    monkeypatch.setattr(abruf, "_direkt", lambda url: aufrufe.append("direkt") or abruf.Abrufergebnis(200, "x", None))
    monkeypatch.setattr(abruf, "_browser", lambda url: aufrufe.append("browser") or abruf.Abrufergebnis(200, "x", None))
    abruf.holen("https://a.example.org", "direkt")
    abruf.holen("https://a.example.org", "browser")
    assert aufrufe == ["direkt", "browser"]


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
