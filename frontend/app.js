/*
 * DR-37 - Oberflaeche.
 *
 * Kein Framework, keine Module: i18n.js stellt t() und setzeSprache()
 * bereit, dieses Skript den Rest. Alle Daten kommen ueber /api/.
 */
"use strict";

const $ = (id) => document.getElementById(id);
let SHOPS = [];
let ARTIKEL = [];
let KANAELE = [];
let KANALARTEN = [];
let shopBearbeiten = null;
let artikelBearbeiten = null;
let loginVorgang = null;

/* ---------------------------------------------------------------- API */
async function api(pfad, optionen = {}) {
  const json = optionen.body !== undefined;
  const r = await fetch(pfad, {
    method: optionen.method || "GET",
    headers: json ? { "Content-Type": "application/json" } : {},
    body: json ? JSON.stringify(optionen.body) : optionen.form,
    credentials: "same-origin",
  });
  if (r.status === 401 && !pfad.startsWith("/api/login")) {
    zeigeLogin();
    throw new Error(t("fehler.nicht_angemeldet"));
  }
  let daten = null;
  try { daten = await r.json(); } catch (e) { daten = null; }
  if (!r.ok) {
    const d = daten && daten.detail;
    const text = Array.isArray(d) ? d.map((x) => x.msg).join("; ") : (d || ("HTTP " + r.status));
    throw new Error(text);
  }
  return daten;
}

function text(el, wert) { el.textContent = wert == null ? "" : String(wert); }

function zelle(zeile, inhalt) {
  const td = document.createElement("td");
  if (inhalt instanceof Node) td.appendChild(inhalt); else text(td, inhalt);
  zeile.appendChild(td);
  return td;
}

function knopf(beschriftung, aktion, primaer = false) {
  const b = document.createElement("button");
  text(b, beschriftung);
  if (primaer) b.className = "primary";
  b.addEventListener("click", aktion);
  return b;
}

