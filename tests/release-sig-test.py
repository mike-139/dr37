"""DR-37 - Signatur der Update-Pakete und Paketbau."""
import zipfile

import pytest

import sys

import hilfe

sys.path.insert(0, str(hilfe.WURZEL))
import build_release  # noqa: E402


@pytest.fixture()
def paar(tmp_path, monkeypatch):
    """Temporaeres Schluesselpaar; release_sig prueft gegen dessen oeffentlichen Teil."""
    import release_sig
    privat = tmp_path / "release.key"
    pub = tmp_path / "release_key.pub"
    hilfe.testschluessel(privat, pub)
    monkeypatch.setattr(release_sig, "PUB_DATEI", pub)
    return privat


def _paket(tmp_path, privat, version="9.0.0"):
    zipdatei, sig = build_release.bauen(tmp_path / "aus", privat, version=version)
    return zipdatei.read_bytes(), (sig.read_text() if sig else "")


def test_gueltige_signatur(tmp_path, paar):
    import release_sig
    daten, sig = _paket(tmp_path, paar)
    release_sig.pruefen(daten, sig)


def test_fremder_schluessel_abgewiesen(tmp_path, paar):
    import release_sig
    fremd = tmp_path / "fremd.key"
    hilfe.testschluessel(fremd, tmp_path / "fremd.pub")
    daten, sig = _paket(tmp_path, fremd)
    with pytest.raises(release_sig.SignaturFehler):
        release_sig.pruefen(daten, sig)


def test_manipuliertes_zip_abgewiesen(tmp_path, paar):
    import release_sig
    daten, sig = _paket(tmp_path, paar)
    with pytest.raises(release_sig.SignaturFehler):
        release_sig.pruefen(daten + b"x", sig)


def test_fehlende_signatur_abgewiesen(tmp_path, paar):
    import release_sig
    daten, _ = _paket(tmp_path, paar)
    with pytest.raises(release_sig.SignaturFehler):
        release_sig.pruefen(daten, "")


def test_ohne_schluessel_abgewiesen(tmp_path, monkeypatch):
    """Fehlt release_key.pub, wird nichts ungeprueft angenommen."""
    import release_sig
    monkeypatch.setattr(release_sig, "PUB_DATEI", tmp_path / "gibtsnicht.pub")
    with pytest.raises(release_sig.SignaturFehler):
        release_sig.pruefen(b"egal", "")


def test_ohne_schluessel_nur_mit_ausdruecklicher_freigabe(tmp_path, monkeypatch):
    import release_sig
    monkeypatch.setattr(release_sig, "PUB_DATEI", tmp_path / "gibtsnicht.pub")
    release_sig.pruefen(b"egal", "", unsigniert_erlaubt=True)


def test_freigabe_hebt_vorhandenen_schluessel_nicht_auf(tmp_path, paar):
    import release_sig
    daten, _ = _paket(tmp_path, paar)
    with pytest.raises(release_sig.SignaturFehler):
        release_sig.pruefen(daten, "", unsigniert_erlaubt=True)


def test_paket_inhalt(tmp_path, paar):
    zipdatei, _ = build_release.bauen(tmp_path / "aus", paar, version="9.1.2")
    assert zipdatei.name == "dr37_v9.1.2.zip"
    with zipfile.ZipFile(zipdatei) as zf:
        namen = set(zf.namelist())
        assert zf.read("backend/VERSION").decode().strip() == "9.1.2"
    assert "backend/main.py" in namen
    assert "frontend/index.html" in namen
    assert "update_watcher.py" in namen
    assert "setup.sh" in namen
    # Nichts, was nicht zum Betrieb gehoert
    assert not any(n.startswith(("tests/", "tools/", ".git")) for n in namen)
    assert not any("__pycache__" in n or n.endswith(".pyc") for n in namen)
    assert not any(n.endswith((".key", "secret.key")) for n in namen)


def test_nur_eingecheckte_dateien_ins_paket(tmp_path, paar):
    """Ein liegengebliebener privater Schluessel im Arbeitsbaum darf nie mitwandern."""
    import subprocess
    kopie = tmp_path / "klon"
    subprocess.run(["git", "clone", "-q", str(hilfe.WURZEL), str(kopie)], check=True)
    (kopie / "backend" / "release-privat.pem").write_text("GEHEIM")
    (kopie / "frontend" / "notiz.txt").write_text("x")
    zipdatei, _ = build_release.bauen(tmp_path / "aus", paar, version="9.0.0", wurzel=kopie)
    with zipfile.ZipFile(zipdatei) as zf:
        namen = set(zf.namelist())
    assert "backend/release-privat.pem" not in namen
    assert "frontend/notiz.txt" not in namen
    assert "backend/main.py" in namen


def test_ohne_git_kein_paket(tmp_path, paar):
    with pytest.raises(SystemExit):
        build_release.bauen(tmp_path / "aus", paar, version="9.0.0", wurzel=tmp_path)


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
