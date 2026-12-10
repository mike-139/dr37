#!/bin/bash
# =====================================================================
# DR-37 - Erstinstallation (Debian 13)
#
#   bash setup.sh
#
# Das Backend lauscht im LAN auf Port 8090 (HTTP). HTTPS macht ein
# Reverse Proxy davor (NPM). Dessen Adresse und die HTTPS-Pflicht werden
# nach der Installation in der Oberflaeche eingetragen (Einstellungen >
# Zugang) - erst danach lassen sich Shops anlegen.
#
# Mehrfach ausfuehrbar. Bestehende Schluessel und Daten bleiben erhalten.
# =====================================================================
set -euo pipefail

BASE="${DR37_BASE:-/opt/dr37}"
PORT="${DR37_PORT:-8090}"
# Adresse, an die der Dienst bindet. 0.0.0.0 = im ganzen LAN erreichbar. Mit einem
# Reverse Proxy auf demselben Rechner reicht DR37_HOST=127.0.0.1; sonst die Adresse
# der VM, und Port $PORT per Firewall nur fuer den Proxy freigeben.
HOST="${DR37_HOST:-0.0.0.0}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Bitte als root ausfuehren."
  exit 1
fi

if [ ! -f "$BASE/backend/main.py" ]; then
  echo "!!! Projektdateien fehlen unter $BASE"
  echo "    Vorgehen: Paket nach $BASE entpacken oder das Repository dorthin klonen,"
  echo "    dann: bash $BASE/setup.sh"
  exit 1
fi

# ---------------------------------------------------------------------
# Pakete
# ---------------------------------------------------------------------
# python3-cryptography braucht der Update-Watcher: er laeuft mit dem
# System-Python, damit er auch dann zurueckrollen kann, wenn ein
# misslungenes Update das venv zerlegt hat.
echo ">>> Pakete installieren"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
  python3 python3-venv python3-pip python3-cryptography openssl ca-certificates sqlite3 unzip curl

# ---------------------------------------------------------------------
# Benutzer und Verzeichnisse
# ---------------------------------------------------------------------
echo ">>> Benutzer und Verzeichnisse"
id -u dr37 >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin -d "$BASE" dr37
mkdir -p "$BASE"/{data,data/update,update_backups,state,db_backups}

# ---------------------------------------------------------------------
# Virtualenv und Browser
# ---------------------------------------------------------------------
echo ">>> Virtualenv"
[ -d "$BASE/venv" ] || python3 -m venv "$BASE/venv"
# Abhaengigkeiten mit festen Versionen und Pruefsummen (backend/requirements.txt).
"$BASE/venv/bin/pip" install -q -r "$BASE/backend/requirements.txt"

# Chromium fuer Shops, die ihre Seiten erst per JavaScript fuellen. Liegt
# unter $BASE/browser, damit der Dienstbenutzer ihn findet (sein Heim-
# verzeichnis ist schreibgeschuetzt).
echo ">>> Browser"
export PLAYWRIGHT_BROWSERS_PATH="$BASE/browser"
"$BASE/venv/bin/python" -m playwright install --with-deps chromium

# ---------------------------------------------------------------------
# Schluessel - ein bestehender wird nie ueberschrieben
# ---------------------------------------------------------------------
echo ">>> Schluessel"
if [ -f "$BASE/data/secret.key" ]; then
  SECRET_KEY=$(cat "$BASE/data/secret.key")
  echo "    Vorhandener Schluessel wird weiterverwendet."
else
  SECRET_KEY=$(openssl rand -base64 48)
  # Erst leer und eng anlegen, dann fuellen - sonst stuende der Schluessel
  # einen Moment lang mit 644 auf der Platte.
  umask 177
  : > "$BASE/data/secret.key"
  umask 022
  echo "$SECRET_KEY" > "$BASE/data/secret.key"
  chmod 600 "$BASE/data/secret.key"
fi

# Alles gehoert root, nur die Daten gehoeren dr37. Der Watcher laeuft als
# root und fuehrt Dateien aus $BASE aus - gehoerten sie dr37, waere das
# ein Weg nach root.
chown -R root:root "$BASE"
chown -R dr37:dr37 "$BASE/data"
chmod 700 "$BASE/data"
chmod 755 "$BASE/state"
chmod 700 "$BASE/db_backups"

# ---------------------------------------------------------------------
# Geheimnisse fuer den Dienst
# ---------------------------------------------------------------------
# Nicht als Environment= in die Unit: die Unit ist fuer jeden lesbar, und
# 'systemctl show' zeigt Environment=-Zeilen im Klartext. Den Inhalt einer
# EnvironmentFile zeigt systemctl nicht. Nicht unter data/ - das gehoert
# dr37, und der Dienst koennte sie sonst selbst aendern.
echo ">>> Geheimnisse"
ENVFILE=/etc/dr37/backend.env
mkdir -p "$(dirname "$ENVFILE")"
umask 177
: > "$ENVFILE"
umask 022
cat > "$ENVFILE" <<EOF
DR37_SECRET_KEY=$SECRET_KEY
EOF
chown root:root "$ENVFILE"
chmod 600 "$ENVFILE"