function preisText(p) {
  if (p == null) return "–";
  const zahl = Number(p);
  return SPRACHE === "de"
    ? zahl.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " €"
    : "€" + zahl.toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function zeitText(iso) {
  if (!iso) return "–";
  return new Date(iso).toLocaleString(SPRACHE === "de" ? "de-DE" : "en-GB");
}

/* ---------------------------------------------------------- Ansicht */
function setzeAnsicht(ansicht) {
  document.documentElement.dataset.theme = ansicht;
  try { localStorage.setItem("dr37_ansicht", ansicht); } catch (e) { /* privat */ }
}

$("btnTheme").addEventListener("click", () => {
  setzeAnsicht(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});

document.querySelectorAll("nav button").forEach((b) => {
  b.addEventListener("click", () => zeigeSeite(b.dataset.seite));
});

function zeigeSeite(seite) {
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("aktiv", b.dataset.seite === seite));
  document.querySelectorAll("main section").forEach((s) => s.classList.toggle("aktiv", s.id === seite));
  if (seite === "protokoll") { ladeProtokoll(); ladeKaeufe(); }
  if (seite === "einstellungen") ladeEinstellungen();
  if (seite === "shops") ladeShops();
  if (seite === "uebersicht") ladeUebersicht();
}

/* ---------------------------------------------------------- Anmeldung */
function zeigeLogin() {
  loginVorgang = null;
  $("loginSchritt1").classList.remove("aus");
  $("loginSchritt2").classList.add("aus");
  text($("loginFehler"), "");
  $("loginPasswort").value = "";
  if (!$("loginDialog").open) $("loginDialog").showModal();
}

$("loginDialog").addEventListener("cancel", (e) => e.preventDefault());

async function loginWeiter() {
  text($("loginFehler"), "");
  try {
    if (!loginVorgang) {
      const d = await api("/api/login", { method: "POST",
        body: { benutzer: $("loginBenutzer").value, passwort: $("loginPasswort").value } });
      if (d.schritt === "fertig") {
        $("loginDialog").close();
        return start();
      }
      loginVorgang = d.vorgang;
      $("loginSchritt1").classList.add("aus");
      $("loginSchritt2").classList.remove("aus");
      $("loginCode").value = "";
      $("loginCode").focus();
      return;
    }
    await api("/api/login/code", { method: "POST",
      body: { vorgang: loginVorgang, code: $("loginCode").value } });
    loginVorgang = null;
    $("loginDialog").close();
    start();
  } catch (e) {
    text($("loginFehler"), e.message);
    if (loginVorgang && !$("loginSchritt2").classList.contains("aus")) {
      // Vorgang ist nach einem Fehlversuch verbraucht: von vorn.
      setTimeout(zeigeLogin, 1200);
    }
  }
}

$("loginWeiter").addEventListener("click", loginWeiter);
["loginPasswort", "loginCode"].forEach((id) => $(id).addEventListener("keydown", (e) => {
  if (e.key === "Enter") loginWeiter();
}));

$("btnLogout").addEventListener("click", async () => {
  try { await api("/api/logout", { method: "POST" }); } catch (e) { /* egal */ }
  text($("whoami"), "");
  zeigeLogin();
});


/* ---------------------------------------------------------- Uebersicht */
function gesundheitLed(g) {
  const span = document.createElement("span");
  const led = document.createElement("span");
  led.className = "led " + ({ ok: "ok", signal_fehlt: "warn", abruf_fehler: "bad" }[g] || "");
  span.appendChild(led);
  span.appendChild(document.createTextNode(t("quelle." + (g || "neu"))));
  return span;
}

async function ladeUebersicht() {
  [SHOPS, ARTIKEL] = await Promise.all([api("/api/shops"), api("/api/artikel")]);
  const zustaende = await Promise.all(ARTIKEL.map((a) => api(`/api/artikel/${a.id}/verlauf?anzahl=1`)));
  const liste = $("artikelListe");
  liste.replaceChildren();
  if (!ARTIKEL.length) {
    const tr = document.createElement("tr");
    const td = zelle(tr, t("uebersicht.leer"));
    td.colSpan = 6; td.className = "leer";
    liste.appendChild(tr);
    return;
  }
  ARTIKEL.forEach((a, i) => {
    const letzte = zustaende[i][0];
    const shop = SHOPS.find((s) => s.id === a.shop_id);
    const tr = document.createElement("tr");
    const link = document.createElement("a");
    link.href = a.url; link.target = "_blank"; link.rel = "noopener noreferrer";
    text(link, a.name);
    zelle(tr, link);
    zelle(tr, shop ? shop.name : "–");
    zelle(tr, preisText(letzte && letzte.preis));
    let status;
    if (a.status === "erledigt") status = t("status.erledigt");
    else if (!letzte || letzte.verfuegbar == null) status = t("status.unbekannt");
    else status = letzte.verfuegbar ? t("status.verfuegbar") : t("status.nicht_verfuegbar");
    zelle(tr, status);
    zelle(tr, gesundheitLed(a.gesundheit));
    const aktionen = document.createElement("div");
    aktionen.className = "zeile-aktionen";
    aktionen.appendChild(knopf(t("artikel.verlauf"), () => zeigeVerlauf(a)));
    if (a.status === "erledigt") aktionen.appendChild(knopf(t("artikel.reaktivieren"), () => reaktivieren(a)));
    aktionen.appendChild(knopf(t("app.bearbeiten"), () => oeffneArtikel(a)));
    // Kaufen von Hand, doppelt bestaetigt; gesperrt mit Grund (Notaus, kein Rezept, Limits)
    const kaufen = knopf(t("artikel.kaufen"), () => kaufenVonHand(a, shop));
    const k = a.kaufen || { moeglich: false, grund: "" };
    kaufen.disabled = !k.moeglich;
    kaufen.title = k.moeglich ? "" : (k.grund || "");
    aktionen.appendChild(kaufen);
    aktionen.appendChild(knopf(t("app.loeschen"), () => loescheArtikel(a)));
    zelle(tr, aktionen);
    liste.appendChild(tr);
  });
}


async function reaktivieren(a) {
  const eingabe = prompt(t("artikel.reaktivieren_frage"), String(a.stueckzahl_limit));
  if (eingabe == null) return;
  try {
    await api(`/api/artikel/${a.id}/reaktivieren`, { method: "POST", body: { stueckzahl: Number(eingabe) } });
    ladeUebersicht();
  } catch (e) { alert(e.message); }
}

async function loescheArtikel(a) {
  if (!confirm(t("artikel.loeschen_frage", { name: a.name }))) return;
  await api(`/api/artikel/${a.id}`, { method: "DELETE" });
  ladeUebersicht();
}

/* ---------------------------------------------------------- Artikel-Dialog */
function oeffneArtikel(a) {
  if (!SHOPS.length) { alert(t("artikel.erst_shop")); return zeigeSeite("shops"); }
  artikelBearbeiten = a || null;
  text($("artikelTitel"), a ? t("artikel.bearbeiten") : t("artikel.neu"));
  $("artikelShop").replaceChildren(...SHOPS.map((s) => {
    const o = document.createElement("option"); o.value = s.id; text(o, s.name); return o;
  }));
  $("artikelShop").value = a ? a.shop_id : SHOPS[0].id;
  $("artikelName").value = a ? a.name : "";
  $("artikelUrl").value = a ? a.url : "";
  $("artikelModus").value = a ? a.modus : "melden";
  kaufHinweisZeigen();
  $("artikelStueck").value = a ? a.stueckzahl_limit : 1;
  $("artikelPreisgrenze").value = a && a.preisgrenze ? a.preisgrenze : "";
  $("artikelPreisfall").value = a && a.preisfall_prozent ? a.preisfall_prozent : "";
  $("artikelMeldenVerfuegbar").checked = a ? a.melden_verfuegbar !== false : true;
  $("artikelSelPreis").value = (a && a.preis_selektor) || "";
  $("artikelSelAus").value = (a && a.ausverkauft_selektor) || "";
  $("artikelSelKauf").value = (a && a.kaufknopf_selektor) || "";
  text($("artikelFehler"), "");
  $("artikelDialog").showModal();
}

function kaufHinweisZeigen() {
  const m = $("artikelModus").value;
  const h = $("artikelKaufHinweis");
  h.hidden = m === "melden";
  text(h, t("kauf.hinweis_ausloeser") + " " + (m === "kaufen" ? t("kauf.hinweis_zahlart") + " " : "") + t("kauf.hinweis_warenkorb"));
}
$("artikelModus").addEventListener("change", kaufHinweisZeigen);

async function kaufenVonHand(a, shop) {
  const was = { shop: shop ? shop.name : "", name: a.name };
  if (!confirm(t("artikel.kaufen_frage1", was))) return;
  if (!confirm(t("artikel.kaufen_frage2", was))) return;
  try {
    await api(`/api/artikel/${a.id}/kaufen`, { method: "POST", body: { bestaetigt: true } });
    alert(t("artikel.kauf_gestartet", was));
  } catch (e) { alert(e.message); }
  ladeUebersicht();
}

async function kriterienNachfragen(id, daten) {
  if (!id) return;
  const shop = SHOPS.find((x) => x.id === daten.shop_id);
  const was = { shop: shop ? shop.name : "", name: daten.name };
  // Die erste Messung kommt kurz nach dem Speichern; bis zu 90 Sekunden warten
  let k = null;
  for (let i = 0; i < 30; i++) {
    try { k = await api(`/api/artikel/${id}/kriterien`); } catch (e) { return; }
    if (k.gemessen) break;
    await new Promise((r) => setTimeout(r, 3000));
  }
  if (!k || !k.gemessen || !k.erfuellt) return;
  const info = { ...was, preis: preisText(k.preis) };
  if (daten.modus === "kaufen") {
    if (!confirm(t("artikel.kriterien_kaufen", info))) return;
    if (!confirm(t("artikel.kaufen_frage2", was))) return;
    try {
      await api(`/api/artikel/${id}/kaufen`, { method: "POST", body: { bestaetigt: true } });
      alert(t("artikel.kauf_gestartet", was));
    } catch (e) { alert(e.message); }
  } else {
    if (!confirm(t("artikel.kriterien_warenkorb", info))) return;
    try {
      await api(`/api/artikel/${id}/warenkorb`, { method: "POST", body: { bestaetigt: true } });
      alert(t("artikel.warenkorb_gestartet", was));
    } catch (e) { alert(e.message); }
  }
  ladeUebersicht();
}

$("btnArtikelNeu").addEventListener("click", () => oeffneArtikel(null));
$("artikelAbbrechen").addEventListener("click", () => $("artikelDialog").close());
$("artikelSpeichern").addEventListener("click", async () => {
  const leerZuNull = (v) => (v.trim() === "" ? null : v.trim());
  const daten = {
    shop_id: Number($("artikelShop").value),
    name: $("artikelName").value.trim(),
    url: $("artikelUrl").value.trim(),
    modus: $("artikelModus").value,
    stueckzahl_limit: Number($("artikelStueck").value || 1),
    preisgrenze: leerZuNull($("artikelPreisgrenze").value.replace(",", ".")),
    preisfall_prozent: leerZuNull($("artikelPreisfall").value) == null ? null : Number($("artikelPreisfall").value),
    melden_verfuegbar: $("artikelMeldenVerfuegbar").checked,
    preis_selektor: leerZuNull($("artikelSelPreis").value),
    ausverkauft_selektor: leerZuNull($("artikelSelAus").value),
    kaufknopf_selektor: leerZuNull($("artikelSelKauf").value),
  };
  try {
    const vorher = artikelBearbeiten;
    const gespeichert = vorher
      ? await api(`/api/artikel/${vorher.id}`, { method: "PUT", body: daten })
      : await api("/api/artikel", { method: "POST", body: daten });
    $("artikelDialog").close();
    ladeUebersicht();
      // Kauf- bzw. Warenkorb-Modus neu eingeschaltet: Sind die Bedingungen schon erfuellt?
    if (daten.modus !== "melden" && (!vorher || vorher.modus !== daten.modus || vorher.preisgrenze !== daten.preisgrenze)) {
      kriterienNachfragen((gespeichert && gespeichert.id) || (vorher && vorher.id), daten);
    }
  } catch (e) { text($("artikelFehler"), e.message); }
});

/* ---------------------------------------------------------- Shops */
async function ladeShops() {
  SHOPS = await api("/api/shops");
  const liste = $("shopListe");
  liste.replaceChildren();
  if (!SHOPS.length) {
    const tr = document.createElement("tr");
    const td = zelle(tr, t("shops.leer"));
    td.colSpan = 7; td.className = "leer";
    liste.appendChild(tr);
    return;
  }
  SHOPS.forEach((s) => {
    const tr = document.createElement("tr");
    zelle(tr, s.name);
    zelle(tr, t("shop." + s.abrufart));
    zelle(tr, t("shop.intervall_wert", { sekunden: s.intervall_s }));
    zelle(tr, s.zahlart === "paypal" ? "PayPal" : t("shop.shop_konto"));
    zelle(tr, systemText(s));
    zelle(tr, zeitText(s.agb_bestaetigt_am));
    const aktionen = document.createElement("div");
    aktionen.className = "zeile-aktionen";
    aktionen.appendChild(knopf(t("rezept.knopf"), () => oeffneRezepte(s)));
    aktionen.appendChild(knopf(t("app.bearbeiten"), () => oeffneShop(s)));
    aktionen.appendChild(knopf(t("app.loeschen"), () => loescheShop(s)));
    zelle(tr, aktionen);
    liste.appendChild(tr);
  });
}

function systemText(s) {
  const eigene = s.sel_preis || s.sel_ausverkauft || s.sel_kaufknopf;
  if (s.system) return t(s.system_fest ? "shop.system_fest" : "shop.system_erkannt", { nr: s.system });
  if (s.system === "") {
    if (eigene) return t("shop.system_eigene");
    return s.seitendaten ? t("shop.system_seitendaten") : t("shop.system_keins");
  }
  return t("shop.system_offen");
}

async function fuelleSystemwahl(s) {
  const wahl = $("shopSystem");
  wahl.replaceChildren();
  const opt = (wert, beschriftung) => {
    const o = document.createElement("option"); o.value = wert; text(o, beschriftung); wahl.appendChild(o);
  };
  opt("auto", t("shop.system_auto"));
  let ids = [];
  try { ids = await api("/api/systeme"); } catch (e) { /* Liste bleibt kurz */ }
  ids.forEach((id) => opt(id, t("shop.system_nr", { nr: id })));
  opt("keins", t("shop.system_ohne"));
  wahl.value = s ? s.system_wahl : "auto";
  text($("shopSystemStand"), s ? systemText(s) : t("shop.system_offen"));
  $("shopSelektorenBox").open = !!(s && s.system === "");
  wahl.onchange = () => {
    if (wahl.value === "keins") { text($("shopSystemStand"), t("shop.system_keins")); $("shopSelektorenBox").open = true; }
    else if (wahl.value === "auto") text($("shopSystemStand"), s && !s.system_fest ? systemText(s) : t("shop.system_offen"));
    else text($("shopSystemStand"), t("shop.system_fest", { nr: wahl.value }));
  };
}

function oeffneShop(s) {
  shopBearbeiten = s || null;
  text($("shopTitel"), s ? t("shop.bearbeiten") : t("shop.neu"));
  $("shopName").value = s ? s.name : "";
  $("shopUrl").value = s ? s.basis_url : "";
  $("shopAbrufart").value = s ? s.abrufart : "direkt";
  $("shopIntervall").value = s ? s.intervall_s : 300;
  $("shopZahlart").value = s ? s.zahlart : "paypal";
  $("shopSelPreis").value = s && s.sel_preis ? s.sel_preis : "";
  $("shopSelAus").value = s && s.sel_ausverkauft ? s.sel_ausverkauft : "";
  $("shopSelKauf").value = s && s.sel_kaufknopf ? s.sel_kaufknopf : "";
  fuelleSystemwahl(s);
  $("shopZugangBenutzer").value = "";
  $("shopZugangPasswort").value = "";
  // Bestaetigte Shops behalten den Haken; erst eine neue Adresse verlangt ihn neu.
  $("shopAgb").checked = !!s;
  $("shopSpeichern").disabled = !s;
  text($("shopFehler"), "");
  $("shopDialog").showModal();
}

$("shopUrl").addEventListener("input", () => {
  if (shopBearbeiten && $("shopUrl").value.trim() !== shopBearbeiten.basis_url) {
    $("shopAgb").checked = false;
    $("shopSpeichern").disabled = true;
  }
});
$("shopAgb").addEventListener("change", () => {
  $("shopSpeichern").disabled = !$("shopAgb").checked;
});
$("btnShopNeu").addEventListener("click", () => oeffneShop(null));
$("shopAbbrechen").addEventListener("click", () => $("shopDialog").close());
$("shopSpeichern").addEventListener("click", async () => {
  const daten = {
    name: $("shopName").value.trim(),
    basis_url: $("shopUrl").value.trim(),
    abrufart: $("shopAbrufart").value,
    intervall_s: Number($("shopIntervall").value || 300),
    zahlart: $("shopZahlart").value,
    agb_bestaetigt: $("shopAgb").checked,
    system_wahl: $("shopSystem").value,
    sel_preis: $("shopSelPreis").value.trim() || null,
    sel_ausverkauft: $("shopSelAus").value.trim() || null,
    sel_kaufknopf: $("shopSelKauf").value.trim() || null,
  };
  const benutzer = $("shopZugangBenutzer").value.trim(), passwort = $("shopZugangPasswort").value;
  if (benutzer || passwort) daten.zugang = { benutzer, passwort };
  try {
    if (shopBearbeiten) await api(`/api/shops/${shopBearbeiten.id}`, { method: "PUT", body: daten });
    else await api("/api/shops", { method: "POST", body: daten });
    $("shopDialog").close();
    ladeShops();
  } catch (e) { text($("shopFehler"), e.message); }
});

async function loescheShop(s) {
  if (!confirm(t("shop.loeschen_frage", { name: s.name }))) return;
  await api(`/api/shops/${s.id}`, { method: "DELETE" });
  ladeShops();
}

/* ---------------------------------------------------------- Protokoll */
async function ladeProtokoll() {
  const eintraege = await api("/api/protokoll");
  const liste = $("protokollListe");
  liste.replaceChildren();
  if (!eintraege.length) {
    const tr = document.createElement("tr");
    const td = zelle(tr, t("protokoll.leer"));
    td.colSpan = 4; td.className = "leer";
    liste.appendChild(tr);
    return;
  }
  eintraege.forEach((e) => {
    const tr = document.createElement("tr");
    zelle(tr, zeitText(e.zeit));
    zelle(tr, t("treffer." + e.art));
    zelle(tr, e.text);
    const kanaele = Object.entries(e.ergebnis || {}).map(([k, ok]) => k + ": " + (ok ? t("kanal.ok") : t("kanal.fehler"))).join(", ");
    const zustellung = e.zustellung && e.zustellung !== "ok" ? " (" + t("zustellung." + e.zustellung) + ")" : "";
    zelle(tr, (kanaele || "–") + zustellung);
    liste.appendChild(tr);
  });
}

/* ---------------------------------------------------------- Kaufprotokoll */
async function ladeKaeufe() {
  const eintraege = await api("/api/kaeufe");
  const liste = $("kaeufeListe");
  liste.replaceChildren();
  if (!eintraege.length) {
    const tr = document.createElement("tr");
    const td = zelle(tr, t("kaeufe.leer"));
    td.colSpan = 7; td.className = "leer";
    liste.appendChild(tr);
    return;
  }
  eintraege.forEach((k) => {
    const tr = document.createElement("tr");
    zelle(tr, zeitText(k.zeit));
    zelle(tr, k.shop);
    zelle(tr, k.name);
    zelle(tr, preisText(k.preis));
    zelle(tr, t("kauf_ausloeser." + k.ausloeser));
    const status = zelle(tr, t("kauf_status." + k.status));
    if (k.status === "fehler") status.style.color = "var(--bad)";
    else if (k.status === "beendet" || k.status === "ausgeloest") status.style.color = "var(--ok)";
    const details = document.createElement("span");
    text(details, k.meldung || "");
    if (k.url && /^https?:\/\//i.test(k.url)) {
      const a = document.createElement("a");
      a.href = k.url; a.target = "_blank"; a.rel = "noopener noreferrer";
      text(a, t("kaeufe.oeffnen"));
      if (k.meldung) details.appendChild(document.createTextNode(" · "));
      details.appendChild(a);
    }
    zelle(tr, details.childNodes.length ? details : "–");
    liste.appendChild(tr);
  });
}

/* ---------------------------------------------------------- Einstellungen */
function kanalLabel(beschriftung, feld) {
  const l = document.createElement("label");
  const sp = document.createElement("span"); text(sp, beschriftung);
  l.appendChild(sp); l.appendChild(feld);
  return l;
}

function zeichneKanaele() {
  const ziel = $("kanalListe");
  ziel.replaceChildren();
  KANAELE.forEach((k, i) => {
    const karte = document.createElement("div");
    karte.className = "kanal";
    const kopf = document.createElement("div");
    kopf.className = "zweispaltig";
    const name = document.createElement("input");
    name.value = k.name; name.placeholder = t("kanal.art." + k.art);
    name.addEventListener("input", () => { k.name = name.value; });
    const art = document.createElement("select");
    KANALARTEN.forEach((a) => {
      const o = document.createElement("option"); o.value = a.art; text(o, t("kanal.art." + a.art)); art.appendChild(o);
    });
    art.value = k.art;
    art.addEventListener("change", () => {
      const vorherStandard = t("kanal.art." + k.art);
      k.art = art.value; k.felder = {}; k.gesetzt = [];
      if (!k.name || k.name === vorherStandard) k.name = t("kanal.art." + k.art);
      zeichneKanaele();
    });
    kopf.appendChild(kanalLabel(t("kanal.feld.art"), art));
    kopf.appendChild(kanalLabel(t("einst.kanal_name"), name));
    karte.appendChild(kopf);

    const spec = KANALARTEN.find((a) => a.art === k.art);
    const felder = document.createElement("div");
    felder.className = "zweispaltig";
    (spec ? spec.felder : []).forEach((f) => {
      const e = document.createElement("input");
      e.autocomplete = "off";
      if (f.geheim) e.type = "password";
      e.value = k.felder[f.name] || "";
      if (f.geheim && (k.gesetzt || []).includes(f.name)) e.placeholder = t("kanal.gespeichert");
      else if (f.standard) e.placeholder = f.standard;
      e.addEventListener("input", () => { k.felder[f.name] = e.value; });
      const beschriftung = t("kanal.feld." + k.art + "." + f.name) + (f.pflicht ? "" : " " + t("kanal.optional"));
      felder.appendChild(kanalLabel(beschriftung, e));
    });
    karte.appendChild(felder);
    const hilfe = t("kanal.hilfe." + k.art);
    if (hilfe && hilfe !== "kanal.hilfe." + k.art) {
      const h = document.createElement("p"); h.className = "kanal-hilfe"; text(h, hilfe); karte.appendChild(h);
    }
    const weg = knopf(t("app.loeschen"), () => { KANAELE.splice(i, 1); zeichneKanaele(); });
    karte.appendChild(weg);
    ziel.appendChild(karte);
  });
  text($("kanalLeer"), KANAELE.length ? "" : t("einst.keine_kanaele"));
}

async function ladeEinstellungen() {
  const [allg, kanaele, mqtt, arten] = await Promise.all([
    api("/api/einstellungen/allgemein"), api("/api/einstellungen/kanaele"),
    api("/api/einstellungen/mqtt"), api("/api/einstellungen/kanalarten")]);
  $("einstSprache").value = allg.sprache;
  KANALARTEN = arten;
  KANAELE = kanaele.map((k) => ({ id: k.id, name: k.name, art: k.art, felder: { ...k.felder }, gesetzt: k.gesetzt }));
  zeichneKanaele();
  $("mqttHost").value = mqtt.host;
  $("mqttPort").value = mqtt.port;
  $("mqttBenutzer").value = mqtt.benutzer;
  $("mqttPasswort").value = "";
  $("mqttTls").checked = !!mqtt.tls;
  $("mqttCa").value = "";
  text($("mqttCaStand"), mqtt.ca_hinterlegt ? t("einst.mqtt_ca_da") : "");
  zeigeMqttStand(mqtt.stand);
  await ladeZugang();
  await ladeTotp();
  await ladeUpdate();
  ladeGithub();
  ladeSystem();
}

async function ladeSystem() {
  try {
    const d = await api("/api/system");
    const nv = (x) => x || "–";
    text($("systemStand"), t("system.stand", { dr37: nv(d.dr37), playwright: nv(d.playwright), chromium: nv(d.chromium) }));
    $("systemHinweis").classList.toggle("aus", !d.chromium_veraltet);
    if (d.chromium_veraltet) text($("systemHinweis"), t("system.veraltet", { chromium: d.chromium, stable: d.chrome_stable }));
  } catch (e) { text($("systemStand"), ""); }
}

/* ---------------------------------------------------------- Update */
let UPDATE_TIMER = null;

// Waehrend des Neustarts antwortet das Backend kurz nicht. Dann weiter
// nachfragen, statt stehen zu bleiben - bis zu 3 Minuten.
let UPDATE_FEHLVERSUCHE = 0;
function updateNachfragen() {
  ladeUpdate().then(() => { UPDATE_FEHLVERSUCHE = 0; }).catch(() => {
    if (++UPDATE_FEHLVERSUCHE < 60) UPDATE_TIMER = setTimeout(updateNachfragen, 3000);
  });
}

async function ladeUpdate() {
  const st = await api("/api/update/status");
  const zustand = st.state || "idle";
  text($("updateStatus"), t("update.zustand." + zustand, {
    installiert: st.installed_version || st.current_version || "–",
    neu: st.new_version || "–" }));
  $("btnUpdateEinspielen").hidden = zustand !== "uploaded";
  $("btnUpdateAbbrechen").hidden = zustand !== "uploaded";
  const liste = $("updateProtokoll");
  liste.replaceChildren();
  liste.hidden = !(st.log || []).length;
  (st.log || []).forEach((e) => {
    const li = document.createElement("li");
    const werte = Object.assign({}, e);
    text(li, e.t + "  " + t(e.k, werte));
    liste.appendChild(li);
  });
  clearTimeout(UPDATE_TIMER);
  if (zustand === "triggered" || zustand === "running") {
    UPDATE_TIMER = setTimeout(updateNachfragen, 3000);
  }
}

function zeigeGithub(g) {
  let meldung;
  if (g.fehler) meldung = t("update.github_fehler", { fehler: g.fehler });
  else if (g.verfuegbar) meldung = t("update.github_verfuegbar", { version: g.version });
  else if (!g.zeit) meldung = t("update.github_nie");
  else meldung = t("update.github_aktuell");
  text($("githubStatus"), meldung);
  $("btnGithubHolen").hidden = !g.verfuegbar;
  $("updateAuto").checked = !!g.auto;
}

$("updateAuto").addEventListener("change", async (e) => {
  try { zeigeGithub(await api("/api/update/github/auto", { method: "PUT", body: { auto: e.target.checked } })); }
  catch (err) { text($("updateFehler"), err.message); }
});

async function ladeGithub() {
  try { zeigeGithub(await api("/api/update/github")); } catch (e) { /* ohne Netz kein Hinweis */ }
}

$("btnGithubPruefen").addEventListener("click", async () => {
  text($("updateFehler"), "");
  try { zeigeGithub(await api("/api/update/github/pruefen", { method: "POST" })); }
  catch (e) { text($("updateFehler"), e.message); }
});

$("btnGithubHolen").addEventListener("click", async () => {
  text($("updateFehler"), "");
  $("btnGithubHolen").disabled = true;
  try {
    await api("/api/update/github/holen", { method: "POST" });
    await ladeUpdate();
  } catch (e) { text($("updateFehler"), e.message); }
  $("btnGithubHolen").disabled = false;
});

// ZIP und .sig in die Flaeche ziehen oder anklicken und beide auswaehlen.
async function updateHochladen(dateien) {
  text($("updateFehler"), "");
  const liste = Array.from(dateien || []);
  const paket = liste.find((f) => f.name.toLowerCase().endsWith(".zip"));
  const sig = liste.find((f) => f.name.toLowerCase().endsWith(".sig"));
  if (!paket) { text($("updateFehler"), t("update.paket_fehlt")); return; }
  const form = new FormData();
  form.append("paket", paket);
  if (sig) form.append("signatur", sig);
  text($("updateStatus"), t("update.wird_geprueft", { datei: paket.name }));
  try {
    await api("/api/update/upload", { method: "POST", form });
  } catch (e) { text($("updateFehler"), e.message); }
  $("updateDateien").value = "";
  await ladeUpdate();
}

const ablage = $("updateAblage");
ablage.addEventListener("click", () => $("updateDateien").click());
ablage.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("updateDateien").click(); }
});
$("updateDateien").addEventListener("change", (e) => updateHochladen(e.target.files));
["dragenter", "dragover"].forEach((art) => ablage.addEventListener(art, (e) => {
  e.preventDefault(); ablage.classList.add("ueber");
}));
["dragleave", "drop"].forEach((art) => ablage.addEventListener(art, (e) => {
  e.preventDefault(); ablage.classList.remove("ueber");
}));
ablage.addEventListener("drop", (e) => updateHochladen(e.dataTransfer.files));

