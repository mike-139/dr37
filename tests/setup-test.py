"""
DR-37 - setup.sh: statische Durchsicht.

Fuehrt setup.sh nicht aus - das braucht apt, useradd und systemd. Ob es auf
der VM greift, zeigen dort 'systemctl cat dr37-backend' und
'ls -l /etc/dr37/backend.env'.
"""
import re
import shutil
import subprocess

import pytest

import hilfe

SETUP = hilfe.WURZEL / "setup.sh"


def _quelle():
    return SETUP.read_text(encoding="utf-8")


def _unit():
    q = _quelle()
    start = q.index("/etc/systemd/system/dr37-backend.service <<EOF")
    return q[start:q.index("\nEOF", start)]


def test_syntax():
    r = subprocess.run(["bash", "-n", str(SETUP)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_kein_geheimnis_in_der_unit():
    unit = _unit()
    assert "DR37_SECRET_KEY" not in unit and "SECRET_KEY" not in unit
    assert "EnvironmentFile=/etc/dr37/backend.env" in unit


def test_env_datei_eng_angelegt():
    q = _quelle()
    i = q.index('ENVFILE=/etc/dr37/backend.env')
    block = q[i:i + 600]
    assert "umask 177" in block and 'chmod 600 "$ENVFILE"' in block and 'chown root:root "$ENVFILE"' in block


def test_schluessel_wird_nie_ueberschrieben():
    q = _quelle()
    assert re.search(r'if \[ -f "\$BASE/data/secret.key" \]; then\s+SECRET_KEY=\$\(cat', q)


def test_dienst_startet_neu_und_glaubt_keinem_proxy_kopf():
    unit = _unit()
    assert "Restart=always" in unit
    assert "--no-proxy-headers" in unit
    assert "User=dr37" in unit and "ReadWritePaths=$BASE/data" in unit
    assert "WantedBy=multi-user.target" in unit


def test_browser_wird_installiert():
    assert "playwright install --with-deps chromium" in _quelle()


def test_erstes_konto_und_hinweis():
    q = _quelle()
    assert "erstes-konto" in q


def test_speichergrenze_schuetzt_nachbarn():
    """DR-37 kann sich eine VM mit anderen Diensten teilen: Chromium darf sie nicht leerfressen."""
    s = _unit()
    assert "MemoryMax=${DR37_SPEICHER:-1536M}" in s
    assert "MemoryHigh=" in s


def test_bind_adresse_einstellbar():
    q = _quelle()
    assert 'HOST="${DR37_HOST:-0.0.0.0}"' in q
    assert "--host $HOST --port $PORT" in _unit()
    assert "--host 0.0.0.0" not in _unit()


def test_haertung_als_eigene_datei_fuer_beide_dienste():
    q = _quelle()
    for dienst in ("dr37-backend", "dr37-watcher"):
        assert f"/etc/systemd/system/{dienst}.service.d/haertung.conf" in q
    start = q.index("dr37-backend.service.d/haertung.conf <<")
    block = q[start:q.index("\n" + "EO" + "F", start)]
    for zeile in ("ProtectKernelModules=true",
                  "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK",
                  "LockPersonality=true", "RestrictSUIDSGID=true"):
        assert zeile in block
    # Chromium-Sandbox: diese Einstellungen duerfen nicht gesetzt werden
    for verboten in ("SystemCallFilter", "RestrictNamespaces", "PrivateDevices", "ProcSubset",
                     "CapabilityBoundingSet", "MemoryDenyWriteExecute"):
        assert verboten not in block


def test_kein_pip_upgrade():
    assert "--upgrade pip" not in _quelle()


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
