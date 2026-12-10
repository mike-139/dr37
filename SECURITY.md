# Sicherheit

## Schwachstelle melden

Bitte **nicht** als öffentliches Issue. Nutze auf GitHub unter *Security →
Report a vulnerability* (Private Vulnerability Reporting) dieses Repositorys.
Schreib dazu, welche Version betroffen ist und wie sich das Problem
nachvollziehen lässt. Eine Rückmeldung gibt es so schnell wie möglich; DR-37
ist ein Hobbyprojekt ohne Garantie.

## Unterstützte Versionen

Nur das jeweils neueste Release bekommt Sicherheitskorrekturen.

## Was DR-37 selbst absichert

* Abrufe nur zu öffentlichen Adressen (Schutz vor Zugriffen aufs Heimnetz).
* Artikeladressen müssen zum Shop gehören, nur `https://`.
* Anmeldung mit scrypt-Passwort, Drosselung in der Datenbank, optional zweiter Faktor (TOTP).
* Sitzungen: `HttpOnly`, `SameSite=Strict`, bei HTTPS `__Host-`-Cookie, Leerlauf-Ablauf.
* Zugangsdaten verschlüsselt (Fernet, Schlüssel per HKDF aus `DR37_SECRET_KEY`).
* Content-Security-Policy ohne Inline-Skripte und Inline-Styles, HSTS bei HTTPS.
* Updates nur mit gültiger Ed25519-Signatur.
* Abhängigkeiten mit Prüfsummen, `pip-audit` in CI.

## Was nicht in der Hand von DR-37 liegt

* Das Betriebssystem der VM, die Firewall und der Reverse Proxy.
* Der mitgelieferte Chromium (siehe Hinweis unter *Einstellungen → Bausteine*).
* Ein Restrisiko beim Schutz vor Zugriffen aufs Heimnetz: Zwischen Namensauflösung
  und Verbindung liegt ein kurzes Zeitfenster (DNS-Rebinding).