# ---------------------------------------------------------------------
# Backend-Dienst
# ---------------------------------------------------------------------
# --no-proxy-headers: uvicorn soll X-Forwarded-For NICHT selbst glauben.
# Welcher Proxy vertrauenswuerdig ist, entscheidet DR-37 an einer Stelle
# (Einstellungen > Zugang, backend/zugang.py). Sonst liesse sich die Anmeldedrosselung mit einer
# erfundenen Kopfzeile umgehen.
echo ">>> Backend-Dienst"
cat > /etc/systemd/system/dr37-backend.service <<EOF
[Unit]
Description=DR-37 Drop Runner
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=dr37
Group=dr37
WorkingDirectory=$BASE/backend
EnvironmentFile=/etc/dr37/backend.env
Environment="DR37_DB=sqlite:///$BASE/data/dr37.db"
Environment="DR37_DATA=$BASE/data"
Environment="PLAYWRIGHT_BROWSERS_PATH=$BASE/browser"
ExecStart=$BASE/venv/bin/uvicorn main:app --host $HOST --port $PORT --no-proxy-headers
Restart=always
RestartSec=10
# DR-37 kann sich eine VM mit anderen Diensten teilen. Chromium darf sie
# nicht leerfressen: ab MemoryHigh wird gebremst, bei MemoryMax trifft es
# nur DR-37. Anpassbar beim Aufruf, z. B. DR37_SPEICHER=2G bash setup.sh
MemoryHigh=${DR37_SPEICHER_WEICH:-1280M}
MemoryMax=${DR37_SPEICHER:-1536M}

NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$BASE/data
ProtectKernelTunables=true
ProtectControlGroups=true

[Install]
WantedBy=multi-user.target
EOF

# Zusaetzliche Haertung als eigene Datei: bei einem Problem einfach loeschen
# (rm -r /etc/systemd/system/dr37-backend.service.d; systemctl daemon-reload;
# systemctl restart dr37-backend). Bewusst nicht gesetzt: SystemCallFilter,
# RestrictNamespaces, PrivateDevices - die Chromium-Sandbox braucht sie.
mkdir -p /etc/systemd/system/dr37-backend.service.d
cat > /etc/systemd/system/dr37-backend.service.d/haertung.conf <<EOF
[Service]
ProtectKernelModules=true
ProtectKernelLogs=true
ProtectClock=true
ProtectHostname=true
LockPersonality=true
RestrictRealtime=true
RestrictSUIDSGID=true
RemoveIPC=true
SystemCallArchitectures=native
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
UMask=0077
EOF

systemctl daemon-reload
systemctl enable --now dr37-backend
systemctl restart dr37-backend

# ---------------------------------------------------------------------
# Update-Watcher
# ---------------------------------------------------------------------
if [ -f "$BASE/update_watcher.py" ]; then
  echo ">>> Update-Watcher"
  cat > /etc/systemd/system/dr37-watcher.service <<EOF
[Unit]
Description=DR-37 Update-Watcher
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$BASE
Environment="DR37_BASE=$BASE"
Environment="DR37_HEALTH_URL=http://127.0.0.1:$PORT/api/status"
Environment="PLAYWRIGHT_BROWSERS_PATH=$BASE/browser"
ExecStart=/usr/bin/python3 $BASE/update_watcher.py
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
EOF
  mkdir -p /etc/systemd/system/dr37-watcher.service.d
  cat > /etc/systemd/system/dr37-watcher.service.d/haertung.conf <<EOF
[Service]
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectKernelModules=true
ProtectKernelLogs=true
ProtectClock=true
ProtectHostname=true
LockPersonality=true
RestrictRealtime=true
RestrictSUIDSGID=true
EOF
  systemctl daemon-reload
  systemctl enable --now dr37-watcher
  systemctl restart dr37-watcher
fi

# ---------------------------------------------------------------------
# Datensicherung der Datenbank (ohne Schluessel)
# ---------------------------------------------------------------------
cat > /etc/cron.daily/dr37-backup <<EOF
#!/bin/sh
mkdir -p $BASE/db_backups
chmod 700 $BASE/db_backups
sqlite3 $BASE/data/dr37.db ".backup $BASE/db_backups/dr37-\$(date +%u).db"
EOF
chmod +x /etc/cron.daily/dr37-backup

# ---------------------------------------------------------------------
# Erstes Konto
# ---------------------------------------------------------------------
sleep 3
echo
echo "======================================================================"
set -a; . "$ENVFILE"; set +a
cd "$BASE/backend"
DR37_DB="sqlite:///$BASE/data/dr37.db" DR37_DATA="$BASE/data" \
  runuser -u dr37 -- env DR37_SECRET_KEY="$DR37_SECRET_KEY" \
  DR37_DB="sqlite:///$BASE/data/dr37.db" DR37_DATA="$BASE/data" \
  "$BASE/venv/bin/python" werkzeug.py erstes-konto
echo
if systemctl is-active --quiet dr37-backend; then
  echo " Dienst laeuft."
else
  echo " ACHTUNG: Dienst laeuft nicht. Pruefen mit:"
  echo "     journalctl -u dr37-backend -n 40 --no-pager"
fi
IP=$(hostname -I | awk '{print $1}')
echo " Im LAN:      http://$IP:$PORT   (gebunden an $HOST)"
echo " Von aussen nur ueber den Reverse Proxy (HTTPS)."
echo
echo " Vor dem ersten Shop unter Einstellungen erledigen:"
echo "   1. Zugang: Adresse des Reverse Proxys eintragen"
echo "   2. Ueber https:// oeffnen und die HTTPS-Pflicht einschalten"
echo "   3. Zwei-Faktor-Anmeldung einrichten (optional, empfohlen)"
echo
echo " Datensicherung: $BASE/db_backups/ (taeglich)."
echo " Der Schluessel $BASE/data/secret.key gehoert NICHT ins selbe Backup-Ziel."
echo " Ein Backup der ganzen VM enthaelt beides - Proxmox-Backup verschluesseln."
echo "======================================================================"
