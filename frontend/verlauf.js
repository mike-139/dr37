/* DR-37 - Preisverlauf eines Artikels: Stufenlinie mit Achsen, Kennzahlen und Hover. */
"use strict";

const VERLAUF = { artikel: null, punkte: [], bereich: "alle" };
const NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attr) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attr || {})) e.setAttribute(k, v);
  return e;
}

function gebietsschema() { return SPRACHE === "de" ? "de-DE" : "en-GB"; }

/* Runde Achsenwerte: 1, 2, 2.5, 5 mal Zehnerpotenz */
function schoeneSchritte(lo, hi, anzahl) {
  const roh = (hi - lo) / Math.max(1, anzahl);
  const p = Math.pow(10, Math.floor(Math.log10(roh)));
  const schritt = [1, 2, 2.5, 5, 10].map((f) => f * p).find((s) => s >= roh) || 10 * p;
  const start = Math.floor(lo / schritt) * schritt;
  const ende = Math.ceil(hi / schritt) * schritt;
  const werte = [];
  for (let v = start; v <= ende + schritt / 1000; v += schritt) werte.push(Math.round(v * 100) / 100);
  return { werte, start, ende };
}

/* Nur Aenderungen behalten: gleicher Preis und Status hintereinander zaehlt einmal. */
function verdichten(punkte) {
  const aus = [];
  punkte.forEach((p, i) => {
    const vor = aus[aus.length - 1];
    if (!vor || vor.preis !== p.preis || vor.verfuegbar !== p.verfuegbar || i === punkte.length - 1) aus.push(p);
  });
  return aus;
}

