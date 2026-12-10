"""DR-37 - Backend startet, Tabellen entstehen, Status antwortet."""
import hilfe  # noqa: F401


def test_status_ohne_anmeldung():
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app) as c:
        r = c.get("/api/status")
    assert r.status_code == 200
    daten = r.json()
    assert "testversion" not in daten
    assert isinstance(daten["version"], str) and daten["version"]


def test_sqlite_wal():
    import models
    with models.engine().connect() as v:
        modus = v.exec_driver_sql("PRAGMA journal_mode").scalar()
    assert modus.lower() == "wal"


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