$("btnUpdateEinspielen").addEventListener("click", async () => {
  text($("updateFehler"), "");
  try {
    await api("/api/update/einspielen", { method: "POST" });
    await ladeUpdate();
  } catch (e) { text($("updateFehler"), e.message); }
});

$("btnUpdateAbbrechen").addEventListener("click", async () => {
  text($("updateFehler"), "");
  try {
    await api("/api/update/abbrechen", { method: "POST" });
    await ladeUpdate();
  } catch (e) { text($("updateFehler"), e.message); }
});

$("einstSprache").addEventListener("change", async () => {
  const sprache = $("einstSprache").value;
  await api("/api/einstellungen/allgemein", { method: "PUT", body: { sprache } });
  setzeSprache(sprache);
  uebersetzeDom(document);
  ladeEinstellungen();
});

$("btnKanalNeu").addEventListener("click", () => {
  KANAELE.push({ name: t("kanal.art.pushover"), art: "pushover", felder: {}, gesetzt: [] });
  zeichneKanaele();
});

$("btnKanaeleSpeichern").addEventListener("click", async () => {
  text($("kanalFehler"), "");
  try {
    await api("/api/einstellungen/kanaele", { method: "PUT",
      body: KANAELE.map((k) => ({ id: k.id || null, name: k.name.trim() || t("kanal.art." + k.art),
                                  art: k.art, felder: k.felder })) });
    text($("kanalFehler"), t("app.gespeichert"));
    ladeEinstellungen();
  } catch (e) { text($("kanalFehler"), e.message); }
});

