/* DR-37 - Kauf-Rezepte: Liste je Shop, Aufzeichnung, Test- und Kauflauf. */
"use strict";

let rezeptShop = null;
let aufnahmeTakt = null;
let laufTakt = null;

function schrittText(s) {
  const fenster = s.fenster ? t("rezept.fenster", { nr: s.fenster + 1 }) + " " : "";
  const ziel = s.text ? `"${s.text}"` : (s.selektor || "");
  switch (s.aktion) {
    case "start": return t("rezept.s_start");
    case "klick": return fenster + t("rezept.s_klick", { ziel });
    case "eingabe": return fenster + t("rezept.s_eingabe", { wert: s.wert || "" });
    case "tresor": return fenster + t("rezept.s_tresor", {
      was: t(s.feld === "passwort" ? "rezept.feld_passwort" : "rezept.feld_benutzer") });
    case "taste": return fenster + t("rezept.s_taste", { taste: s.taste });
    case "kaufen": return fenster + t("rezept.s_kaufen", { ziel });
    case "warenkorb": return fenster + t("rezept.s_warenkorb");
    default: return s.aktion;
  }
}

/* ---------------------------------------------------------- Liste je Shop */
async function oeffneRezepte(shop) {
  rezeptShop = shop;
  text($("rezepteTitel"), t("rezept.titel_shop", { shop: shop.name }));
  text($("rezepteFehler"), "");
  const auswahl = $("rezeptArtikel");
  auswahl.replaceChildren();
  const leer = document.createElement("option"); leer.value = ""; text(leer, "–"); auswahl.appendChild(leer);
  let artikel = [];
  try { artikel = (await api("/api/artikel")).filter((a) => a.shop_id === shop.id); } catch (e) { /* leer */ }
  artikel.forEach((a) => {
    const o = document.createElement("option"); o.value = a.url; text(o, a.name); auswahl.appendChild(o);
  });
  const testWahl = $("rezeptTestArtikel");
  testWahl.replaceChildren();
  const keiner = document.createElement("option"); keiner.value = ""; text(keiner, t("rezept.test_artikel_keiner")); testWahl.appendChild(keiner);
  artikel.forEach((a) => {
    const o = document.createElement("option"); o.value = String(a.id); text(o, a.name); testWahl.appendChild(o);
  });
  $("rezeptStartUrl").value = artikel.length ? artikel[0].url : shop.basis_url;
  await zeichneRezepte();
  $("rezepteDialog").showModal();
}

async function zeichneRezepte() {
  const liste = $("rezeptListe");
  liste.replaceChildren();
  const rezepte = await api(`/api/shops/${rezeptShop.id}/rezepte`);
  if (!rezepte.length) {
    const tr = document.createElement("tr");
    const td = zelle(tr, t("rezept.leer")); td.colSpan = 4; td.className = "leer";
    liste.appendChild(tr);
    return;
  }
  rezepte.forEach((r) => {
    const tr = document.createElement("tr");
    zelle(tr, r.name + " · " + t(r.ziel === "warenkorb" ? "rezept.ziel_warenkorb" : "rezept.ziel_kaufen"));
    zelle(tr, String(r.schritte));
    zelle(tr, r.test_ok == null ? t("rezept.ungetestet")
      : (r.test_ok ? t("rezept.test_ok") : t("rezept.test_fehler")) + " · " + zeitText(r.test_am));
    const aktionen = document.createElement("div");
    aktionen.className = "zeile-aktionen";
    aktionen.appendChild(knopf(t(r.ziel === "warenkorb" ? "rezept.ausprobieren" : "rezept.testlauf"), () => starteLauf(r)));
    aktionen.appendChild(knopf(t("rezept.ansehen"), () => zeigeRezept(r)));
    aktionen.appendChild(knopf(t("app.loeschen"), async () => {
      if (!confirm(t("rezept.loeschen_frage", { name: r.name }))) return;
      await api(`/api/rezepte/${r.id}`, { method: "DELETE" });
      zeichneRezepte();
    }));
    zelle(tr, aktionen);
    liste.appendChild(tr);
  });
}

$("rezeptArtikel").addEventListener("change", () => {
  if ($("rezeptArtikel").value) $("rezeptStartUrl").value = $("rezeptArtikel").value;
});
$("rezepteSchliessen").addEventListener("click", () => $("rezepteDialog").close());

/* ---------------------------------------------------------- Aufnahme */
function zeichneAufnahme(stand) {
  text($("aufnahmeUrl"), (stand.fenster ? t("rezept.fenster", { nr: stand.fenster + 1 }) + " · " : "") + stand.url);
  const ol = $("aufnahmeSchritte");
  ol.replaceChildren();
  stand.schritte.forEach((s) => {
    const li = document.createElement("li"); text(li, schrittText(s)); ol.appendChild(li);
  });
  ol.scrollTop = ol.scrollHeight;
}

