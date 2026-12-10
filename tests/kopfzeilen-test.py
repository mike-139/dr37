"""DR-37 - Kopfzeilen und Oberflaeche ohne Inline-Styles."""
import re
from pathlib import Path

import hilfe  # noqa: F401
from fastapi.testclient import TestClient

FRONTEND = hilfe.WURZEL / "frontend"


def test_csp_ohne_unsafe_inline():
    import main
    with TestClient(main.app) as c:
        h = c.get("/").headers
    assert "unsafe-inline" not in h["content-security-policy"]
    assert "style-src 'self';" in h["content-security-policy"]
    assert h["permissions-policy"].startswith("accelerometer=()")
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert h["cross-origin-resource-policy"] == "same-origin"
    assert "strict-transport-security" not in h      # nur ueber HTTPS


def test_hsts_nur_ueber_https():
    import einstellungen
    import main
    import zugang
    einstellungen.schreiben(zugang.PROXY, ["10.9.9.9"])
    try:
        with TestClient(main.app, client=("10.9.9.9", 5000), base_url="https://testserver") as c:
            h = c.get("/api/status", headers={"X-Forwarded-Proto": "https"}).headers
        assert "max-age=" in h["strict-transport-security"]
    finally:
        einstellungen.schreiben(zugang.PROXY, [])


def test_keine_inline_styles_in_der_oberflaeche():
    html = (FRONTEND / "index.html").read_text()
    assert "<style" not in html and not re.search(r'\sstyle\s*=', html)
    assert 'href="app.css"' in html
    assert (FRONTEND / "app.css").is_file()
    for js in FRONTEND.glob("*.js"):
        t = js.read_text()
        assert not re.search(r'setAttribute\(\s*["\']style["\']', t), js.name
        assert "cssText" not in t, js.name
        assert "style=" not in t, js.name


def test_aus_klasse_statt_display_none():
    # Elemente, die per Klasse versteckt werden, muessen die Klasse im CSS haben
    css = (FRONTEND / "app.css").read_text()
    assert ".aus{display:none" in css.replace(" ", "")
    for js in ("app.js", "verlauf.js"):
        assert "style.display" not in (FRONTEND / js).read_text(), js


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