$("btnKanalTest").addEventListener("click", async () => {
  text($("kanalFehler"), t("einst.kanal_test_laeuft"));
  try {
    const erg = await api("/api/einstellungen/kanaele/test", { method: "POST" });
    const teile = Object.entries(erg).map(([k, r]) =>
      k + ": " + (r.ok ? t("kanal.ok") : t("kanal.fehler") + (r.grund ? " – " + r.grund : "")));
    text($("kanalFehler"), teile.length ? teile.join("\n") : t("einst.keine_kanaele"));
  } catch (e) { text($("kanalFehler"), e.message); }
});

function zeigeMqttStand(stand) {
  const z = stand && stand.zustand;
  let s = "";
  if (z === "verbunden") s = t("einst.mqtt_stand_verbunden");
  else if (z === "verbinde") s = t("einst.mqtt_stand_verbinde");
  else if (z === "fehler") s = t("einst.mqtt_stand_fehler").replace("{grund}", stand.meldung || "");
  text($("mqttStand"), s);
}

$("btnMqttSpeichern").addEventListener("click", async () => {
  const daten = { host: $("mqttHost").value.trim(), port: Number($("mqttPort").value || 1883),
                  benutzer: $("mqttBenutzer").value.trim(), tls: $("mqttTls").checked };
  if ($("mqttPasswort").value) daten.passwort = $("mqttPasswort").value;
  if ($("mqttCa").value.trim()) daten.ca_pem = $("mqttCa").value;
  try {
    await api("/api/einstellungen/mqtt", { method: "PUT", body: daten });
    alert(t("app.gespeichert"));
    setTimeout(async () => {
      try { zeigeMqttStand((await api("/api/einstellungen/mqtt")).stand); } catch (e) { /* Anzeige ist nur Beigabe */ }
    }, 3000);
  } catch (e) { alert(e.message); }
});


