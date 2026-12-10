"""DR-37 - Update: Pruefung und Ablage im Backend, Einspielen durch den Watcher."""
import importlib.util
import io
import itertools
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import hilfe

sys.path.insert(0, str(hilfe.WURZEL))
import build_release  # noqa: E402

_zaehler = itertools.count()


# ---------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------
@pytest.fixture()
def paar(tmp_path, monkeypatch):
    import release_sig
    privat = tmp_path / "release.key"
    pub = tmp_path / "release_key.pub"
    hilfe.testschluessel(privat, pub)
    monkeypatch.setattr(release_sig, "PUB_DATEI", pub)
    return privat, pub


def _pub_von(privat) -> str:
    """Oeffentlicher Teil zu einem Test-PEM, im Format von release_key.pub."""
    import base64
    from cryptography.hazmat.primitives import serialization
    k = serialization.load_pem_private_key(Path(privat).read_bytes(), password=None)
    roh = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.urlsafe_b64encode(roh).decode().rstrip("=") + "\n"


def _paket(tmp_path, privat, version):
    """
    Wie ein echtes Release: es traegt den oeffentlichen Teil des Schluessels,
    mit dem es signiert ist (im Repo liegt der echte; hier der Testschluessel).
    """
    ziel = tmp_path / f"aus{next(_zaehler)}"
    zipdatei, _ = build_release.bauen(ziel, None, version=version)
    return _umpacken(zipdatei.read_bytes(), privat, {"backend/release_key.pub": _pub_von(privat)})


def _umpacken(daten: bytes, privat, zusatz: dict, weg: tuple = ()) -> tuple[bytes, str]:
    """Paket aendern (Dateien ersetzen oder entfernen) und neu signieren."""
    aus = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(daten)) as alt, \
            zipfile.ZipFile(aus, "w", zipfile.ZIP_DEFLATED) as neu:
        for info in alt.infolist():
            if info.filename not in zusatz and info.filename not in weg:
                neu.writestr(info, alt.read(info))
        for name, inhalt in zusatz.items():
            neu.writestr(name, inhalt)
    roh = aus.getvalue()
    return roh, build_release.signieren(roh, privat)


