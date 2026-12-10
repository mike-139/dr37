/*
 * DR-37 - Sprachen vollstaendig: jeder Schluessel in de und en, kein leerer
 * Text, jedes data-i18n im Markup und jedes t("...") im Skript existiert.
 *
 *   node tests/i18n-test.js
 */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const wurzel = path.join(__dirname, "..", "frontend");
let fehler = 0;
function check(label, ok, extra) {
  if (!ok) fehler++;
  console.log((ok ? "ok     " : "FEHLER ") + label + (extra ? "  -> " + extra : ""));
}

const kontext = {};
vm.createContext(kontext);
vm.runInContext(fs.readFileSync(path.join(wurzel, "i18n.js"), "utf8") + "\nthis.I18N = I18N;", kontext);
const I18N = kontext.I18N;

check("beide Sprachen vorhanden", I18N && I18N.de && I18N.en);
const de = Object.keys(I18N.de), en = Object.keys(I18N.en);
const nurDe = de.filter(k => !(k in I18N.en)), nurEn = en.filter(k => !(k in I18N.de));
check("jeder deutsche Schluessel auch englisch", nurDe.length === 0, nurDe.join(", "));
check("jeder englische Schluessel auch deutsch", nurEn.length === 0, nurEn.join(", "));
const leer = [...de.filter(k => !String(I18N.de[k]).trim()), ...en.filter(k => !String(I18N.en[k]).trim())];
check("kein leerer Text", leer.length === 0, leer.join(", "));
check("genug Schluessel, dass die Suche etwas misst", de.length >= 50, de.length + " Schluessel");

const html = fs.readFileSync(path.join(wurzel, "index.html"), "utf8");
const imMarkup = [...html.matchAll(/data-i18n(?:-title|-placeholder)?="([^"]+)"/g)].map(m => m[1]);
check("Markup verwendet Schluessel", imMarkup.length >= 20, imMarkup.length + " Stellen");
const fehltMarkup = imMarkup.filter(k => !(k in I18N.de));
check("jedes data-i18n existiert", fehltMarkup.length === 0, fehltMarkup.join(", "));

const js = ["app.js", "rezepte.js", "verlauf.js"].map(d => fs.readFileSync(path.join(wurzel, d), "utf8")).join("\n");
// Ein Schluessel mit Punkt am Ende ist ein zusammengesetzter (t("quelle." + g));
// diese Familien werden unten einzeln vollstaendig geprueft.
const imSkript = [...js.matchAll(/\bt\("([^"]+)"/g)].map(m => m[1]).filter(k => !k.endsWith("."));
check("Skript verwendet Schluessel", imSkript.length >= 20, imSkript.length + " Stellen");
const fehltSkript = imSkript.filter(k => !(k in I18N.de));
check("jedes t(...) im Skript existiert", fehltSkript.length === 0, [...new Set(fehltSkript)].join(", "));

const familien = {
  "quelle.": ["neu", "ok", "signal_fehlt", "abruf_fehler"],
  "treffer.": ["wieder_verfuegbar", "kaufknopf_aktiv", "preis_unter", "preisfall"],
  "shop.": ["direkt", "browser"],
  "kauf_status.": ["laeuft", "ausgeloest", "beendet", "fehler"],
  "kauf_ausloeser.": ["hand", "automatik"],
};
const fehltFamilie = [];
for (const [vorsatz, namen] of Object.entries(familien)) {
  check("Familie " + vorsatz + " wird im Skript verwendet", js.includes('t("' + vorsatz + '" +'));
  for (const n of namen) if (!((vorsatz + n) in I18N.de)) fehltFamilie.push(vorsatz + n);
}
check("jede zusammengesetzte Familie vollstaendig", fehltFamilie.length === 0, fehltFamilie.join(", "));

console.log("\nFehler: " + fehler);
process.exit(fehler ? 1 : 0);
