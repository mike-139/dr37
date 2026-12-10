"""DR-37 - globale Einstellungen als Schluessel/Wert in der Datenbank."""
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

import models


class Einstellung(models.Basis):
    __tablename__ = "einstellung"
    schluessel: Mapped[str] = mapped_column(String(64), primary_key=True)
    wert: Mapped[str] = mapped_column(Text)


def lesen(schluessel: str, vorgabe: Any = None) -> Any:
    with models.sitzung() as s:
        e = s.get(Einstellung, schluessel)
        return json.loads(e.wert) if e else vorgabe


def schreiben(schluessel: str, wert: Any) -> None:
    with models.sitzung() as s:
        e = s.get(Einstellung, schluessel)
        if e is None:
            s.add(Einstellung(schluessel=schluessel, wert=json.dumps(wert)))
        else:
            e.wert = json.dumps(wert)
        s.commit()


# ----------------------------------------------------------------------
# API: allgemeine Einstellungen
# ----------------------------------------------------------------------
def _angemeldet_dep():
    import konto
    return Depends(konto.angemeldet)


router = APIRouter(dependencies=[_angemeldet_dep()])


class Allgemein(BaseModel):
    sprache: Literal["de", "en"]




@router.get("/api/einstellungen/allgemein")
def allgemein_lesen():
    return {"sprache": lesen("sprache", "de")}


@router.put("/api/einstellungen/allgemein")
def allgemein_setzen(d: Allgemein):
    schreiben("sprache", d.sprache)
    return {"ok": True}
