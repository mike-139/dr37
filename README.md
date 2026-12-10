<img src="docs/logo.png" width="200" alt="DR-37">

# DR-37 — Drop Runner

**Preis und Verfügbarkeit beliebiger Online-Shops beobachten, melden – und auf Wunsch in den Warenkorb legen oder kaufen. Selbst gehostet.**

[![Buy me a coffee](docs/kaffee.svg)](https://buymeacoffee.com/mike139)

> Unabhängiges Projekt. Keine Verbindung zu einem Shop, Shopsystem oder
> Zahlungsdienst, von keinem davon geprüft, unterstützt oder herausgegeben.

DR-37 läuft auf einer eigenen kleinen VM, ruft die Produktseiten in einstellbaren
Abständen ab und meldet, wenn ein Artikel wieder verfügbar ist, unter eine
Preisgrenze fällt oder deutlich günstiger wird – per Pushover, ntfy, Telegram,
E-Mail oder an Home Assistant (MQTT). Für Shops mit Kundenkonto lässt sich der
Weg durch den Shop einmal aufzeichnen; DR-37 spielt ihn dann selbst ab.

## Bitte vorher lesen

**Du benutzt DR-37 auf eigene Verantwortung.** Die Software kann in deinem
Namen Artikel in Warenkörbe legen und verbindliche Bestellungen auslösen.

**Keine Haftung, keine Garantie.** Weder für die Funktion noch für Fehler und
deren Folgen, insbesondere nicht für:

* Fehlkäufe, Doppelkäufe oder Käufe zu einem anderen Preis als erwartet,
* Artikel, die bereits im Warenkorb deines Kundenkontos lagen und mitbestellt
  werden – DR-37 sieht den Warenkorb nicht und leert ihn nicht,
* Warenkörbe, die nach einem Lauf nicht geleert sind,
* falsch erkannte Preise oder Verfügbarkeiten,
* verpasste, verspätete oder doppelte Meldungen,
* Kosten, Gebühren, Sperren von Kundenkonten oder sonstige Nachteile.

Keine Gewährleistung, keine Zusicherung irgendeiner Eigenschaft. Siehe auch
Abschnitte 15 und 16 der Lizenz.

**Die Nutzungsbedingungen der Shops sind deine Sache.** Viele Shops untersagen
automatisierte Zugriffe oder Bestellungen. Ob du DR-37 bei einem Shop
einsetzen darfst, prüfst du selbst. DR-37 bringt keine Shops mit und nennt
keine.

**Du musst die AGB der Shops einhalten.** Beim Anlegen eines Shops musst du
bestätigen, dass du dessen AGB und Nutzungsbedingungen gelesen hast und selbst
dafür verantwortlich bist, sie einzuhalten. Ohne diesen Haken speichert DR-37
den Shop nicht.

**Sicherheitsprüfungen werden nicht umgangen.** Zeigt ein Shop oder
Zahlungsdienst eine Prüfung (Bilderrätsel o. Ä.), bricht der Ablauf ab und
meldet sich. Zahlungen mit PayPal funktionieren deshalb nicht automatisch;
geeignet sind Vorkasse oder eine im Shop-Konto hinterlegte Karte mit Freigabe
in der Banking-App.

**Ob eine Bestellung wirklich durch ist, prüfst du im Shop.** DR-37 meldet,
dass der Kaufknopf gedrückt wurde, und die letzte Seite danach – mehr nicht.

## Was es kann

* **Messen** aus den Produktdaten der Seite (JSON-LD, Microdata), über bekannte
  Shopsysteme oder über eigene CSS-Selektoren; wahlweise per Browser für Seiten,
  die erst per JavaScript laden.
* **Regeln:** wieder verfügbar, Kaufknopf aktiv, unter Preisgrenze, Preisfall
  um X %.
* **Meldungen** über Pushover, ntfy, Telegram, E-Mail oder jede
  Apprise-Adresse; dazu Home Assistant per MQTT mit einem Gerät je Artikel.
* **Rezepte:** den Weg durch den Shop in der Weboberfläche aufzeichnen
  (Klicks, Eingaben, Login aus dem verschlüsselten Tresor). Ende wahlweise
  „Warenkorb fertig“ oder Kaufknopf.
* **Modi je Artikel:** nur melden, melden und in den Warenkorb legen, melden
  und kaufen. Mit Notaus, Stückzahl- und Tageslimit.
* **Preisverlauf** je Artikel.
* **Zugang** nur über HTTPS hinter einem Reverse Proxy, optional mit
  Zwei-Faktor-Anmeldung; signierte Updates mit automatischem Zurückrollen.

## Installation

Auf einer frischen Debian-13-VM, als root.

### 1. Dateien nach /opt/dr37

```
git clone https://github.com/mike-139/dr37.git /opt/dr37
```

### 2. Installieren

```
bash /opt/dr37/setup.sh
```

Das Skript installiert Python, Chromium und den Dienst, legt den
Schlüssel an und gibt das Startpasswort für `admin` **einmal** aus.

Wer den Dienst nur über einen Reverse Proxy auf demselben Rechner
erreichbar machen will: `DR37_HOST=127.0.0.1 bash /opt/dr37/setup.sh`.
Ohne Angabe bindet DR-37 an alle Adressen.

### 3. Reverse Proxy (NPM)

Neuer Proxy Host in Nginx Proxy Manager:

| Feld | Wert |
| --- | --- |
| Domain | die gewünschte Adresse |
| Forward | `http://<IP der VM>:8090` |
| SSL | Zertifikat anfordern, *Force SSL* an |

Port 8090 sollte nur für den Reverse Proxy erreichbar sein (Firewall der VM
oder des Netzes). Das Betriebssystem der VM hältst du selbst aktuell
(`apt update && apt upgrade`); DR-37 kümmert sich nur um sich selbst.

### 4. Zugang und zweiter Faktor

Shops und Artikel lassen sich erst anlegen, wenn die ersten beiden Punkte
unter *Einstellungen* erledigt sind; der dritte ist optional, aber empfohlen:

1. **Zugang:** im LAN über `http://<IP der VM>:8090` anmelden und die IP
   des Reverse Proxys eintragen.
2. Die Seite über die `https://`-Adresse öffnen und die **HTTPS-Pflicht**
   einschalten. Ab dann ist DR-37 nur noch über HTTPS erreichbar.
3. **Zwei-Faktor-Anmeldung** (optional) mit einer Authenticator-App einrichten und
   die Wiederherstellungscodes sicher aufbewahren.

### 5. Home Assistant

Unter *Einstellungen → Home Assistant (MQTT)* Broker, Benutzer und
Passwort eintragen. Home Assistant legt die Geräte selbst an.

## Wenn du dich aussperrst

HTTPS-Pflicht abschalten (Proxy oder Zertifikat gewechselt), auf der VM als root:

```
cd /opt/dr37/backend && set -a && . /etc/dr37/backend.env && set +a && runuser -u dr37 -- env DR37_SECRET_KEY="$DR37_SECRET_KEY" DR37_DB=sqlite:////opt/dr37/data/dr37.db DR37_DATA=/opt/dr37/data /opt/dr37/venv/bin/python werkzeug.py https-aus
```

Zweiten Faktor zurücksetzen (Telefon und Codes verloren), auf der VM als root:

```
cd /opt/dr37/backend && set -a && . /etc/dr37/backend.env && set +a && runuser -u dr37 -- env DR37_SECRET_KEY="$DR37_SECRET_KEY" DR37_DB=sqlite:////opt/dr37/data/dr37.db DR37_DATA=/opt/dr37/data /opt/dr37/venv/bin/python werkzeug.py zweiten-faktor-zuruecksetzen
```

## Updates

DR-37 prüft auf Wunsch täglich die Releases dieses Repositorys und spielt
ein neues, signiertes Paket auf Knopfdruck ein. Von Hand geht es auch:
unter Einstellungen > Update das Paket `dr37_v<Fassung>.zip` und die
Signatur `dr37_v<Fassung>.zip.sig` hochladen, dann "Einspielen". Der
Dienst `dr37-watcher` sichert den bisherigen Stand, tauscht den Code,
startet neu und spielt die Sicherung zurueck, wenn die neue Fassung nicht
antwortet. Daten (`data/`) und Schluessel bleiben unberuehrt.

Ohne hinterlegten Signaturschluessel (`backend/release_key.pub`) wird kein
Paket eingespielt. Wer selbst aus dem Quelltext baut, kann unsignierte
Pakete auf dem Server ausdruecklich erlauben:
`touch /opt/dr37/state/allow_unsigned`.

Ein aelteres Paket wird abgewiesen. Gewollt zurueckstufen geht nur mit
einer einmaligen Freigabe auf dem Server: `touch /opt/dr37/state/allow_downgrade`.

## Sicherheit

* Alle Abrufe laufen nur zu öffentlichen Adressen. Router, NAS, Home Assistant
  und andere Geräte im Heimnetz sind für DR-37 gesperrt (auch über
  Weiterleitungen und im Browser). Artikeladressen müssen zum Rechnernamen des
  Shops passen, Adressen müssen mit `https://` beginnen.
* Anmeldung: Passwort mindestens 12 Zeichen, gedrosselte Fehlversuche (auch
  nach einem Neustart), Sitzungen enden nach 60 Minuten Leerlauf. Anmeldungen,
  Fehlversuche, Updates und Käufe von Hand stehen im Journal:
  `journalctl -u dr37-backend | grep SICHERHEIT`.
* Zugangsdaten liegen verschlüsselt in der Datenbank; der Schlüssel
  `/opt/dr37/data/secret.key` gehört in ein eigenes Backup. Ohne ihn sind die
  gespeicherten Zugangsdaten nicht lesbar.
* Abhängigkeiten haben feste Versionen mit Prüfsummen und werden in CI auf
  bekannte Schwachstellen geprüft.
* **Chromium** kommt mit Playwright und führt fremde Seiten aus. Unter
  *Einstellungen → Bausteine* siehst du die Version; ist Chrome inzwischen
  neuer, erscheint dort ein Hinweis. Neuere Browser-Versionen kommen mit
  einem DR-37-Update.
* Meldung von Schwachstellen: siehe [SECURITY.md](SECURITY.md).

## Datensicherung

| Datei | Hinweis |
| --- | --- |
| `/opt/dr37/db_backups/` | täglich, sieben Stände |
| `/opt/dr37/data/secret.key` | **nicht** im selben Backup-Ziel wie die Datenbank |

Ein Backup der ganzen VM enthält beides. Das Proxmox-Backup dieser VM
daher verschlüsseln.

## Tests

```
bash run-tests.sh
```

## Unterstützen

DR-37 ist kostenlos. Wer die Arbeit daran unterstützen möchte:

[![Buy me a coffee](docs/kaffee.svg)](https://buymeacoffee.com/mike139)

## Lizenz

GNU Affero General Public License v3.0 oder später, siehe [`LICENSE`](LICENSE).
Wer DR-37 verändert weitergibt oder für andere über ein Netzwerk betreibt, muss
den geänderten Quelltext unter derselben Lizenz zugänglich machen.