async function zeigeVerlauf(a) {
  VERLAUF.artikel = a;
  const roh = await api(`/api/artikel/${a.id}/verlauf?anzahl=5000`);
  VERLAUF.punkte = roh.filter((p) => p.preis != null)
    .map((p) => ({ zeit: Date.parse(p.zeit), preis: Number(p.preis), verfuegbar: p.verfuegbar }));
  $("verlaufKarte").classList.remove("aus");
  text($("verlaufTitel"), t("artikel.verlauf_von", { name: a.name }));
  zeichneVerlauf();
  $("verlaufKarte").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function verlaufBereich() {
  const jetzt = Date.now();
  const ab = { "24h": jetzt - 864e5, "7t": jetzt - 7 * 864e5, "30t": jetzt - 30 * 864e5 }[VERLAUF.bereich];
  if (!ab) return VERLAUF.punkte;
  const drin = VERLAUF.punkte.filter((p) => p.zeit >= ab);
  // Stand am Anfang des Bereichs mitnehmen, damit die Linie links beginnt
  const davor = VERLAUF.punkte.filter((p) => p.zeit < ab).pop();
  return davor ? [{ ...davor, zeit: ab }, ...drin] : drin;
}

function zeichneVerlauf() {
  const ziel = $("verlaufBild");
  ziel.replaceChildren();

  // Zeitraum-Wahl
  const leiste = document.createElement("div");
  leiste.className = "verlauf-leiste";
  [["24h", "verlauf.b_24h"], ["7t", "verlauf.b_7t"], ["30t", "verlauf.b_30t"], ["alle", "verlauf.b_alle"]].forEach(([k, s]) => {
    const b = knopf(t(s), () => { VERLAUF.bereich = k; zeichneVerlauf(); });
    if (VERLAUF.bereich === k) b.classList.add("aktiv");
    leiste.appendChild(b);
  });
  ziel.appendChild(leiste);

  const punkte = verlaufBereich();
  if (punkte.length < 2) {
    const p = document.createElement("p"); p.className = "leer";
    text(p, t("artikel.verlauf_leer")); ziel.appendChild(p);
    return;
  }

  // Kennzahlen
  const preise = punkte.map((p) => p.preis);
  const lo = Math.min(...preise), hi = Math.max(...preise);
  const erster = punkte[0], letzter = punkte[punkte.length - 1];
  const diff = letzter.preis - erster.preis;
  const prozent = erster.preis ? (diff / erster.preis) * 100 : 0;
  const kz = document.createElement("div");
  kz.className = "verlauf-kennzahlen";
  const kennzahl = (titel, wert, zusatz) => {
    const d = document.createElement("div");
    const k = document.createElement("span"); k.className = "kz-titel"; text(k, titel);
    const w = document.createElement("strong"); text(w, wert);
    d.appendChild(k); d.appendChild(w);
    if (zusatz) { const z = document.createElement("span"); z.className = "kz-zusatz"; text(z, zusatz); d.appendChild(z); }
    kz.appendChild(d);
  };
  const vz = diff > 0 ? "+" : diff < 0 ? "−" : "±";
  kennzahl(t("verlauf.aktuell"), preisText(letzter.preis),
    letzter.verfuegbar === false ? t("status.nicht_verfuegbar") : letzter.verfuegbar ? t("status.verfuegbar") : "");
  kennzahl(t("verlauf.tief"), preisText(lo));
  kennzahl(t("verlauf.hoch"), preisText(hi));
  kennzahl(t("verlauf.aenderung"), vz + preisText(Math.abs(diff)),
    vz + Math.abs(prozent).toLocaleString(gebietsschema(), { maximumFractionDigits: 1 }) + " %");
  ziel.appendChild(kz);

  // Diagramm
  const huelle = document.createElement("div");
  huelle.className = "verlauf-diagramm";
  ziel.appendChild(huelle);
  const B = Math.max(320, huelle.clientWidth || 800), H = 260;
  const L = 78, R = 92, O = 14, U = 30;
  const t0 = punkte[0].zeit, t1 = Math.max(letzter.zeit, Date.now());
  const spanne = hi - lo || Math.max(1, hi * 0.02);
  const skala = schoeneSchritte(lo - spanne * 0.1, hi + spanne * 0.1, 4);
  const x = (z) => L + ((z - t0) / Math.max(1, t1 - t0)) * (B - L - R);
  const y = (p) => O + (1 - (p - skala.start) / (skala.ende - skala.start)) * (H - O - U);

  const svg = svgEl("svg", { viewBox: `0 0 ${B} ${H}`, width: B, height: H, role: "img",
    "aria-label": t("artikel.verlauf_von", { name: VERLAUF.artikel.name }) });

  // Raster und Preisachse
  skala.werte.forEach((v) => {
    svg.appendChild(svgEl("line", { x1: L, x2: B - R, y1: y(v), y2: y(v), class: "vl-raster" }));
    const tx = svgEl("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end", class: "vl-achse" });
    tx.textContent = preisText(v);
    svg.appendChild(tx);
  });

  // Zeitachse
  const dauer = t1 - t0;
  const stunden = dauer <= 2 * 864e5;
  const fmt = new Intl.DateTimeFormat(gebietsschema(), stunden ? { hour: "2-digit", minute: "2-digit" } : { day: "2-digit", month: "2-digit" });
  // Runde Zeitpunkte: volle Stunden bzw. Mitternacht, Abstand so, dass die Beschriftung passt
  const platz = Math.max(2, Math.floor((B - L - R) / 90));
  const schritte = stunden ? [1, 2, 3, 6, 12, 24].map((h) => h * 36e5) : [1, 2, 3, 7, 14, 30].map((d) => d * 864e5);
  const schritt = schritte.find((st) => dauer / st <= platz) || schritte[schritte.length - 1];
  const erstes = new Date(t0);
  if (stunden) erstes.setMinutes(0, 0, 0); else erstes.setHours(0, 0, 0, 0);
  for (let z = erstes.getTime(); z <= t1; z += schritt) {
    if (z < t0) continue;
    // ueber Sommer-/Winterzeit hinweg auf volle Stunde bzw. Mitternacht halten
    const d = new Date(z);
    if (!stunden && d.getHours() !== 0) { d.setHours(d.getHours() < 12 ? 0 : 24, 0, 0, 0); z = d.getTime(); }
    const tx = svgEl("text", { x: x(z), y: H - 8, "text-anchor": "middle", class: "vl-achse" });
    tx.textContent = fmt.format(new Date(z));
    svg.appendChild(tx);
    svg.appendChild(svgEl("line", { x1: x(z), x2: x(z), y1: H - U, y2: H - U + 4, class: "vl-achslinie" }));
  }
  svg.appendChild(svgEl("line", { x1: L, x2: B - R, y1: H - U, y2: H - U, class: "vl-achslinie" }));

  // Stufenlinie: verfuegbar durchgezogen, nicht verfuegbar gestrichelt
  const daten = verdichten(punkte);
  const flaeche = [`M${x(daten[0].zeit)},${y(skala.start)}`];
  daten.forEach((p, i) => {
    const naechste = i + 1 < daten.length ? daten[i + 1].zeit : t1;
    const xa = x(p.zeit), xb = x(naechste), yy = y(p.preis);
    flaeche.push(`L${xa},${yy}`, `L${xb},${yy}`);
    svg.appendChild(svgEl("line", { x1: xa, x2: xb, y1: yy, y2: yy,
      class: p.verfuegbar === false ? "vl-linie aus" : "vl-linie" }));
    if (i + 1 < daten.length && daten[i + 1].preis !== p.preis) {
      svg.appendChild(svgEl("line", { x1: xb, x2: xb, y1: yy, y2: y(daten[i + 1].preis), class: "vl-linie senkrecht" }));
    }
  });
  flaeche.push(`L${x(t1)},${y(skala.start)}Z`);
  svg.insertBefore(svgEl("path", { d: flaeche.join(" "), class: "vl-flaeche" }), svg.firstChild);

  // Aktueller Preis am rechten Rand
  const ya = y(letzter.preis);
  svg.appendChild(svgEl("circle", { cx: x(t1), cy: ya, r: 5, class: "vl-punkt" }));
  const marke = svgEl("text", { x: x(t1) + 10, y: ya + 4, class: "vl-aktuell" });
  marke.textContent = preisText(letzter.preis);
  svg.appendChild(marke);

  // Hover: Fadenkreuz und Info
  const kreuz = svgEl("line", { y1: O, y2: H - U, class: "vl-kreuz", visibility: "hidden" });
  const hpunkt = svgEl("circle", { r: 5, class: "vl-punkt", visibility: "hidden" });
  const flaecheHover = svgEl("rect", { x: L, y: O, width: B - L - R, height: H - O - U, fill: "transparent" });
  svg.appendChild(kreuz); svg.appendChild(hpunkt); svg.appendChild(flaecheHover);
  huelle.appendChild(svg);

  const info = document.createElement("div");
  info.className = "vl-info";
  info.hidden = true;
  huelle.appendChild(info);
  const zeitFmt = new Intl.DateTimeFormat(gebietsschema(), { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });

  const zeigen = (ev) => {
    const r = svg.getBoundingClientRect();
    const mx = (ev.clientX - r.left) * (B / r.width);
    const z = t0 + ((mx - L) / (B - L - R)) * (t1 - t0);
    let p = punkte[0];
    for (const q of punkte) { if (q.zeit <= z) p = q; else break; }
    const px = Math.max(L, Math.min(B - R, mx));
    kreuz.setAttribute("x1", px); kreuz.setAttribute("x2", px); kreuz.setAttribute("visibility", "visible");
    hpunkt.setAttribute("cx", px); hpunkt.setAttribute("cy", y(p.preis)); hpunkt.setAttribute("visibility", "visible");
    info.replaceChildren();
    const z1 = document.createElement("div"); z1.className = "vl-info-zeit"; text(z1, zeitFmt.format(new Date(z)));
    const z2 = document.createElement("strong"); text(z2, preisText(p.preis));
    const z3 = document.createElement("div");
    text(z3, p.verfuegbar === false ? t("status.nicht_verfuegbar") : p.verfuegbar ? t("status.verfuegbar") : t("status.unbekannt"));
    info.appendChild(z1); info.appendChild(z2); info.appendChild(z3);
    info.hidden = false;
    const links = (px / B) * r.width;
    info.style.left = Math.min(r.width - info.offsetWidth - 4, Math.max(4, links + 12)) + "px";
    info.style.top = Math.max(4, (y(p.preis) / H) * r.height - info.offsetHeight - 10) + "px";
  };
  const weg = () => { kreuz.setAttribute("visibility", "hidden"); hpunkt.setAttribute("visibility", "hidden"); info.hidden = true; };
  flaecheHover.addEventListener("pointermove", zeigen);
  flaecheHover.addEventListener("pointerdown", zeigen);
  flaecheHover.addEventListener("pointerleave", weg);

  // Legende nur fuer die Strichart
  if (daten.some((p) => p.verfuegbar === false)) {
    const leg = document.createElement("p");
    leg.className = "verlauf-legende";
    text(leg, t("verlauf.legende"));
    ziel.appendChild(leg);
  }
}

let verlaufGroesse = null;
window.addEventListener("resize", () => {
  clearTimeout(verlaufGroesse);
  verlaufGroesse = setTimeout(() => {
    if (VERLAUF.artikel && !$("verlaufKarte").classList.contains("aus")) zeichneVerlauf();
  }, 150);
});