/* ---------------------------------------------------------- Einrichtung */
let EINRICHTUNG = { fertig: true };

async function ladeEinrichtung() {
  EINRICHTUNG = await api("/api/einrichtung");
  const liste = $("einrichtungListe");
  liste.replaceChildren();
  [["proxy", "einrichtung.proxy"], ["https", "einrichtung.https"], ["totp", "einrichtung.totp"]].forEach(([k, s]) => {
    const li = document.createElement("li");
    text(li, t(s) + ": " + (EINRICHTUNG[k] ? t("einrichtung.erledigt") : t("einrichtung.offen")));
    liste.appendChild(li);
  });
  $("einrichtungHinweis").classList.toggle("aus", EINRICHTUNG.fertig);
  $("btnArtikelNeu").disabled = !EINRICHTUNG.fertig;
  $("btnShopNeu").disabled = !EINRICHTUNG.fertig;
}

async function ladeZugang() {
  const z = await api("/api/einstellungen/zugang");
  $("zugangProxy").value = z.proxy.join(", ");
  $("zugangPflicht").checked = z.https_pflicht;
  text($("zugangStand"), t("zugang.stand", {
    von: z.anfrage_von || "–",
    art: z.anfrage_https ? t("zugang.https") : t("zugang.http") }));
}

$("btnZugangSpeichern").addEventListener("click", async () => {
  text($("zugangFehler"), "");
  const proxy = $("zugangProxy").value.split(",").map((x) => x.trim()).filter(Boolean);
  try {
    await api("/api/einstellungen/zugang", { method: "PUT", body: { proxy } });
    await ladeZugang();
    await ladeEinrichtung();
  } catch (e) { text($("zugangFehler"), e.message); }
});

