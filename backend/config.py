"""
DR-37 - Einstellungen aus der Umgebung.

Alle Werte kommen aus Umgebungsvariablen, die setup.sh in
/etc/dr37/backend.env (Geheimes) und in die Unit (Pfade) schreibt.
"""
import os
from dataclasses import dataclass
from pathlib import Path

WURZEL = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Einstellungen:
    data_dir: Path
    db_url: str
    secret_key: str

    @property
    def version(self) -> str:
        return (WURZEL / "VERSION").read_text(encoding="utf-8").strip()


def laden() -> Einstellungen:
    data = Path(os.environ.get("DR37_DATA", WURZEL.parent / "data"))
    return Einstellungen(
        data_dir=data,
        db_url=os.environ.get("DR37_DB", f"sqlite:///{data / 'dr37.db'}"),
        secret_key=os.environ.get("DR37_SECRET_KEY", ""),
    )