# ---------------------------------------------------------------------
# Backend: pruefen und ablegen
# ---------------------------------------------------------------------
@pytest.fixture()
def manager(tmp_path, paar, monkeypatch):
    import update_manager
    # Installierter Stand mit dem Testschluessel als ausgeliefertem release_key.pub
    code = tmp_path / "code"
    (code / "backend").mkdir(parents=True)
    import shutil as _sh
    _sh.copy2(paar[1], code / "backend/release_key.pub")
    monkeypatch.setattr(update_manager, "CODE", code)
    monkeypatch.setenv("DR37_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("DR37_BASE", str(tmp_path / "base"))
    monkeypatch.setattr(update_manager, "installierte_version", lambda: "1.0.0")
    return update_manager


def test_gueltiges_paket_wird_abgelegt(tmp_path, paar, manager):
    daten, sig = _paket(tmp_path, paar[0], "1.1.0")
    st = manager.pruefen_und_ablegen(daten, sig, "dr37_v1.1.0.zip")
    assert st["state"] == "uploaded"
    assert st["new_version"] == "1.1.0"
    assert (tmp_path / "data/update/incoming.zip").read_bytes() == daten
    assert (tmp_path / "data/update/incoming.sig").read_text().strip() == sig.strip()


def test_fremder_schluessel_abgewiesen(tmp_path, paar, manager):
    fremd = tmp_path / "fremd.key"
    hilfe.testschluessel(fremd, tmp_path / "fremd.pub")
    daten, sig = _paket(tmp_path, fremd, "1.1.0")
    with pytest.raises(ValueError):
        manager.pruefen_und_ablegen(daten, sig, "x.zip")
    assert not (tmp_path / "data/update/incoming.zip").exists()


def test_manipuliertes_zip_abgewiesen(tmp_path, paar, manager):
    daten, sig = _paket(tmp_path, paar[0], "1.1.0")
    with pytest.raises(ValueError):
        manager.pruefen_und_ablegen(daten[:100] + bytes([daten[100] ^ 1]) + daten[101:], sig, "x.zip")
    assert not (tmp_path / "data/update/incoming.zip").exists()


def test_rueckschritt_abgewiesen(tmp_path, paar, manager):
    daten, sig = _paket(tmp_path, paar[0], "0.9.0")
    with pytest.raises(ValueError, match="0.9.0"):
        manager.pruefen_und_ablegen(daten, sig, "x.zip")
    assert not (tmp_path / "data/update/incoming.zip").exists()


def test_gleiche_fassung_erlaubt(tmp_path, paar, manager):
    """Ein misslungenes Update muss sich wiederholen lassen."""
    daten, sig = _paket(tmp_path, paar[0], "1.0.0")
    assert manager.pruefen_und_ablegen(daten, sig, "x.zip")["state"] == "uploaded"


def test_pfad_ausserhalb_abgewiesen(tmp_path, paar, manager):
    daten, _ = _paket(tmp_path, paar[0], "1.1.0")
    daten, sig = _umpacken(daten, paar[0], {"../../boese.txt": "x"})
    with pytest.raises(ValueError):
        manager.pruefen_und_ablegen(daten, sig, "x.zip")
    assert not (tmp_path / "boese.txt").exists()


def test_einspielen_braucht_geprueftes_paket(manager):
    with pytest.raises(ValueError):
        manager.einspielen()


def test_einspielen_setzt_auftrag(tmp_path, paar, manager):
    daten, sig = _paket(tmp_path, paar[0], "1.1.0")
    manager.pruefen_und_ablegen(daten, sig, "x.zip")
    assert manager.einspielen()["state"] == "triggered"
    assert manager.status()["state"] == "triggered"


def test_abbrechen_raeumt_eingang(tmp_path, paar, manager):
    daten, sig = _paket(tmp_path, paar[0], "1.1.0")
    manager.pruefen_und_ablegen(daten, sig, "x.zip")
    assert manager.abbrechen()["state"] == "idle"
    assert not (tmp_path / "data/update/incoming.zip").exists()


def test_status_des_watchers_hat_vorrang(tmp_path, paar, manager):
    import json
    daten, sig = _paket(tmp_path, paar[0], "1.1.0")
    manager.pruefen_und_ablegen(daten, sig, "x.zip")
    manager.einspielen()
    ausgang = tmp_path / "base/state/status.json"
    ausgang.parent.mkdir(parents=True)
    ausgang.write_text(json.dumps({"state": "success", "new_version": "1.1.0"}))
    os.utime(ausgang, (9_999_999_999, 9_999_999_999))
    assert manager.status()["state"] == "success"


def test_api_upload_und_einspielen(tmp_path, paar, manager):
    import anmeldung_fuer_tests
    daten, sig = _paket(tmp_path, paar[0], "1.1.0")
    with anmeldung_fuer_tests.client() as c:
        r = c.post("/api/update/upload",
                   files={"paket": ("dr37_v1.1.0.zip", daten, "application/zip"),
                          "signatur": ("dr37_v1.1.0.zip.sig", sig.encode(), "text/plain")})
        assert r.status_code == 200, r.text
        assert r.json()["new_version"] == "1.1.0"
        assert c.post("/api/update/einspielen").json()["state"] == "triggered"
        assert c.get("/api/update/status").json()["state"] == "triggered"


def test_api_upload_fehler_400(tmp_path, paar, manager):
    import anmeldung_fuer_tests
    daten, sig = _paket(tmp_path, paar[0], "0.5.0")
    with anmeldung_fuer_tests.client() as c:
        r = c.post("/api/update/upload",
                   files={"paket": ("a.zip", daten, "application/zip"),
                          "signatur": ("a.sig", sig.encode(), "text/plain")})
        assert r.status_code == 400


def test_api_nur_angemeldet():
    from fastapi.testclient import TestClient
    import main
    import models
    models.anlegen()
    with TestClient(main.app) as c:
        assert c.get("/api/update/status").status_code == 401
        assert c.post("/api/update/einspielen").status_code == 401


# ---------------------------------------------------------------------
# Watcher: einspielen, pruefen, zurueckrollen
# ---------------------------------------------------------------------
def _kopie(quelle: Path, ziel: Path):
    shutil.copytree(quelle, ziel, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


@pytest.fixture()
def anlage(tmp_path, paar, monkeypatch):
    """Eine installierte Fassung 1.0.0 samt Daten, Schluesseln und Watcher."""
    base = tmp_path / "opt"
    _kopie(hilfe.WURZEL / "backend", base / "backend")
    _kopie(hilfe.WURZEL / "frontend", base / "frontend")
    shutil.copy2(hilfe.WURZEL / "update_watcher.py", base / "update_watcher.py")
    (base / "backend/VERSION").write_text("1.0.0\n")
    shutil.copy2(paar[1], base / "backend/release_key.pub")
    (base / "data/update").mkdir(parents=True)
    (base / "data/secret.key").write_text("geheim")
    (base / "data/dr37.db").write_bytes(b"SQLite format 3\0daten")
    (base / "state").mkdir()

    monkeypatch.setenv("DR37_BASE", str(base))
    spec = importlib.util.spec_from_file_location(
        f"dr37_watcher_{next(_zaehler)}", base / "update_watcher.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)

    aufrufe = []

    def run(cmd, timeout=900):
        aufrufe.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(w, "run", run)
    monkeypatch.setattr(w, "HEALTH_TIMEOUT", 0.3)
    monkeypatch.setattr(w, "HEALTH_INTERVALL", 0.01)
    # Normalfall: das Backend meldet die Fassung, die auf der Platte liegt.
    monkeypatch.setattr(w, "laufende_version",
                        lambda: (base / "backend/VERSION").read_text().strip())
    w.aufrufe = aufrufe
    return w, base


def _einwerfen(base: Path, daten: bytes, sig: str):
    (base / "data/update/incoming.zip").write_bytes(daten)
    (base / "data/update/incoming.sig").write_text(sig)


def test_watcher_spielt_ein(tmp_path, paar, anlage):
    w, base = anlage
    _einwerfen(base, *_paket(tmp_path, paar[0], "1.1.0"))
    st = w.do_update()
    assert st["state"] == "success", st
    assert (base / "backend/VERSION").read_text().strip() == "1.1.0"
    assert any("restart" in c and "dr37-backend" in c for c in w.aufrufe)
    # Neue Playwright-Fassung bringt eigenen Chromium mit
    assert any("playwright" in c and "chromium" in c for c in w.aufrufe)
    assert not (base / "data/update/incoming.zip").exists()


def test_watcher_rollt_bei_fehlschlag_zurueck(tmp_path, paar, anlage, monkeypatch):
    w, base = anlage
    alt_main = (base / "backend/main.py").read_bytes()
    # Die neue Fassung startet nicht: der Health-Check bekommt keine Antwort.
    def laufend():
        v = (base / "backend/VERSION").read_text().strip()
        return None if v == "1.1.0" else v
    monkeypatch.setattr(w, "laufende_version", laufend)
    daten, _ = _paket(tmp_path, paar[0], "1.1.0")
    daten, sig = _umpacken(daten, paar[0], {"backend/main.py": "kaputt"})
    _einwerfen(base, daten, sig)
    st = w.do_update()
    assert st["state"] == "rolled_back", st
    assert (base / "backend/VERSION").read_text().strip() == "1.0.0"
    assert (base / "backend/main.py").read_bytes() == alt_main


def test_daten_und_schluessel_unberuehrt(tmp_path, paar, anlage):
    w, base = anlage
    vorher = {p: (base / p).read_bytes() for p in
              ["data/secret.key", "data/dr37.db", "backend/release_key.pub"]}
    # Das Paket bringt den Schluessel nicht mit.
    daten, _ = _paket(tmp_path, paar[0], "1.1.0")
    _einwerfen(base, *_umpacken(daten, paar[0], {},
                                weg=("backend/release_key.pub",)))
    assert w.do_update()["state"] == "success"
    for p, inhalt in vorher.items():
        assert (base / p).read_bytes() == inhalt, p


def test_watcher_weist_anderen_schluessel_ab(tmp_path, paar, anlage):
    w, base = anlage
    daten, _ = _paket(tmp_path, paar[0], "1.1.0")
    daten, sig = _umpacken(daten, paar[0], {"backend/release_key.pub": "ANDERER"})
    _einwerfen(base, daten, sig)
    st = w.do_update()
    assert st["state"] == "error"
    assert (base / "backend/VERSION").read_text().strip() == "1.0.0"
    assert (base / "backend/release_key.pub").read_bytes() == paar[1].read_bytes()


def test_watcher_weist_fremde_signatur_ab(tmp_path, paar, anlage):
    w, base = anlage
    fremd = tmp_path / "fremd.key"
    hilfe.testschluessel(fremd, tmp_path / "fremd.pub")
    _einwerfen(base, *_paket(tmp_path, fremd, "1.1.0"))
    assert w.do_update()["state"] == "error"
    assert (base / "backend/VERSION").read_text().strip() == "1.0.0"


def test_watcher_rueckschritt_nur_mit_freigabe(tmp_path, paar, anlage):
    w, base = anlage
    paket = _paket(tmp_path, paar[0], "0.9.0")
    _einwerfen(base, *paket)
    assert w.do_update()["state"] == "error"
    assert (base / "backend/VERSION").read_text().strip() == "1.0.0"

    (base / "state/allow_downgrade").touch()
    _einwerfen(base, *paket)
    assert w.do_update()["state"] == "success"
    assert (base / "backend/VERSION").read_text().strip() == "0.9.0"
    assert not (base / "state/allow_downgrade").exists()


def test_watcher_folgt_keiner_verknuepfung(tmp_path, paar, anlage):
    w, base = anlage
    daten, sig = _paket(tmp_path, paar[0], "1.1.0")
    echt = tmp_path / "woanders.zip"
    echt.write_bytes(daten)
    (base / "data/update/incoming.zip").symlink_to(echt)
    (base / "data/update/incoming.sig").write_text(sig)
    assert w.do_update()["state"] == "error"
    assert (base / "backend/VERSION").read_text().strip() == "1.0.0"


def test_watcher_ohne_schluessel_weist_ab(tmp_path, paar, anlage):
    w, base = anlage
    (base / "backend/release_key.pub").unlink()
    _einwerfen(base, *_paket(tmp_path, paar[0], "1.1.0"))
    assert w.do_update()["state"] == "error"
    assert (base / "backend/VERSION").read_text().strip() == "1.0.0"


def test_watcher_ohne_schluessel_mit_freigabe(tmp_path, paar, anlage):
    w, base = anlage
    (base / "backend/release_key.pub").unlink()
    (base / "state/allow_unsigned").touch()
    daten, _ = _paket(tmp_path, paar[0], "1.1.0")
    _einwerfen(base, daten, "")
    assert w.do_update()["state"] == "success"


def test_backend_ohne_schluessel_weist_ab(tmp_path, paar, manager, monkeypatch):
    import release_sig
    monkeypatch.setattr(release_sig, "PUB_DATEI", tmp_path / "fehlt.pub")
    daten, _ = _paket(tmp_path, paar[0], "1.1.0")
    with pytest.raises(ValueError):
        manager.pruefen_und_ablegen(daten, "", "x.zip")
    (tmp_path / "base/state").mkdir(parents=True)
    (tmp_path / "base/state/allow_unsigned").touch()
    assert manager.pruefen_und_ablegen(daten, "", "x.zip")["state"] == "uploaded"


def test_watcher_reagiert_nur_auf_auftrag(tmp_path, anlage):
    import json
    w, base = anlage
    assert w.auftrag_liegt_vor() is False
    (base / "data/update/status.json").write_text(json.dumps({"state": "triggered"}))
    assert w.auftrag_liegt_vor() is True


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
