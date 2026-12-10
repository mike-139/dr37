"""
DR-37 - Kauf-Rezepte.

Ein Rezept ist die Folge von Schritten, mit der ein Kauf in einem Shop
ablaeuft: Klicks, Eingaben, Tasten, Zugangsdaten aus dem Tresor und am
Ende der Kaufknopf. Aufgezeichnet wird es in der Weboberflaeche: DR-37
oeffnet die Seite in einem eigenen Browser, zeigt sie als Bild, und jeder
Klick auf das Bild wird ausgefuehrt und als Schritt gemerkt.

Grundsaetze:
  - Im Rezept steht nie ein Passwort. In Passwortfelder kommt nur ein
    Tresor-Schritt mit dem Shop-Login; der Wert wird erst beim Abspielen
    eingesetzt.
  - Der Kaufknopf wird beim Aufzeichnen nur markiert, nie geklickt.
  - Ein Testlauf spielt bis vor den Kaufknopf und prueft, dass er da ist.
    Gekauft wird nur ueber kauf.py (Artikel), mit allen Sperren und Limits.
  - Es laeuft immer nur ein Browser fuer Rezepte. Playwright arbeitet in
    genau einem eigenen Faden; alle Aufrufe gehen ueber _im_arbeiter.
"""
import json
import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

import config
import konto
import models
from utctime import UTCDateTime, utcnow

log = logging.getLogger("dr37.rezepte")

BREITE, HOEHE = 1280, 800
LEERLAUF_S = 15 * 60              # Aufnahme ohne Bedienung wird geschlossen
SCHRITT_ZEIT_MS = 15000           # so lange wird auf ein Element gewartet
KAUF_BEOBACHTEN_S = 300           # nach dem Kaufknopf hoechstens so lange zusehen (Bankfreigabe)
KAUF_RUHE_S = 30                  # ... oder bis sich die Adresse so lange nicht mehr aendert
OPTIONAL_ZEIT_MS = 4000
AKTIONEN = {"start", "klick", "eingabe", "tresor", "taste", "kaufen", "warenkorb"}
ENDEN = ("kaufen", "warenkorb")    # ein Rezept endet mit genau einem davon
TASTEN = {"Enter", "Tab", "Escape"}
QUELLEN = {"shop"}
FELDER = {"benutzer", "passwort"}


class Rezept(models.Basis):
    __tablename__ = "rezept"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shop.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    schritte: Mapped[str] = mapped_column(Text)
    angelegt_am = mapped_column(UTCDateTime, nullable=False)
    test_am = mapped_column(UTCDateTime, nullable=True)
    test_ok: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    test_meldung: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# ----------------------------------------------------------------------
# Schritte pruefen
# ----------------------------------------------------------------------
def schritte_pruefen(schritte: list) -> list:
    if not schritte or schritte[0].get("aktion") != "start":
        raise ValueError("ein Rezept beginnt mit dem Oeffnen der Seite")
    if schritte[-1].get("aktion") not in ENDEN:
        raise ValueError("ein Rezept endet mit dem Kaufknopf oder mit \"Warenkorb fertig\"")
    if any(x.get("aktion") in ENDEN for x in schritte[:-1]):
        raise ValueError("Kaufknopf bzw. \"Warenkorb fertig\" nur als letzter Schritt")
    for s in schritte:
        a = s.get("aktion")
        if a not in AKTIONEN:
            raise ValueError(f"unbekannte Aktion {a!r}")
        if a == "eingabe" and s.get("passwortfeld"):
            raise ValueError("in Passwortfelder nur ueber den Tresor")
        if a == "tresor" and (s.get("quelle") not in QUELLEN or s.get("feld") not in FELDER):
            raise ValueError("Tresor-Schritt braucht Quelle und Feld")
        if a == "taste" and s.get("taste") not in TASTEN:
            raise ValueError("unbekannte Taste")
        if a in ("klick", "eingabe", "tresor", "kaufen") and not s.get("selektor"):
            raise ValueError("Schritt ohne Ziel")
    return schritte


def ziel(schritte: list) -> str:
    """kaufen: bis zum Kaufknopf. warenkorb: Artikel in den Warenkorb, dann melden."""
    return schritte[-1]["aktion"]


def anlegen(shop_id: int, name: str, schritte: list) -> int:
    schritte_pruefen(schritte)
    with models.sitzung() as s:
        r = Rezept(shop_id=shop_id, name=name, schritte=json.dumps(schritte), angelegt_am=utcnow())
        s.add(r)
        s.commit()
        return r.id