$("zugangPflicht").addEventListener("change", async (e) => {
  text($("zugangFehler"), "");
  try {
    await api("/api/einstellungen/zugang", { method: "PUT", body: { https_pflicht: e.target.checked } });
  } catch (err) { text($("zugangFehler"), err.message); }
  await ladeZugang();
  await ladeEinrichtung();
});

let TOTP_VORGANG = null;

async function ladeTotp() {
  const ich = await api("/api/ich");
  text($("totpStand"), ich.totp ? t("totp.aktiv") : t("totp.inaktiv"));
  $("btnTotpStart").classList.toggle("aus", ich.totp);
  $("btnTotpAus").classList.toggle("aus", !ich.totp);
  $("totpAusFelder").classList.toggle("aus", !ich.totp);
  $("btnTotpBestaetigen").classList.add("aus");
  $("totpEinrichten").classList.add("aus");
}

$("btnTotpStart").addEventListener("click", async () => {
  text($("totpFehler"), "");
  $("totpRettung").classList.add("aus");
  try {
    const d = await api("/api/konto/totp/start", { method: "POST" });
    TOTP_VORGANG = d.vorgang;
    $("totpQr").innerHTML = d.qr_svg;   // vom eigenen Backend erzeugtes SVG ohne Text
    text($("totpGeheimnis"), d.geheimnis);
    $("totpCode").value = "";
    $("totpEinrichten").classList.remove("aus");
    $("btnTotpStart").classList.add("aus");
    $("btnTotpBestaetigen").classList.remove("aus");
    $("totpCode").focus();
  } catch (e) { text($("totpFehler"), e.message); }
});

