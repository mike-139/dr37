"""DR-37 - Updates aus GitHub Releases, ohne echtes Netz."""
import json
import sys

import httpx
import pytest

import hilfe

sys.path.insert(0, str(hilfe.WURZEL))


def _rel(**kw):
    d = dict(tag_name="v1.2.0", draft=False, prerelease=False, assets=[
        {"name": "dr37_v1.2.0.zip", "browser_download_url": "https://github.com/x/z.zip"},
        {"name": "dr37_v1.2.0.zip.sig", "browser_download_url": "https://github.com/x/z.zip.sig"},
    ])
    d.update(kw)
    return json.dumps(d).encode()


@pytest.fixture()
def netz(monkeypatch):
    """Ersetzt den Transport; `antworten` ordnet URLs eine httpx.Response zu."""
    import github_update
    antworten = {}

    def handler(req: httpx.Request):
        r = antworten.get(str(req.url))
        if r is None:
            return httpx.Response(404)
        return r(req) if callable(r) else r

    monkeypatch.setattr(github_update, "_client",
                        lambda: httpx.Client(transport=httpx.MockTransport(handler),
                                             follow_redirects=False))
    return antworten


def test_release_auswerten():
    import github_update as g
    r = g.release_auswerten(_rel())
    assert r["version"] == "1.2.0"
    assert r["zip_url"].endswith("z.zip")
    assert r["sig_url"].endswith("z.zip.sig")
    assert r["zip_name"] == "dr37_v1.2.0.zip"


def test_entwurf_vorab_und_mehrdeutig_abgewiesen():
    import github_update as g
    for kaputt in (_rel(draft=True), _rel(prerelease=True), _rel(assets=[]), b"kein json",
                   _rel(assets=[{"name": "a.zip", "browser_download_url": "https://x/a.zip"},
                                {"name": "b.zip", "browser_download_url": "https://x/b.zip"},
                                {"name": "a.zip.sig", "browser_download_url": "https://x/a.sig"}])):
        with pytest.raises(g.GithubUpdateFehler):
            g.release_auswerten(kaputt)


def test_nur_https(netz):
    import github_update as g
    with pytest.raises(g.GithubUpdateFehler):
        g.holen("http://github.com/x/z.zip")
    # Auch eine Weiterleitung auf http wird nicht verfolgt.
    netz["https://github.com/x/z.zip"] = httpx.Response(
        302, headers={"location": "http://boese.example/z.zip"})
    with pytest.raises(g.GithubUpdateFehler, match="https"):
        g.holen("https://github.com/x/z.zip")


def test_weiterleitung_auf_https_wird_verfolgt(netz):
    import github_update as g
    netz["https://github.com/x/z.zip"] = httpx.Response(
        302, headers={"location": "https://objects.example/z.zip"})
    netz["https://objects.example/z.zip"] = httpx.Response(200, content=b"PK-daten")
    assert g.holen("https://github.com/x/z.zip") == b"PK-daten"


def test_groessengrenze(netz):
    import github_update as g
    import update_manager
    assert g.MAX_BYTES == update_manager.MAX_ZIP
    netz["https://github.com/x/gross.zip"] = httpx.Response(200, content=b"x" * 2000)
    with pytest.raises(g.GithubUpdateFehler):
        g.holen("https://github.com/x/gross.zip", max_bytes=1000)


def test_repository_fest_eingebaut(monkeypatch):
    import importlib
    import github_update as g
    monkeypatch.setenv("DR37_GITHUB_REPO", "boese/anderes")
    g = importlib.reload(g)
    assert g.GITHUB_REPO == "mike-139/dr37"
    assert g.API_LATEST == "https://api.github.com/repos/mike-139/dr37/releases/latest"


def test_privates_repo_kein_fehler(netz):
    """Solange das Repository privat ist, liefert die API 404: kein Update, kein Absturz."""
    import github_update as g
    assert g.neuestes_release() is None


def test_neuestes_release(netz):
    import github_update as g
    netz[g.API_LATEST] = httpx.Response(200, content=_rel())
    assert g.neuestes_release()["version"] == "1.2.0"


