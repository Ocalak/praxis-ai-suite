#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# start-lan.sh — start the intake-app for use on the practice LAN (tablet)
#
# Listens on 0.0.0.0 (all interfaces) so devices on the same Wi-Fi can reach
# it. Uses the mkcert-generated TLS cert so iPad Safari grants mic access.
#
# Run once on the practice Mac. Stop with Ctrl+C.
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

cd "$(dirname "$0")/.."

PORT="${PORT:-8001}"
CERT="certs/cert.pem"
KEY="certs/key.pem"

if [[ ! -f "$CERT" || ! -f "$KEY" ]]; then
  echo "❌  Kein TLS-Zertifikat gefunden ($CERT / $KEY)."
  echo "    Bitte zuerst ausführen:"
  echo "      bash scripts/setup-https.sh"
  exit 1
fi

if [[ ! -x "venv/bin/uvicorn" ]]; then
  echo "❌  venv nicht initialisiert. Erst ausführen:"
  echo "      python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt"
  exit 1
fi

HOSTNAME_LOCAL="$(scutil --get LocalHostName).local"
LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "")"

cat <<HEADER

╭──────────────────────────────────────────────────────────────────────╮
│  Vorab-Anamnese läuft auf diesem Mac (HTTPS, LAN-erreichbar)         │
├──────────────────────────────────────────────────────────────────────┤
│  Tablet (Patient):   https://$HOSTNAME_LOCAL:$PORT/
│                      https://${LAN_IP:-?.?.?.?}:$PORT/
│  Arzt-Dashboard:     https://$HOSTNAME_LOCAL:$PORT/dashboard
│  (auf diesem Mac):   https://localhost:$PORT/
├──────────────────────────────────────────────────────────────────────┤
│  WICHTIG für das Tablet:                                              │
│   1. rootCA.pem aus certs/ aufs Tablet übertragen (AirDrop / E-Mail)  │
│   2. Auf dem iPad: Profil installieren + im Zertifikatsvertrauen      │
│      manuell aktivieren (Einstellungen → Allgemein → VPN & Geräte-    │
│      verwaltung → Profil → Installieren; danach Einstellungen →       │
│      Allgemein → Info → Zertifikatsvertrauen → Schalter für mkcert    │
│      einschalten)                                                     │
│   3. Erst dann klappt der Mikrofonzugriff auf dem Tablet              │
╰──────────────────────────────────────────────────────────────────────╯

HEADER

exec venv/bin/uvicorn app:app \
  --host 0.0.0.0 \
  --port "$PORT" \
  --ssl-keyfile "$KEY" \
  --ssl-certfile "$CERT"
