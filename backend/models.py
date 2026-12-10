"""
DR-37 - Datenbank.

SQLite im WAL-Modus: Planer und Oberflaeche schreiben gleichzeitig, und
WAL laesst Leser nicht auf Schreiber warten.
"""
from functools import lru_cache

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

import config


class Basis(DeclarativeBase):
    pass


@lru_cache(maxsize=1)
def engine():
    e = create_engine(config.laden().db_url, connect_args={"check_same_thread": False})

    @event.listens_for(e, "connect")
    def _pragma(verbindung, _):
        c = verbindung.cursor()
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=5000")
        c.close()

    return e


@lru_cache(maxsize=1)
def _fabrik():
    return sessionmaker(bind=engine(), expire_on_commit=False)


def sitzung() -> Session:
    return _fabrik()()


def anlegen() -> None:
    """Alle Tabellen anlegen, die die Module registriert haben, und fehlende Spalten ergaenzen."""
    config.laden().data_dir.mkdir(parents=True, exist_ok=True)
    Basis.metadata.create_all(engine())
    _spalten_ergaenzen()


def _spalten_ergaenzen() -> None:
    """
    create_all legt nur fehlende TABELLEN an. Eine neue Spalte in einer
    bestehenden Installation kommt hier per ALTER TABLE ADD COLUMN dazu.
    Erlaubt sind nur Spalten, die NULL sein duerfen oder einen server_default
    haben - sonst liesse sich die Spalte fuer vorhandene Zeilen nicht fuellen.
    """
    from sqlalchemy import inspect, text
    e = engine()
    insp = inspect(e)
    with e.begin() as con:
        for tabelle in Basis.metadata.sorted_tables:
            if not insp.has_table(tabelle.name):
                continue
            vorhanden = {c["name"] for c in insp.get_columns(tabelle.name)}
            for spalte in tabelle.columns:
                if spalte.name in vorhanden:
                    continue
                if spalte.server_default is None and not spalte.nullable:
                    raise RuntimeError(f"Spalte {tabelle.name}.{spalte.name} braucht server_default")
                typ = spalte.type.compile(dialect=e.dialect)
                sql = f'ALTER TABLE "{tabelle.name}" ADD COLUMN "{spalte.name}" {typ}'
                if spalte.server_default is not None:
                    sql += f" DEFAULT {spalte.server_default.arg}"
                    if not spalte.nullable:
                        sql += " NOT NULL"
                con.execute(text(sql))