function neuesBild() {
  const img = $("aufnahmeBild");
  img.src = "/api/aufnahme/bild?t=" + Date.now();
}

async function aufnahmeAktion(pfad, body) {
  text($("aufnahmeFehler"), "");
  try {
    const stand = await api(pfad, { method: "POST", body: body || {} });
    zeichneAufnahme(stand);
    neuesBild();
    return stand;
  } catch (e) { text($("aufnahmeFehler"), e.message); return null; }
}

$("rezeptAufnehmen").addEventListener("click", async () => {
  const url = $("rezeptStartUrl").value.trim();
  text($("rezepteFehler"), t("rezept.startet"));
  try {
    const stand = await api(`/api/shops/${rezeptShop.id}/aufnahme`, { method: "POST", body: { url } });
    text($("rezepteFehler"), "");
    $("aufnahmeName").value = rezeptShop.name;
    $("aufnahmeKaufknopf").checked = false;
    $("aufnahmeText").value = "";
    text($("aufnahmeFehler"), "");
    zeichneAufnahme(stand);
    neuesBild();
    $("aufnahmeDialog").showModal();
    clearInterval(aufnahmeTakt);
    aufnahmeTakt = setInterval(() => { if ($("aufnahmeDialog").open) neuesBild(); }, 1500);
  } catch (e) { text($("rezepteFehler"), e.message); }
});

$("aufnahmeBild").addEventListener("click", async (ev) => {
  const img = ev.currentTarget;
  const x = ev.offsetX * img.naturalWidth / img.clientWidth;
  const y = ev.offsetY * img.naturalHeight / img.clientHeight;
  const kauf = $("aufnahmeKaufknopf").checked;
  const stand = await aufnahmeAktion("/api/aufnahme/klick", { x, y, kaufknopf: kauf });
  if (stand && kauf) {
    $("aufnahmeKaufknopf").checked = false;
    text($("aufnahmeFehler"), t("rezept.kaufknopf_gemerkt"));
  }
});

$("aufnahmeHoch").addEventListener("click", () => aufnahmeAktion("/api/aufnahme/scrollen", { dy: -500 }));
$("aufnahmeRunter").addEventListener("click", () => aufnahmeAktion("/api/aufnahme/scrollen", { dy: 500 }));
$("aufnahmeTippen").addEventListener("click", async () => {
  if (await aufnahmeAktion("/api/aufnahme/tippen", { text: $("aufnahmeText").value })) $("aufnahmeText").value = "";
});
$("aufnahmeText").addEventListener("keydown", (ev) => { if (ev.key === "Enter") $("aufnahmeTippen").click(); });
$("aufnahmeEnter").addEventListener("click", () => aufnahmeAktion("/api/aufnahme/taste", { taste: "Enter" }));
$("aufnahmeTab").addEventListener("click", () => aufnahmeAktion("/api/aufnahme/taste", { taste: "Tab" }));
$("aufnahmeBenutzer").addEventListener("click", () =>
  aufnahmeAktion("/api/aufnahme/tresor", { quelle: "shop", feld: "benutzer" }));
$("aufnahmePasswort").addEventListener("click", () =>
  aufnahmeAktion("/api/aufnahme/tresor", { quelle: "shop", feld: "passwort" }));
$("aufnahmeWarenkorb").addEventListener("click", async () => {
  if (await aufnahmeAktion("/api/aufnahme/warenkorb")) text($("aufnahmeFehler"), t("rezept.warenkorb_gemerkt"));
});
$("aufnahmeZurueck").addEventListener("click", () => aufnahmeAktion("/api/aufnahme/zuruecknehmen"));

function aufnahmeZu() {
  clearInterval(aufnahmeTakt);
  $("aufnahmeDialog").close();
}

$("aufnahmeAbbrechen").addEventListener("click", async () => {
  try { await api("/api/aufnahme", { method: "DELETE" }); } catch (e) { /* schon zu */ }
  aufnahmeZu();
});
$("aufnahmeDialog").addEventListener("cancel", (ev) => { ev.preventDefault(); });

$("aufnahmeSpeichern").addEventListener("click", async () => {
  text($("aufnahmeFehler"), "");
  try {
    await api("/api/aufnahme/speichern", { method: "POST", body: { name: $("aufnahmeName").value.trim() } });
    aufnahmeZu();
    zeichneRezepte();
  } catch (e) { text($("aufnahmeFehler"), e.message); }
});

