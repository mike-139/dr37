#!/usr/bin/env python3
"""
DR-37 - Werkzeuge fuer die Kommandozeile auf der VM.

    venv/bin/python backend/werkzeug.py erstes-konto
        Legt das Konto 'admin' mit Zufallspasswort an, falls keins besteht,
        und gibt das Passwort einmal aus.

    venv/bin/python backend/werkzeug.py passwort-setzen <benutzer>
        Setzt Benutzer und Passwort neu (Passwort wird abgefragt). Der
        zweite Faktor bleibt bestehen.

    venv/bin/python backend/werkzeug.py zweiten-faktor-zuruecksetzen
        Fuer den Notfall: Telefon und Rettungscodes verloren. Danach in den
        Einstellungen neu einrichten; bis dahin sind Shops gesperrt.

    venv/bin/python backend/werkzeug.py https-aus
        Fuer den Notfall: HTTPS-Pflicht abschalten, z. B. wenn der Proxy
        wechselt oder das Zertifikat nicht mehr passt. Danach ist DR-37
        wieder ueber http:// im LAN erreichbar.
"""
import getpass
import sys

import einstellungen  # noqa: F401  Tabellen registrieren
import konto
import models
from sqlalchemy import select


def main() -> int:
    models.anlegen()
    befehl = sys.argv[1] if len(sys.argv) > 1 else ""
    if befehl == "erstes-konto":
        pw = konto.erstes_konto("admin")
        if pw is None:
            print("Konto besteht bereits - nichts geaendert.")
        else:
            print(f"Benutzer: admin\nPasswort: {pw}\nBitte notieren. Wird nicht noch einmal angezeigt.")
        return 0
    if befehl == "passwort-setzen" and len(sys.argv) == 3:
        pw = getpass.getpass("Neues Passwort: ")
        if len(pw) < 12 or pw != getpass.getpass("Wiederholen: "):
            print("Abgebrochen: mindestens 12 Zeichen, beide Eingaben gleich.")
            return 1
        konto.anlegen(sys.argv[2], pw)
        print("Gesetzt.")
        return 0
    if befehl == "zweiten-faktor-zuruecksetzen":
        with models.sitzung() as s:
            k = s.scalars(select(konto.Konto)).first()
            if k:
                k.totp_aktiv, k.totp_geheim, k.rettung = False, None, "[]"
                s.commit()
        print("Zweiter Faktor zurueckgesetzt.")
        return 0
    if befehl == "https-aus":
        import zugang
        einstellungen.schreiben(zugang.PFLICHT, False)
        print("HTTPS-Pflicht abgeschaltet. Shops und Artikel bleiben gesperrt, bis sie wieder an ist.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