$("btnTotpBestaetigen").addEventListener("click", async () => {
  text($("totpFehler"), "");
  try {
    const d = await api("/api/konto/totp/bestaetigen", { method: "POST",
      body: { vorgang: TOTP_VORGANG, code: $("totpCode").value } });
    TOTP_VORGANG = null;
    $("totpCodes").replaceChildren(...d.rettungscodes.map((c) => {
      const div = document.createElement("div"); text(div, c); return div;
    }));
    await ladeTotp();
    $("totpRettung").classList.remove("aus");
    await ladeEinrichtung();
  } catch (e) { text($("totpFehler"), e.message); }
});

$("btnTotpAus").addEventListener("click", async () => {
  text($("totpFehler"), "");
  try {
    await api("/api/konto/totp/aus", { method: "POST",
      body: { passwort: $("totpAusPasswort").value, code: $("totpAusCode").value } });
    $("totpAusPasswort").value = "";
    $("totpAusCode").value = "";
    $("totpRettung").classList.add("aus");
    await ladeTotp();
    await ladeEinrichtung();
  } catch (e) { text($("totpFehler"), e.message); }
});

async function ladeUpdateHinweis() {
  try {
    const g = await api("/api/update/github");
    $("updateHinweis").classList.toggle("aus", !g.verfuegbar);
    if (g.verfuegbar) text($("updateHinweis"), t("update.github_verfuegbar", { version: g.version }));
  } catch (e) { /* ohne Netz kein Hinweis */ }
}

/* ---------------------------------------------------------- Start */
async function start() {
  try {
    const ich = await api("/api/ich");
    text($("whoami"), ich.benutzer);
    const allg = await api("/api/einstellungen/allgemein");
    setzeSprache(allg.sprache);
    uebersetzeDom(document);
    await ladeEinrichtung();
    await ladeUebersicht();
    ladeUpdateHinweis();
  } catch (e) {
    /* 401 oeffnet die Anmeldung bereits */
  }
}

(function init() {
  let ansicht = "dark";
  try { ansicht = localStorage.getItem("dr37_ansicht") || "dark"; } catch (e) { /* privat */ }
  setzeAnsicht(ansicht);
  setzeSprache(ermittleSprache());
  uebersetzeDom(document);
  start();
  setInterval(() => {
    if ($("uebersicht").classList.contains("aktiv") && !document.querySelector("dialog[open]")) {
      ladeUebersicht().catch(() => {});
    }
  }, 60000);
})();