def _ausgabe(r: Rezept, voll: bool = False) -> dict:
    schritte = json.loads(r.schritte)
    d = {"id": r.id, "shop_id": r.shop_id, "name": r.name, "schritte": len(schritte),
         "ziel": ziel(schritte),
         "angelegt_am": r.angelegt_am.isoformat(),
         "test_am": r.test_am.isoformat() if r.test_am else None,
         "test_ok": r.test_ok, "test_meldung": r.test_meldung}
    if voll:
        d["schritte"] = schritte
    return d


# ----------------------------------------------------------------------
# Zugangsdaten
# ----------------------------------------------------------------------
def _zugang(quelle: str, shop_id: int) -> dict:
    if quelle not in QUELLEN:
        raise HTTPException(409, "Unbekannte Quelle fuer Zugangsdaten.")
    import shops
    with models.sitzung() as s:
        shop = s.get(shops.Shop, shop_id)
        z = shops.zugang_lesen(shop) if shop else None
    if not z:
        raise HTTPException(409, "Beim Shop ist kein Login hinterlegt.")
    return z


# ----------------------------------------------------------------------
# Browser-Faden
# ----------------------------------------------------------------------
_arbeiter = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dr37-rezepte")


def _im_arbeiter(fn, *args):
    return _arbeiter.submit(fn, *args).result()


class _Browser:
    """Playwright im Arbeiterfaden; wird bei Bedarf gestartet."""
    def __init__(self):
        self.pw = None
        self.browser = None

    def starten(self):
        if self.browser is None or not self.browser.is_connected():
            from playwright.sync_api import sync_playwright
            if self.pw is None:
                self.pw = sync_playwright().start()
            self.browser = self.pw.chromium.launch(
                headless=True, executable_path=os.environ.get("DR37_CHROMIUM") or None)
        return self.browser

    def kontext(self):
        import abruf
        import netzschutz
        k = self.starten().new_context(viewport={"width": BREITE, "height": HOEHE},
                                       locale="de-DE",
                                       user_agent=abruf.KOPFZEILEN["User-Agent"])
        netzschutz.browser_sperre_setzen(k)
        return k


_browser = _Browser()

# Selektor fuer ein Element: eindeutig, moeglichst stabil
_JS_SELEKTOR = """(e0) => {
  const ziel = e0.closest('a,button,input,select,textarea,label,summary,[role=button],[onclick],[tabindex]') || e0;
  const esc = CSS.escape;
  const tag = ziel.tagName.toLowerCase();
  const eindeutig = (s) => { try { return document.querySelectorAll(s).length === 1; } catch (_) { return false; } };
  // Zufaellig erzeugte IDs (Hash, Ziffer vorn, viele Ziffern) aendern sich bei jedem Laden
  const fest = (id) => !!id && !/^\\d/.test(id) && !/\\d{3,}/.test(id) && !/^[0-9a-f]{8,}$/i.test(id)
    && !(/\\d/.test(id) && /[a-z]/i.test(id) && id.replace(/[^0-9]/g, '').length >= 4);
  const eigenerText = (e) => (e.innerText || e.value || '').trim().replace(/\\s+/g, ' ');
  let sel = null;
  if (fest(ziel.id) && eindeutig('#' + esc(ziel.id))) sel = '#' + esc(ziel.id);
  if (!sel) for (const a of ['data-testid', 'data-test', 'data-qa', 'name', 'aria-label', 'title', 'value', 'href', 'type']) {
    const v = ziel.getAttribute(a);
    if (!v || v.length > 120) continue;
    const s = tag + '[' + a + '="' + v.replace(/"/g, '\\\\"') + '"]';
    if (eindeutig(s)) { sel = s; break; }
  }
  if (!sel) {
    // Knopf oder Link mit eindeutiger Beschriftung (Playwright :text-is)
    const t0 = eigenerText(ziel);
    if (t0 && t0.length <= 60 && /^(button|a|summary|label)$/.test(tag)
        && [...document.querySelectorAll(tag)].filter(e => eigenerText(e) === t0).length === 1)
      sel = tag + ':text-is("' + t0.replace(/"/g, '\\\\"') + '")';
  }
  if (!sel) {
    const klassen = [...ziel.classList].filter(k => !/\\d{3,}|^(active|hover|focus|show)$/.test(k));
    const s = tag + klassen.map(k => '.' + esc(k)).join('');
    if (klassen.length && eindeutig(s)) sel = s;
  }
  if (!sel) {
    const teile = [];
    let e = ziel;
    while (e && e.nodeType === 1 && e !== document.body) {
      if (fest(e.id)) { teile.unshift('#' + esc(e.id)); break; }
      let n = 1, g = e;
      while ((g = g.previousElementSibling)) if (g.tagName === e.tagName) n++;
      teile.unshift(e.tagName.toLowerCase() + ':nth-of-type(' + n + ')');
      e = e.parentElement;
    }
    sel = teile.join(' > ');
  }
  const text = (ziel.innerText || ziel.value || ziel.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
  return {selektor: sel, text, tag, passwortfeld: tag === 'input' && (ziel.type || '').toLowerCase() === 'password'};
}"""

