# Werkzeuge für den Herausgeber

Dieses Verzeichnis gehört **nicht** ins Auslieferungspaket;
`build_release.py` nimmt `tools/` nie mit. Alles hier läuft auf dem
eigenen Rechner, nicht auf dem DR-37-Server.

Voraussetzung: Python 3 mit `cryptography` (`pip install cryptography`).
In Git Bash Schrägstriche verwenden (`tools/...`), nicht `tools\...`.
Scheitert dort die Passphrase-Abfrage mit „es sitzt niemand an der
Tastatur", `winpty` voranstellen oder PowerShell nehmen.

## Schlüsselpaar

| privat (bleibt beim Herausgeber) | öffentlich (im Repository) | erlaubt |
|---|---|---|
| `~/.dr37/release-privat.pem` | `backend/release_key.pub` | Update-Pakete signieren |

Der private Schlüssel liegt von Anfang an verschlüsselt (scrypt-abgeleitete
Passphrase, siehe `schluessel.py`). Der öffentliche Teil kann nur prüfen,
nicht erzeugen. Wer DR-37 selbst baut, legt mit `--init` ein eigenes Paar
an und ersetzt `backend/release_key.pub` in seiner Installation.

## Einmalig

```
python tools/release-signieren.py --init
```

Danach `backend/release_key.pub` einchecken.
Ein zweiter Aufruf von `--init` wird abgelehnt.

## Sichern - vor dem ersten Paket

An drei Orten in unterschiedlicher Form:

1. Passwortmanager, als sichere Notiz, mit Passphrase
2. Papier: `--sicherung` gibt den Schlüssel entschlüsselt mit Prüfsumme aus.
   Das Terminalfenster danach schließen.
3. Verschlüsselt außer Haus

Nicht auf dem DR-37-Server, nicht im Homelab-Backup, nie in ein
Git-Repository. Die Papiersicherung prüfen:

```
python tools/release-signieren.py --sicherung-pruefen release-sicherung.txt
```

Ob die notierte Passphrase stimmt:

```
python tools/release-signieren.py --schluessel-pruefen
```

Passphrase wechseln: `--verschluesseln` (fragt die alte, zweimal die neue,
ersetzt erst nach erfolgreicher Gegenprobe).

## Update-Pakete

```
python build_release.py
```

Baut `dist/dr37_v<VERSION>.zip` aus den eingecheckten Dateien und
signiert es (eine Passphrase-Abfrage). Nachsignieren oder prüfen:

```
python tools/release-signieren.py dist/dr37_v0.1.0.zip
python tools/release-signieren.py --pruefen dist/dr37_v0.1.0.zip
```

Für GitHub Releases `.zip` und `.zip.sig` als Assets anhängen.