/* ---------------------------------------------------------- Ansehen */
async function zeigeRezept(r) {
  const voll = await api(`/api/rezepte/${r.id}`);
  text($("laufTitel"), voll.name);
  text($("laufStatus"), t("rezept.optional_hinweis"));
  text($("laufFehler"), "");
  const ol = $("laufSchritte");
  ol.replaceChildren();
  voll.schritte.forEach((s, i) => {
    const li = document.createElement("li");
    const zeile = document.createElement("div"); zeile.className = "schritt-zeile";
    const sp = document.createElement("span"); text(sp, schrittText(s)); zeile.appendChild(sp);
    if (s.aktion !== "start" && s.aktion !== "kaufen") {
      const l = document.createElement("label"); l.className = "check"; l.style.alignItems = "center";
      const cb = document.createElement("input"); cb.type = "checkbox"; cb.style.width = "auto"; cb.checked = !!s.optional;
      const lt = document.createElement("span"); text(lt, t("rezept.optional"));
      cb.addEventListener("change", async () => {
        voll.schritte[i].optional = cb.checked;
        try { await api(`/api/rezepte/${r.id}`, { method: "PUT", body: { name: voll.name, schritte: voll.schritte } }); }
        catch (e) { text($("laufFehler"), e.message); }
      });
      l.appendChild(cb); l.appendChild(lt); zeile.appendChild(l);
      zeile.appendChild(knopf(t("app.loeschen"), async () => {
        voll.schritte.splice(i, 1);
        try {
          await api(`/api/rezepte/${r.id}`, { method: "PUT", body: { name: voll.name, schritte: voll.schritte } });
          zeigeRezept(r);
        } catch (e) { text($("laufFehler"), e.message); }
      }));
    }
    li.appendChild(zeile);
    ol.appendChild(li);
  });
  if (!$("laufDialog").open) $("laufDialog").showModal();
}

/* ---------------------------------------------------------- Laeufe */
async function starteLauf(r) {
  const voll = await api(`/api/rezepte/${r.id}`);
  const warenkorb = voll.schritte[voll.schritte.length - 1].aktion === "warenkorb";
  try {
    const artikelId = $("rezeptTestArtikel").value;
    await api(`/api/rezepte/${r.id}/test`, { method: "POST", body: artikelId ? { artikel_id: Number(artikelId) } : {} });
  } catch (e) { text($("rezepteFehler"), e.message); return; }
  text($("laufTitel"), t(warenkorb ? "rezept.ausprobieren" : "rezept.testlauf") + ": " + r.name);
  text($("laufFehler"), "");
  $("laufSchritte").replaceChildren();
  if (!$("laufDialog").open) $("laufDialog").showModal();
  clearInterval(laufTakt);
  const zeichne = async () => {
    let lauf;
    try { lauf = await api(`/api/rezepte/${r.id}/lauf`); } catch (e) { return; }
    text($("laufStatus"), lauf.status === "laeuft" ? t("rezept.laeuft", { nr: lauf.schritt + 1, von: voll.schritte.length })
      : lauf.status === "ok" ? (warenkorb ? t("rezept.warenkorb_ok") : t("rezept.lauf_ok"))
      : t("rezept.lauf_fehler"));
    text($("laufFehler"), lauf.meldung || "");
    const ol = $("laufSchritte");
    ol.replaceChildren();
    voll.schritte.forEach((s, i) => {
      if (i > lauf.schritt && lauf.status === "laeuft") return;
      const li = document.createElement("li");
      text(li, schrittText(s));
      if (lauf.status === "fehler" && i === lauf.schritt) li.className = "fehler";
      if (lauf.bilder.includes(i)) {
        const img = document.createElement("img");
        img.src = `/api/rezepte/${r.id}/lauf/bild/${i}?t=${lauf.bilder.length}`;
        img.alt = "";
        li.appendChild(img);
      }
      if (lauf.status === "fehler" && i === lauf.schritt && lauf.fehlerbild) {
        const img = document.createElement("img");
        img.src = `/api/rezepte/${r.id}/lauf/bild/fehler?t=${Date.now()}`;
        img.alt = "";
        li.appendChild(img);
      }
      ol.appendChild(li);
    });
    if (lauf.status !== "laeuft") { clearInterval(laufTakt); zeichneRezepte(); }
  };
  laufTakt = setInterval(zeichne, 1500);
  zeichne();
}

$("laufSchliessen").addEventListener("click", () => { clearInterval(laufTakt); $("laufDialog").close(); });

/* ---------------------------------------------------------- Kauf-Einstellungen */
async function ladeKauf() {
  try {
    const k = await api("/api/einstellungen/kauf");
    $("kaufNotaus").checked = k.notaus;
    $("kaufTageslimitArt").value = k.tageslimit_art;
    $("kaufTageslimitWert").value = k.tageslimit_wert || "";
    text($("kaufFehler"), "");
  } catch (e) { /* nicht angemeldet */ }
}

$("btnKaufSpeichern").addEventListener("click", async () => {
  try {
    await api("/api/einstellungen/kauf", { method: "PUT", body: {
      notaus: $("kaufNotaus").checked, tageslimit_art: $("kaufTageslimitArt").value,
      tageslimit_wert: $("kaufTageslimitWert").value.trim() || null } });
    text($("kaufFehler"), t("app.gespeichert"));
  } catch (e) { text($("kaufFehler"), e.message); }
});
document.querySelector('nav button[data-seite="einstellungen"]').addEventListener("click", ladeKauf);