_JS_RAHMEN = """(e) => {
  const t = e.getAttribute('title'), n = e.getAttribute('name'), s = e.getAttribute('src') || '';
  const ist = (sel) => { try { return document.querySelectorAll(sel).length === 1; } catch (_) { return false; } };
  if (t && ist('iframe[title="' + t + '"]')) return 'iframe[title="' + t + '"]';
  if (n && !/\\d{4,}|zoid/.test(n) && ist('iframe[name="' + n + '"]')) return 'iframe[name="' + n + '"]';
  if (s) { const kurz = s.split('&')[0]; return 'iframe[src^="' + kurz + '"]'; }
  return 'iframe';
}"""


def _rahmen_kette(frame) -> list:
    kette = []
    while frame.parent_frame is not None:
        kette.insert(0, frame.frame_element().evaluate(_JS_RAHMEN))
        frame = frame.parent_frame
    return kette


def _element_an(seite, x: float, y: float):
    """(frame, element_handle) unter dem Bildpunkt, auch in eingebetteten Rahmen."""
    frame, ox, oy = seite.main_frame, 0.0, 0.0
    for _ in range(6):
        h = frame.evaluate_handle("([x, y]) => document.elementFromPoint(x, y)", [x - ox, y - oy])
        el = h.as_element()
        if el is None:
            return frame, None
        if el.evaluate("e => e.tagName") not in ("IFRAME", "FRAME"):
            return frame, el
        kind = el.content_frame()
        box = el.bounding_box()
        if kind is None or box is None:
            return frame, el
        frame, ox, oy = kind, box["x"], box["y"]
    return frame, None


def _fokus(seite):
    """(frame, element_handle) mit dem Eingabefokus."""
    for frame in [seite.main_frame] + [f for f in seite.frames if f is not seite.main_frame]:
        try:
            h = frame.evaluate_handle(
                "() => (document.hasFocus() && document.activeElement && document.activeElement !== document.body)"
                " ? document.activeElement : null")
        except Exception:  # noqa: BLE001
            continue
        el = h.as_element()
        if el is not None and el.evaluate("e => e.tagName") not in ("IFRAME", "FRAME"):
            return frame, el
    return None, None


def _ruhe(seite, ms: int = 1200):
    """Nach einer Aktion warten, bis die Seite steht. Ein geschlossenes Fenster ist kein Fehler."""
    try:
        seite.wait_for_load_state("domcontentloaded", timeout=8000)
        seite.wait_for_timeout(ms)
    except Exception:  # noqa: BLE001
        time.sleep(ms / 1000)


# ----------------------------------------------------------------------
# Aufnahme
# ----------------------------------------------------------------------
class _Aufnahme:
    def __init__(self, shop_id: int, url: str):
        self.shop_id = shop_id
        self.start_url = url
        self.schritte: list = [{"aktion": "start", "url": url}]
        self.ctx = _browser.kontext()
        self.aktiv = self.ctx.new_page()
        self.ctx.on("page", self._neues_fenster)
        self.zuletzt = time.time()
        self.aktiv.goto(url, timeout=30000, wait_until="domcontentloaded")
        _ruhe(self.aktiv)

    def _neues_fenster(self, p):
        self.aktiv = p

    def seite(self):
        if self.aktiv is None or self.aktiv.is_closed():
            offen = [p for p in self.ctx.pages if not p.is_closed()]
            self.aktiv = offen[-1] if offen else self.ctx.new_page()
        return self.aktiv

    def fenster(self) -> int:
        return self.ctx.pages.index(self.seite())

    def schliessen(self):
        try:
            self.ctx.close()
        except Exception:  # noqa: BLE001
            pass


_aufnahme: Optional[_Aufnahme] = None
_sperre = threading.Lock()


