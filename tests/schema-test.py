"""DR-37 - Backend startet, Tabellen entstehen, Status antwortet."""
import hilfe  # noqa: F401


def test_status_ohne_anmeldung():
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app, client=("127.0.0.1", 5000)) as c:
        r = c.get("/api/status")
    assert r.status_code == 200
    daten = r.json()
    assert "testversion" not in daten
    assert isinstance(daten["version"], str) and daten["version"]


def test_status_ohne_version_fuer_fremde():
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app, client=("192.168.1.50", 5000)) as c:
        assert "version" not in c.get("/api/status").json()
    with TestClient(main.app, client=("127.0.0.1", 5000)) as c:
        # Proxy auf demselben Rechner: erkennbar an der Weiterleitungs-Kopfzeile
        assert "version" not in c.get("/api/status", headers={"X-Forwarded-For": "203.0.113.9"}).json()


def test_sqlite_wal():
    import models
    with models.engine().connect() as v:
        modus = v.exec_driver_sql("PRAGMA journal_mode").scalar()
    assert modus.lower() == "wal"


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