def test_api_pruefen_meldet_verfuegbar(netz, monkeypatch):
    import anmeldung_fuer_tests
    import github_update as g
    import update_manager
    monkeypatch.setattr(update_manager, "installierte_version", lambda: "1.0.0")
    netz[g.API_LATEST] = httpx.Response(200, content=_rel())
    with anmeldung_fuer_tests.client() as c:
        d = c.post("/api/update/github/pruefen").json()
        assert d["verfuegbar"] is True and d["version"] == "1.2.0"
        # Zwischengespeichert: ohne erneute Pruefung dieselbe Antwort, auch ohne Netz.
        netz.clear()
        assert c.get("/api/update/github").json()["verfuegbar"] is True


def test_api_privates_repo(netz, monkeypatch):
    import anmeldung_fuer_tests
    import update_manager
    monkeypatch.setattr(update_manager, "installierte_version", lambda: "1.0.0")
    with anmeldung_fuer_tests.client() as c:
        r = c.post("/api/update/github/pruefen")
        assert r.status_code == 200
        assert r.json()["verfuegbar"] is False


def test_api_holen_legt_geprueft_ab(netz, monkeypatch):
    """Die Bytes gehen durch dieselbe Pruefung wie ein Upload."""
    import anmeldung_fuer_tests
    import github_update as g
    import update_manager
    gesehen = {}

    def ablegen(daten, sig, name):
        gesehen.update(daten=daten, sig=sig, name=name)
        return {"state": "uploaded", "new_version": "1.2.0"}

    monkeypatch.setattr(update_manager, "pruefen_und_ablegen", ablegen)
    netz[g.API_LATEST] = httpx.Response(200, content=_rel())
    netz["https://github.com/x/z.zip"] = httpx.Response(200, content=b"PAKET")
    netz["https://github.com/x/z.zip.sig"] = httpx.Response(200, content=b"SIG\n")
    with anmeldung_fuer_tests.client() as c:
        r = c.post("/api/update/github/holen")
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "uploaded"
    assert gesehen == {"daten": b"PAKET", "sig": "SIG", "name": "dr37_v1.2.0.zip"}


def test_api_holen_fehler_400(netz, monkeypatch):
    import anmeldung_fuer_tests
    with anmeldung_fuer_tests.client() as c:
        assert c.post("/api/update/github/holen").status_code == 400


@pytest.fixture()
def zaehler(monkeypatch):
    import einstellungen
    import github_update as g
    import models
    import update_manager
    models.anlegen()
    einstellungen.schreiben(g.CACHE_SCHLUESSEL, None)
    einstellungen.schreiben(g.AUTO_SCHLUESSEL, None)
    monkeypatch.setattr(update_manager, "installierte_version", lambda: "1.0.0")
    aufrufe = []
    monkeypatch.setattr(g, "neuestes_release",
                        lambda: aufrufe.append(1) or {"version": "1.2.0"})
    return aufrufe


def test_taeglich_hoechstens_einmal_am_tag(zaehler):
    import einstellungen
    import github_update as g
    from datetime import timedelta
    from utctime import utcnow
    g.taeglich()
    g.taeglich()
    assert len(zaehler) == 1
    alt = einstellungen.lesen(g.CACHE_SCHLUESSEL)
    alt["zeit"] = (utcnow() - timedelta(hours=25)).isoformat()
    einstellungen.schreiben(g.CACHE_SCHLUESSEL, alt)
    g.taeglich()
    assert len(zaehler) == 2
    assert einstellungen.lesen(g.CACHE_SCHLUESSEL)["verfuegbar"] is True


def test_taeglich_abschaltbar(zaehler):
    import einstellungen
    import github_update as g
    einstellungen.schreiben(g.AUTO_SCHLUESSEL, False)
    g.taeglich()
    assert zaehler == []


def test_taeglich_laeuft_im_planertakt():
    import github_update as g
    import planer
    assert g.taeglich in planer.je_takt


def test_anzeige_fragt_github_nicht_selbst(zaehler):
    """Fuenf offene Browser sollen nicht fuenf Abrufe ausloesen."""
    import anmeldung_fuer_tests
    with anmeldung_fuer_tests.client() as c:
        d = c.get("/api/update/github").json()
    assert zaehler == [] and d["verfuegbar"] is False and d["auto"] is True


def test_api_auto_schalten(zaehler):
    import anmeldung_fuer_tests
    with anmeldung_fuer_tests.client() as c:
        assert c.put("/api/update/github/auto", json={"auto": False}).json()["auto"] is False
        assert c.get("/api/update/github").json()["auto"] is False


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