def _aufnahme_oder_404() -> _Aufnahme:
    if _aufnahme is None:
        raise HTTPException(404, "keine Aufnahme aktiv")
    _aufnahme.zuletzt = time.time()
    return _aufnahme


def aufnahme_beenden() -> None:
    global _aufnahme
    with _sperre:
        if _aufnahme is not None:
            a, _aufnahme = _aufnahme, None
            _im_arbeiter(a.schliessen)


def _leerlauf_pruefen():
    while True:
        time.sleep(60)
        if _aufnahme is not None and time.time() - _aufnahme.zuletzt > LEERLAUF_S:
            log.info("Aufnahme wegen Leerlauf beendet")
            aufnahme_beenden()


threading.Thread(target=_leerlauf_pruefen, daemon=True, name="dr37-aufnahme-leerlauf").start()


def _stand(a: _Aufnahme) -> dict:
    s = a.seite()
    return {"shop_id": a.shop_id, "url": s.url, "titel": s.title(), "fenster": a.fenster(),
            "schritte": a.schritte, "breite": BREITE, "hoehe": HOEHE}


def _klick(a: _Aufnahme, x: float, y: float, kaufknopf: bool) -> dict:
    seite = a.seite()
    frame, el = _element_an(seite, x, y)
    if el is None:
        raise HTTPException(422, "An dieser Stelle ist nichts anzuklicken.")
    info = el.evaluate(_JS_SELEKTOR)
    if info["tag"] in ("body", "html"):
        # Klick ins Leere: ausfuehren (schliesst etwa Menues), aber nicht merken
        if kaufknopf:
            raise HTTPException(422, "Dort ist kein Knopf. Bitte genau auf den Kaufknopf klicken.")
        seite.mouse.click(x, y)
        _ruhe(seite, 500)
        return _stand(a)
    schritt = {"aktion": "kaufen" if kaufknopf else "klick", "fenster": a.fenster(),
               "rahmen": _rahmen_kette(frame), "selektor": info["selektor"],
               "text": info["text"], "tag": info["tag"]}
    if info.get("passwortfeld"):
        schritt["passwortfeld"] = True
    a.schritte.append(schritt)
    if a.schritte[-2]["aktion"] in ENDEN:
        a.schritte.pop()
        raise HTTPException(409, "Das Rezept hat schon ein Ende. Speichern oder letzten Schritt entfernen.")
    if not kaufknopf:
        seite.mouse.click(x, y)
        _ruhe(seite)
    return _stand(a)


def _tippen(a: _Aufnahme, text: str) -> dict:
    seite = a.seite()
    frame, el = _fokus(seite)
    if el is None:
        raise HTTPException(409, "Erst in ein Eingabefeld klicken.")
    info = el.evaluate(_JS_SELEKTOR)
    if info.get("passwortfeld"):
        raise HTTPException(409, "Passwortfeld: bitte \"Passwort aus Tresor\" nehmen.")
    el.fill(text)
    a.schritte.append({"aktion": "eingabe", "fenster": a.fenster(), "rahmen": _rahmen_kette(frame),
                       "selektor": info["selektor"], "text": "", "tag": info["tag"], "wert": text})
    return _stand(a)


def _tresor(a: _Aufnahme, quelle: str, feld: str) -> dict:
    seite = a.seite()
    frame, el = _fokus(seite)
    if el is None:
        raise HTTPException(409, "Erst in ein Eingabefeld klicken.")
    wert = _zugang(quelle, a.shop_id).get(feld) or ""
    info = el.evaluate(_JS_SELEKTOR)
    el.fill(wert)
    a.schritte.append({"aktion": "tresor", "fenster": a.fenster(), "rahmen": _rahmen_kette(frame),
                       "selektor": info["selektor"], "text": "", "tag": info["tag"],
                       "quelle": quelle, "feld": feld})
    return _stand(a)


def _taste(a: _Aufnahme, taste: str) -> dict:
    seite = a.seite()
    seite.keyboard.press(taste)
    a.schritte.append({"aktion": "taste", "fenster": a.fenster(), "taste": taste})
    _ruhe(seite)
    return _stand(a)


def _warenkorb(a: _Aufnahme) -> dict:
    """Hier endet das Rezept; die aktuelle Seite wird der Link in der Meldung."""
    seite = a.seite()
    a.schritte.append({"aktion": "warenkorb", "fenster": a.fenster(), "url": seite.url})
    return _stand(a)


def _scrollen(a: _Aufnahme, dy: float) -> dict:
    seite = a.seite()
    seite.mouse.wheel(0, dy)
    seite.wait_for_timeout(300)
    return _stand(a)


