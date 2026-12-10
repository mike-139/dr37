"""DR-37 - Werkzeuge des Herausgebers: Pakete signieren."""
import importlib.util
import itertools
import sys


import pytest

import hilfe

_n = itertools.count()
PASS = "korrekt pferd batterie heftklammer"


def _laden(datei):
    sys.path.insert(0, str(hilfe.WURZEL / "tools"))
    spec = importlib.util.spec_from_file_location(f"dr37_werkzeug_{next(_n)}",
                                                  hilfe.WURZEL / "tools" / datei)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def schl():
    return _laden("schluessel.py")


@pytest.fixture()
def rel(tmp_path, monkeypatch):
    m = _laden("release-signieren.py")
    monkeypatch.setattr(m, "HOME", tmp_path / "home")
    monkeypatch.setattr(m, "PRIVAT", tmp_path / "home" / "release-privat.pem")
    monkeypatch.setattr(m, "OEFFENTLICH", tmp_path / "backend" / "release_key.pub")
    monkeypatch.setenv(m.UMGEBUNG, PASS)
    monkeypatch.setattr(m.schluessel, "passphrase_fragen", lambda zweck, bestaetigen=False: PASS.encode())
    return m


# ---------------------------------------------------------------- Schluesseldatei
def test_privater_schluessel_verschluesselt_mit_scrypt(tmp_path, schl, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    pem = schl.als_pem(k, PASS.encode())
    assert pem.startswith(b"# DR-37 scrypt n=16384 r=8 p=5 salt=")
    assert b"ENCRYPTED PRIVATE KEY" in pem
    datei = tmp_path / "k.pem"
    schl.schluessel_schreiben(datei, pem)
    assert (datei.stat().st_mode & 0o777) == 0o600
    monkeypatch.setenv("X_PASS", PASS)
    assert schl.laden(datei, "X_PASS", "z").private_bytes_raw() == k.private_bytes_raw()
    monkeypatch.setenv("X_PASS", "falsch falsch falsch")
    with pytest.raises(SystemExit):
        schl.laden(datei, "X_PASS", "z")


def test_schluesseldatei_wird_nie_ueberschrieben(tmp_path, schl):
    datei = tmp_path / "k.pem"
    datei.write_text("alt")
    with pytest.raises(FileExistsError):
        schl.schluessel_schreiben(datei, b"neu")
    assert datei.read_text() == "alt"


# ---------------------------------------------------------------- Release
def test_release_init_signieren_und_backend_prueft(rel, tmp_path, monkeypatch):
    import release_sig
    rel.init()
    paket = tmp_path / "dr37_v1.0.0.zip"
    paket.write_bytes(b"PK paketinhalt")
    rel.signieren(paket)
    sig = (tmp_path / "dr37_v1.0.0.zip.sig").read_text()
    assert (tmp_path / "dr37_v1.0.0.zip.sha256").read_text().endswith("  dr37_v1.0.0.zip\n")
    monkeypatch.setattr(release_sig, "PUB_DATEI", rel.OEFFENTLICH)
    release_sig.pruefen(paket.read_bytes(), sig)
    rel.pruefen(paket)
    paket.write_bytes(b"PK veraendert")
    with pytest.raises(SystemExit):
        rel.pruefen(paket)


def test_release_init_ueberschreibt_nichts(rel):
    rel.init()
    with pytest.raises(SystemExit):
        rel.init()


def test_build_release_signiert_mit_verschluesseltem_schluessel(rel, tmp_path, monkeypatch):
    import release_sig
    sys.path.insert(0, str(hilfe.WURZEL))
    import build_release
    rel.init()
    zipdatei, sig = build_release.bauen(tmp_path / "aus", rel.PRIVAT, version="9.9.9")
    monkeypatch.setattr(release_sig, "PUB_DATEI", rel.OEFFENTLICH)
    release_sig.pruefen(zipdatei.read_bytes(), sig.read_text())


def test_werkzeuge_nie_im_paket(tmp_path):
    import zipfile
    sys.path.insert(0, str(hilfe.WURZEL))
    import build_release
    zipdatei, _ = build_release.bauen(tmp_path / "aus", None, version="9.9.9")
    with zipfile.ZipFile(zipdatei) as zf:
        assert not any(n.startswith("tools/") for n in zf.namelist())


def test_release_sicherung_und_pruefung(rel, tmp_path, capsys):
    rel.init()
    capsys.readouterr()
    rel.sicherung()
    aus = capsys.readouterr().out
    assert "BEGIN PRIVATE KEY" in aus and "ENCRYPTED" not in aus
    datei = tmp_path / "release-sicherung.txt"
    datei.write_text(aus)
    rel.sicherung_pruefen(str(datei))
    assert "passt" in capsys.readouterr().out
    # fremde Sicherung passt nicht
    fremd = tmp_path / "fremd.pem"
    hilfe.testschluessel(fremd, tmp_path / "fremd.pub")
    with pytest.raises(SystemExit):
        rel.sicherung_pruefen(str(fremd))


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
