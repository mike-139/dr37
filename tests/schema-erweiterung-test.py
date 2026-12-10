"""DR-37 - Bestehende Datenbank bekommt neue Spalten beim Start (ohne Datenverlust)."""
import sqlite3

import hilfe


def test_fehlende_spalte_wird_ergaenzt(tmp_path, monkeypatch):
    import importlib
    db = tmp_path / "alt.db"
    con = sqlite3.connect(db)
    # Artikeltabelle einer frueheren Fassung, ohne melden_verfuegbar
    con.executescript("""
        CREATE TABLE artikel (id INTEGER PRIMARY KEY, shop_id INTEGER NOT NULL, url VARCHAR(1000) NOT NULL,
            name VARCHAR(200) NOT NULL, modus VARCHAR(16) NOT NULL, preisgrenze NUMERIC(10,2),
            preisfall_prozent INTEGER, stueckzahl_limit INTEGER NOT NULL, gekauft INTEGER NOT NULL,
            status VARCHAR(16) NOT NULL, preis_selektor TEXT, ausverkauft_selektor TEXT,
            kaufknopf_selektor TEXT, gesundheit VARCHAR(16) NOT NULL, letzte_messung_am DATETIME,
            angelegt_am DATETIME NOT NULL);
        INSERT INTO artikel VALUES (1,1,'https://s.example.org/p','A','melden',NULL,NULL,1,0,'aktiv',
            NULL,NULL,NULL,'ok',NULL,'2026-12-01 10:00:00');
    """)
    con.commit()
    con.close()

    import models
    monkeypatch.setattr(models.config, "laden", lambda: type("E", (), {
        "db_url": f"sqlite:///{db}", "data_dir": tmp_path})())
    models.engine.cache_clear()
    models._fabrik.cache_clear()
    try:
        import artikel  # noqa: F401  Tabellen registrieren
        models.anlegen()
        spalten = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(artikel)")}
        assert "melden_verfuegbar" in spalten
        assert sqlite3.connect(db).execute("SELECT melden_verfuegbar, name FROM artikel").fetchone() == (1, "A")
        models.anlegen()            # zweiter Start aendert nichts
    finally:
        models.engine.cache_clear()
        models._fabrik.cache_clear()


if __name__ == "__main__":
    hilfe.ausfuehren(__file__)