# ----------------------------------------------------------------------
# Abspielen
# ----------------------------------------------------------------------
_lauf: dict = {}           # rezept_id -> Stand des letzten Laufs


def _laufordner(rid: int):
    return config.laden().data_dir / "rezepte" / str(rid) / "lauf"


def _ziel(seite, schritt):
    ziel = seite
    for r in schritt.get("rahmen") or []:
        ziel = ziel.frame_locator(r)
    loc = ziel.locator(schritt["selektor"])
    return loc


def _finden(seite, schritt, zeit: int):
    """Element des Schritts; passt der Selektor nicht, Ersatz ueber Art und Beschriftung."""
    loc = _ziel(seite, schritt)
    text, tag = (schritt.get("text") or "").strip(), schritt.get("tag")
    ersatz = None
    if text and tag and len(text) <= 80 and ":text-is(" not in schritt["selektor"]:
        ziel = seite
        for r in schritt.get("rahmen") or []:
            ziel = ziel.frame_locator(r)
        ersatz = ziel.locator(tag + ':text-is("' + text.replace('"', '\\"') + '")')
    try:
        loc.first.wait_for(state="visible", timeout=zeit if ersatz is None else max(3000, zeit // 2))
        return loc
    except Exception:  # noqa: BLE001
        if ersatz is None:
            raise
    ersatz.first.wait_for(state="visible", timeout=max(3000, zeit // 2))
    return ersatz


def _seite_fuer(ctx, fenster: int, warte_ms: int):
    ende = time.time() + warte_ms / 1000
    while time.time() < ende:
        offen = [p for p in ctx.pages if not p.is_closed()]
        if len(offen) > fenster:
            return offen[fenster]
        time.sleep(0.2)
    raise TimeoutError(f"Fenster {fenster + 1} ist nicht aufgegangen")


def _offene_seite(ctx, seite):
    if seite is not None and not seite.is_closed():
        return seite
    offen = [p for p in ctx.pages if not p.is_closed()]
    return offen[-1] if offen else None


def _nach_kauf_beobachten(ctx, seite, stand):
    """Nach dem Kaufknopf: warten, bis sich die Seite beruhigt (z. B. nach Bankfreigabe)."""
    beginn = zuletzt = time.time()
    url = None
    while time.time() - beginn < KAUF_BEOBACHTEN_S:
        seite = _offene_seite(ctx, seite)
        jetzt = seite.url if seite is not None else url
        if jetzt != url:
            url, zuletzt = jetzt, time.time()
            stand["url"] = url
        elif time.time() - zuletzt >= KAUF_RUHE_S:
            break
        time.sleep(1 if KAUF_RUHE_S < 10 else 2)
    return seite


def _abspielen(rid: int, shop_id: int, schritte: list, url: Optional[str], kaufen: bool,
               nach_klick=None):
    ordner = _laufordner(rid)
    shutil.rmtree(ordner, ignore_errors=True)
    ordner.mkdir(parents=True, exist_ok=True)
    stand = _lauf[rid]
    ctx = _browser.kontext()
    seite = None
    try:
        for i, schritt in enumerate(schritte):
            stand["schritt"] = i
            a = schritt["aktion"]
            zeit = OPTIONAL_ZEIT_MS if schritt.get("optional") else SCHRITT_ZEIT_MS
            try:
                if a == "start":
                    seite = ctx.new_page()
                    seite.goto(url or schritt["url"], timeout=30000, wait_until="domcontentloaded")
                else:
                    seite = _seite_fuer(ctx, schritt.get("fenster", 0), SCHRITT_ZEIT_MS)
                    if a == "taste":
                        seite.keyboard.press(schritt["taste"])
                    elif a == "warenkorb":
                        stand["warenkorb_url"] = schritt.get("url") or seite.url
                    else:
                        loc = _finden(seite, schritt, zeit)
                        if a == "klick" or (a == "kaufen" and kaufen):
                            loc.first.click(timeout=zeit)
                            if a == "kaufen" and nach_klick is not None:
                                try:
                                    nach_klick(dict(stand))
                                except Exception:  # noqa: BLE001
                                    log.exception("Meldung nach dem Kaufknopf fehlgeschlagen")
                        elif a == "kaufen":
                            if not loc.first.is_enabled():
                                raise RuntimeError("Kaufknopf ist gesperrt")
                        elif a == "eingabe":
                            loc.first.fill(schritt.get("wert", ""), timeout=zeit)
                        elif a == "tresor":
                            wert = _zugang(schritt["quelle"], shop_id).get(schritt["feld"]) or ""
                            loc.first.fill(wert, timeout=zeit)
            except HTTPException as e:
                raise RuntimeError(e.detail) from None
            except Exception as e:  # noqa: BLE001
                if schritt.get("optional"):
                    stand["bilder"].append(None)
                    continue
                raise RuntimeError(f"{type(e).__name__}: {str(e).splitlines()[0][:200]}") from None
            if seite is not None and not seite.is_closed():
                _ruhe(seite, 800)
            seite = _seite_fuer(ctx, 0, 1000) if seite is None or seite.is_closed() else seite
            bild = ordner / f"{i}.jpg"
            seite.screenshot(path=str(bild), type="jpeg", quality=60)
            stand["bilder"].append(i)
            stand["url"] = seite.url
        if kaufen:
            seite = _nach_kauf_beobachten(ctx, seite, stand)
            if seite is not None:
                seite.screenshot(path=str(ordner / "ende.jpg"), type="jpeg", quality=60)
                stand["endbild"] = True
        stand["status"] = "ok"
    except Exception as e:  # noqa: BLE001
        stand["status"] = "fehler"
        stand["meldung"] = str(e)
        try:
            if seite is not None and not seite.is_closed():
                seite.screenshot(path=str(ordner / "fehler.jpg"), type="jpeg", quality=60)
                stand["fehlerbild"] = True
                stand["url"] = seite.url
        except Exception:  # noqa: BLE001
            pass
    finally:
        try:
            ctx.close()
        except Exception:  # noqa: BLE001
            pass
        if not kaufen:
            with models.sitzung() as s:
                r = s.get(Rezept, rid)
                if r is not None:
                    r.test_am, r.test_ok = utcnow(), stand["status"] == "ok"
                    r.test_meldung = stand.get("meldung")
                    s.commit()


def _abspielen_und_melden(rid, shop_id, schritte, url, kaufen, fertig, nach_klick=None):
    try:
        if nach_klick is not None:
            _abspielen(rid, shop_id, schritte, url, kaufen, nach_klick=nach_klick)
        else:
            _abspielen(rid, shop_id, schritte, url, kaufen)
    except Exception as e:  # noqa: BLE001
        _lauf[rid].update(status="fehler", meldung=f"{type(e).__name__}")
    if fertig is not None:
        try:
            fertig(dict(_lauf[rid]))
        except Exception:  # noqa: BLE001
            log.exception("Rueckmeldung nach dem Lauf fehlgeschlagen")


def _lauf_ziel_pruefen(shop_id: int, schritte: list, url: Optional[str]) -> None:
    """Jedes Ziel eines Laufs muss zum Shop gehoeren und oeffentlich erreichbar sein."""
    import netzschutz
    import shops
    with models.sitzung() as s:
        shop = s.get(shops.Shop, shop_id)
        basis = shop.basis_url if shop is not None else None
    if basis is None:
        raise HTTPException(404, "Shop nicht gefunden")
    ziele = [url] if url else []
    ziele += [x.get("url") for x in schritte if x.get("aktion") == "start" and x.get("url")]
    for z in ziele:
        if not netzschutz.gleicher_host(z, basis):
            raise HTTPException(409, "Die Adresse gehoert nicht zu diesem Shop.")
        try:
            netzschutz.ziel_pruefen(z)
        except netzschutz.ZielGesperrt as e:
            raise HTTPException(409, str(e)) from None


def lauf_starten(rid: int, kaufen: bool, url: Optional[str] = None, fertig=None, nach_klick=None) -> None:
    if any(x["status"] == "laeuft" for x in _lauf.values()):
        raise HTTPException(409, "Es laeuft schon ein Rezept.")
    if _aufnahme is not None:
        raise HTTPException(409, "Erst die Aufnahme beenden.")
    with models.sitzung() as s:
        r = s.get(Rezept, rid)
        if r is None:
            raise HTTPException(404, "Rezept nicht gefunden")
        schritte, shop_id = json.loads(r.schritte), r.shop_id
    _lauf_ziel_pruefen(shop_id, schritte, url)
    if kaufen and ziel(schritte) != "kaufen":
        raise HTTPException(409, "Dieses Rezept fuellt nur den Warenkorb.")
    _lauf[rid] = {"status": "laeuft", "kaufen": kaufen, "schritt": 0, "bilder": [], "url": "",
                  "meldung": None, "fehlerbild": False, "warenkorb_url": None, "endbild": False}
    _arbeiter.submit(_abspielen_und_melden, rid, shop_id, schritte, url, kaufen, fertig, nach_klick)


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------
def _einrichtung_fertig():
    import einrichtung
    einrichtung.fertig()


router = APIRouter(dependencies=[Depends(konto.angemeldet)])


class Start(BaseModel):
    url: str = Field(max_length=1000)


class Klick(BaseModel):
    x: float
    y: float
    kaufknopf: bool = False


class Tippen(BaseModel):
    text: str = Field(max_length=500)


class TresorWahl(BaseModel):
    quelle: str
    feld: str


class TasteWahl(BaseModel):
    taste: str


class Scrollen(BaseModel):
    dy: float = Field(ge=-5000, le=5000)


class Speichern(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class Aenderung(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    schritte: list


class Lauf(BaseModel):
    artikel_id: Optional[int] = None
    bestaetigt: bool = False


@router.post("/api/shops/{sid}/aufnahme", dependencies=[Depends(_einrichtung_fertig)])
def aufnahme_starten(sid: int, d: Start):
    global _aufnahme
    import shops
    import netzschutz
    if not re.match(r"^https?://", d.url):
        raise HTTPException(422, "Adresse muss mit https:// beginnen")
    with models.sitzung() as s:
        shop = s.get(shops.Shop, sid)
        if shop is None:
            raise HTTPException(404, "Shop nicht gefunden")
        basis = shop.basis_url
    if not netzschutz.gleicher_host(d.url, basis):
        raise HTTPException(422, "Die Adresse muss zum Shop gehoeren.")
    try:
        netzschutz.ziel_pruefen(d.url)
    except netzschutz.ZielGesperrt as e:
        raise HTTPException(422, str(e)) from None
    if any(x["status"] == "laeuft" for x in _lauf.values()):
        raise HTTPException(409, "Es laeuft gerade ein Rezept.")
    aufnahme_beenden()
    with _sperre:
        try:
            _aufnahme = _im_arbeiter(_Aufnahme, sid, d.url)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Browser: {type(e).__name__}") from None
        return _im_arbeiter(_stand, _aufnahme)


@router.get("/api/aufnahme")
def aufnahme_stand():
    a = _aufnahme_oder_404()
    return _im_arbeiter(_stand, a)


@router.get("/api/aufnahme/bild")
def aufnahme_bild():
    a = _aufnahme_oder_404()
    bild = _im_arbeiter(lambda: a.seite().screenshot(type="jpeg", quality=60))
    return Response(bild, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/api/aufnahme/klick")
def aufnahme_klick(d: Klick):
    a = _aufnahme_oder_404()
    return _im_arbeiter(_klick, a, d.x, d.y, d.kaufknopf)


@router.post("/api/aufnahme/tippen")
def aufnahme_tippen(d: Tippen):
    a = _aufnahme_oder_404()
    return _im_arbeiter(_tippen, a, d.text)


@router.post("/api/aufnahme/tresor")
def aufnahme_tresor(d: TresorWahl):
    if d.quelle not in QUELLEN or d.feld not in FELDER:
        raise HTTPException(422, "unbekannte Quelle oder unbekanntes Feld")
    a = _aufnahme_oder_404()
    return _im_arbeiter(_tresor, a, d.quelle, d.feld)


@router.post("/api/aufnahme/taste")
def aufnahme_taste(d: TasteWahl):
    if d.taste not in TASTEN:
        raise HTTPException(422, "unbekannte Taste")
    a = _aufnahme_oder_404()
    return _im_arbeiter(_taste, a, d.taste)


@router.post("/api/aufnahme/warenkorb")
def aufnahme_warenkorb():
    a = _aufnahme_oder_404()
    if a.schritte[-1]["aktion"] in ENDEN:
        raise HTTPException(409, "Das Rezept hat schon ein Ende.")
    return _im_arbeiter(_warenkorb, a)


@router.post("/api/aufnahme/scrollen")
def aufnahme_scrollen(d: Scrollen):
    a = _aufnahme_oder_404()
    return _im_arbeiter(_scrollen, a, d.dy)


@router.post("/api/aufnahme/zuruecknehmen")
def aufnahme_zuruecknehmen():
    """Letzten Schritt aus der Liste nehmen (die Seite bleibt, wie sie ist)."""
    a = _aufnahme_oder_404()
    if len(a.schritte) > 1:
        a.schritte.pop()
    return _im_arbeiter(_stand, a)


@router.post("/api/aufnahme/speichern")
def aufnahme_speichern(d: Speichern):
    a = _aufnahme_oder_404()
    if a.schritte[-1]["aktion"] not in ENDEN:
        raise HTTPException(422, "Zuerst den Kaufknopf markieren oder \"Warenkorb fertig\" waehlen.")
    try:
        rid = anlegen(a.shop_id, d.name, a.schritte)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    aufnahme_beenden()
    return {"id": rid}


@router.delete("/api/aufnahme")
def aufnahme_abbrechen():
    aufnahme_beenden()
    return {"ok": True}


@router.get("/api/shops/{sid}/rezepte")
def rezepte_liste(sid: int):
    with models.sitzung() as s:
        return [_ausgabe(r) for r in s.scalars(select(Rezept).where(Rezept.shop_id == sid).order_by(Rezept.id))]


@router.get("/api/rezepte/{rid}")
def rezept_lesen(rid: int):
    with models.sitzung() as s:
        r = s.get(Rezept, rid)
        if r is None:
            raise HTTPException(404, "Rezept nicht gefunden")
        return _ausgabe(r, voll=True)


@router.put("/api/rezepte/{rid}", dependencies=[Depends(_einrichtung_fertig)])
def rezept_aendern(rid: int, d: Aenderung):
    try:
        schritte_pruefen(d.schritte)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    with models.sitzung() as s:
        r = s.get(Rezept, rid)
        if r is None:
            raise HTTPException(404, "Rezept nicht gefunden")
        r.name, r.schritte = d.name, json.dumps(d.schritte)
        r.test_ok, r.test_am, r.test_meldung = None, None, None
        s.commit()
        return _ausgabe(r, voll=True)


@router.delete("/api/rezepte/{rid}")
def rezept_loeschen(rid: int):
    with models.sitzung() as s:
        r = s.get(Rezept, rid)
        if r is not None:
            s.delete(r)
            s.commit()
    shutil.rmtree(_laufordner(rid).parent, ignore_errors=True)
    _lauf.pop(rid, None)
    return {"ok": True}


def _artikel_url(artikel_id: Optional[int], shop_id: int) -> Optional[str]:
    """Adresse des gewaehlten Artikels. Nur Artikel desselben Shops: das Rezept setzt dessen
    Zugangsdaten ein, die gehoeren auf keine fremde Seite."""
    if artikel_id is None:
        return None
    import artikel
    with models.sitzung() as s:
        a = s.get(artikel.Artikel, artikel_id)
        if a is None:
            raise HTTPException(404, "Artikel nicht gefunden")
        if a.shop_id != shop_id:
            raise HTTPException(409, "Der Artikel gehoert nicht zu diesem Shop.")
        return a.url


@router.post("/api/rezepte/{rid}/test", dependencies=[Depends(_einrichtung_fertig)])
def rezept_testen(rid: int, d: Lauf):
    with models.sitzung() as s:
        r = s.get(Rezept, rid)
        if r is None:
            raise HTTPException(404, "Rezept nicht gefunden")
        shop_id = r.shop_id
    lauf_starten(rid, kaufen=False, url=_artikel_url(d.artikel_id, shop_id))
    return {"ok": True}


@router.get("/api/rezepte/{rid}/lauf")
def lauf_stand(rid: int):
    if rid not in _lauf:
        raise HTTPException(404, "kein Lauf")
    return _lauf[rid]


@router.get("/api/rezepte/{rid}/lauf/bild/{n}")
def lauf_bild(rid: int, n: str):
    if not re.fullmatch(r"\d{1,3}|fehler|ende", n):
        raise HTTPException(404, "kein Bild")
    pfad = _laufordner(rid) / f"{n}.jpg"
    if not pfad.exists():
        raise HTTPException(404, "kein Bild")
    return Response(pfad.read_bytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def rezept_fuer(shop_id: int, ziel_art: str) -> Optional[int]:
    """Rezept eines Shops fuer ein Ziel: zuletzt erfolgreich getestet, sonst das neueste."""
    with models.sitzung() as s:
        alle = [r for r in s.scalars(select(Rezept).where(Rezept.shop_id == shop_id).order_by(Rezept.id))
                if ziel(json.loads(r.schritte)) == ziel_art]
    if not alle:
        return None
    gut = [r for r in alle if r.test_ok]
    return (gut or alle)[-1].id


def warenkorb_rezept(shop_id: int) -> Optional[int]:
    return rezept_fuer(shop_id, "warenkorb")
