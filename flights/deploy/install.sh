#!/bin/sh
# A lancer avec sudo depuis le dossier du projet
set -eu
SRC=$(cd "$(dirname "$0")/.." && pwd)
apt-get install -y python3-venv
id embarq >/dev/null 2>&1 || useradd --system --home /opt/flights --shell /usr/sbin/nologin embarq
mkdir -p /opt/flights
[ "$SRC" = /opt/flights ] || cp -r "$SRC"/. /opt/flights/
cd /opt/flights
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
chown root:embarq .env
chmod 640 .env
cp deploy/embarq.service deploy/embarq-maintenance.service deploy/embarq-maintenance.timer /etc/systemd/system/
[ -f /etc/nginx/sites-available/embarq ] || cp deploy/nginx.conf /etc/nginx/sites-available/embarq
ln -sf /etc/nginx/sites-available/embarq /etc/nginx/sites-enabled/embarq
systemctl daemon-reload
echo "Complétez /opt/flights/.env puis lancez cli.sh init-db"
